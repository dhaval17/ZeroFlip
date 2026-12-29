#!/usr/bin/env python3
"""ZeroFlip U2F: software FIDO U2F (CTAP1) security key over USB HID.

    sudo ./zeroflip_u2f.py run                   # serve /dev/hidg0, prompt in CLI
    sudo ./zeroflip_u2f.py run --auto-approve    # dev/test only
    ./zeroflip_u2f.py status
    ./zeroflip_u2f.py self-test                  # no USB hardware required
    ./zeroflip_u2f.py reset-state

SECURITY NOTE:
    Keys and the monotonic counter live on the SD card, not in a secure
    element. Use this strictly for learning and development (demo.yubico.com,
    webauthn.io, local tests), never to protect real accounts.
"""

from __future__ import annotations

import argparse
import os
import select
import shutil
import struct
import sys
import threading
import time
from typing import Callable

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import ctaphid                                                # noqa: E402
import u2f                                                    # noqa: E402

DEFAULT_DEVICE = "/dev/hidg0"
DEFAULT_STATE_DIR = os.path.join(HERE, "state")


def _format_apdu_summary(apdu: u2f.APDU) -> str:
    """Level-3 decoded summary of an incoming U2F APDU."""
    base = (f"CLA=0x{apdu.cla:02x} INS=0x{apdu.ins:02x} "
            f"P1=0x{apdu.p1:02x} P2=0x{apdu.p2:02x} Lc={len(apdu.data)}")
    if apdu.ins == u2f.INS_REGISTER and len(apdu.data) == 64:
        return (f"{base} challenge={apdu.data[:32].hex()} "
                f"app={apdu.data[32:64].hex()}")
    if apdu.ins == u2f.INS_AUTHENTICATE and len(apdu.data) >= 65:
        kh_len = apdu.data[64]
        kh = apdu.data[65:65 + kh_len]
        return (f"{base} challenge={apdu.data[:32].hex()} "
                f"app={apdu.data[32:64].hex()} kh_len={kh_len} kh={kh.hex()}")
    if apdu.data:
        return f"{base} data={apdu.data.hex()}"
    return base


def _format_resp_summary(apdu: u2f.APDU | None, resp: bytes) -> str:
    """Level-3 decoded summary of an outgoing U2F response."""
    if len(resp) < 2:
        return f"raw={resp.hex()}"
    sw = resp[-2:].hex().upper()
    body = resp[:-2]
    if sw != "9000" or apdu is None or not body:
        return f"SW={sw} body={body.hex()}" if body else f"SW={sw}"
    if apdu.ins == u2f.INS_VERSION:
        return f"SW=9000 version={body.decode('ascii', 'replace')!r}"
    if apdu.ins == u2f.INS_REGISTER and len(body) > 67 and body[0] == 0x05:
        kh_len = body[66]
        cert_and_sig = body[67 + kh_len:]
        cert_len = 0
        if len(cert_and_sig) >= 2:
            lb = cert_and_sig[1]
            if lb & 0x80:
                n = lb & 0x7F
                cert_len = 2 + n + int.from_bytes(cert_and_sig[2:2 + n], "big")
            else:
                cert_len = 2 + lb
        sig_len = max(0, len(cert_and_sig) - cert_len)
        return (f"SW=9000 pub=65B kh_len={kh_len} "
                f"kh={body[67:67 + kh_len].hex()} cert={cert_len}B sig={sig_len}B")
    if apdu.ins == u2f.INS_AUTHENTICATE and len(body) >= 5:
        counter = struct.unpack_from(">I", body, 1)[0]
        return f"SW=9000 UP=0x{body[0]:02x} counter={counter} sig={len(body) - 5}B"
    return f"SW=9000 body={body.hex()}"


class U2FServer:
    """Connects CTAPHID framing to a `U2FToken` over a 64-byte report callback.

    Verbosity levels:
      1: summary events (INIT, WINK, prompts, completed REGISTER/AUTH)
      2: + all CTAPHID commands (PING, LOCK, CANCEL) and 0x6985 polls
      3: + decoded APDU fields and response details
      4: + raw 64-byte HID report hex for every packet sent and received
    """

    def __init__(
        self,
        token: u2f.U2FToken,
        write_report: Callable[[bytes], None],
        *,
        on_event: Callable[[str], None] | None = None,
        verbosity: int = 1,
    ):
        self.token = token
        self.write_report = write_report
        self.on_event = on_event or (lambda msg: None)
        self.verbosity = max(1, min(4, int(verbosity)))
        self.assembler = ctaphid.Assembler()
        self.channels = ctaphid.ChannelAllocator()

    def _log(self, level: int, msg: str) -> None:
        if self.verbosity >= level:
            self.on_event(msg)

    def _send(self, packets: list[bytes]) -> None:
        for idx, pkt in enumerate(packets):
            if self.verbosity >= 4:
                self.on_event(f"TX[{idx + 1}/{len(packets)} {len(pkt)}B] {pkt.hex(' ')}")
            self.write_report(pkt)

    def handle_report(self, report: bytes, now: float | None = None) -> None:
        if self.verbosity >= 4:
            self.on_event(f"RX[{len(report)}B] {report.hex(' ')}")
        ts = time.monotonic() if now is None else now
        res = self.assembler.feed(report, now=ts)
        if res is None:
            return
        if isinstance(res, ctaphid.FrameError):
            self._log(2, f"FRAME_ERR cid=0x{res.cid:08x} code=0x{res.code:02x}")
            self._send(ctaphid.encode_error(res.cid, res.code))
            return
        self.dispatch(res)

    def dispatch(self, msg: ctaphid.Message) -> None:
        if msg.cmd == ctaphid.CMD_INIT:
            if len(msg.payload) != 8:
                self._log(2, f"INIT invalid length {len(msg.payload)}")
                self._send(ctaphid.encode_error(msg.cid, ctaphid.ERR_INVALID_LEN))
                return
            cid = self.channels.allocate() if msg.cid == ctaphid.CID_BROADCAST else msg.cid
            self._send(ctaphid.encode_init_response(msg.payload, cid))
            self._log(1, f"INIT -> allocated CID 0x{cid:08x}")
            self._log(2, f"  INIT nonce={msg.payload.hex()} proto=v{ctaphid.CTAPHID_PROTOCOL_VERSION} caps=0x{ctaphid.CAPABILITY_WINK:02x}")
            return

        if msg.cmd == ctaphid.CMD_PING:
            self._log(2, f"PING cid=0x{msg.cid:08x} ({len(msg.payload)}B)")
            self._log(3, f"  PING data={msg.payload.hex()}")
            self._send(ctaphid.encode_message(msg.cid, ctaphid.CMD_PING, msg.payload))
            return

        if msg.cmd == ctaphid.CMD_WINK:
            self._log(1, "WINK")
            self._send(ctaphid.encode_message(msg.cid, ctaphid.CMD_WINK, b""))
            return

        if msg.cmd == ctaphid.CMD_LOCK:
            self._log(2, f"LOCK cid=0x{msg.cid:08x}")
            self._send(ctaphid.encode_message(msg.cid, ctaphid.CMD_LOCK, b""))
            return

        if msg.cmd == ctaphid.CMD_CANCEL:
            self._log(1, "CANCEL")
            return

        if msg.cmd == ctaphid.CMD_MSG:
            apdu = u2f.parse_apdu(msg.payload)
            op = {
                u2f.INS_REGISTER: "REGISTER",
                u2f.INS_AUTHENTICATE: f"AUTH(p1=0x{apdu.p1:02x})" if apdu else "AUTH",
                u2f.INS_VERSION: "VERSION",
            }.get(apdu.ins, f"INS=0x{apdu.ins:02x}") if apdu else "BAD_APDU"
            if apdu is not None:
                self._log(3, f"  RX APDU {op}: {_format_apdu_summary(apdu)}")
            resp = self.token.handle_apdu(msg.payload)
            packets = ctaphid.encode_message(msg.cid, ctaphid.CMD_MSG, resp)
            sw = resp[-2:].hex().upper() if len(resp) >= 2 else "??"
            if sw != "6985" or op != "REGISTER":
                self._log(1, f"{op} -> SW {sw} ({len(resp)}B, {len(packets)} pkts)")
            else:
                self._log(2, f"{op} -> SW {sw} (poll waiting for UP)")
            self._log(3, f"  TX RESP {op}: {_format_resp_summary(apdu, resp)}")
            self._send(packets)
            return

        self._log(2, f"UNKNOWN cmd=0x{msg.cmd:02x} cid=0x{msg.cid:08x} ({len(msg.payload)}B)")
        self._send(ctaphid.encode_error(msg.cid, ctaphid.ERR_INVALID_CMD))


class PendingApproval:
    """Non-blocking user-presence approval for CTAP1 (U2F) polling.

    In CTAP1/U2F over HID, browsers do NOT expect CTAPHID_KEEPALIVE frames on
    CMD_MSG. Instead, the token must immediately return SW 0x6985 (conditions
    not satisfied) while waiting for touch, and return the signed 0x9000
    response on the next poll after the user approves.
    """

    def __init__(self, auto_approve: bool = False, timeout_s: float = 20.0):
        self.auto_approve = auto_approve
        self.timeout_s = timeout_s
        self._lock = threading.Lock()
        self._pending_key: tuple[str, bytes] | None = None
        self._status: str = "idle"  # idle | waiting | approved | denied
        self._started: float = 0.0
        self._poll_count: int = 0
        self._thread: threading.Thread | None = None

    def _prompt_worker(self, key: tuple[str, bytes]) -> None:
        action, app_param = key
        app_hex = app_param[:8].hex()
        print(f"\n  >>> {action} request (app hash {app_hex}…)", flush=True)
        print("      Press Enter to APPROVE, or type 'n' + Enter to deny: ",
              end="", flush=True)
        try:
            ready, _, _ = select.select([sys.stdin], [], [], self.timeout_s)
            if not ready:
                print("\n      [TIMED OUT — denied]", flush=True)
                with self._lock:
                    if self._pending_key == key and self._status == "waiting":
                        self._status = "idle"
                        self._pending_key = None
                return
            answer = sys.stdin.readline().strip().lower()
            approved = answer in ("", "y", "yes")
            with self._lock:
                if self._pending_key == key:
                    self._status = "approved" if approved else "denied"
            print(f"      [{'APPROVED — sending on next poll' if approved else 'DENIED'}]",
                  flush=True)
        except Exception:
            with self._lock:
                if self._pending_key == key:
                    self._status = "idle"
                    self._pending_key = None

    def __call__(self, action: str, app_param: bytes) -> bool:
        if self.auto_approve:
            print(f"  [AUTO-APPROVED] {action} (app {app_param[:8].hex()}…)", flush=True)
            return True

        key = (action, app_param)
        now = time.monotonic()
        with self._lock:
            if self._pending_key == key:
                if self._status == "approved":
                    self._status = "idle"
                    self._pending_key = None
                    return True
                if self._status == "denied":
                    self._status = "idle"
                    self._pending_key = None
                    return False
                if self._status == "waiting":
                    self._poll_count += 1
                    if (now - self._started) > self.timeout_s:
                        self._status = "idle"
                        self._pending_key = None
                    return False

            # New request while idle (or previous request finished).
            self._pending_key = key
            self._status = "waiting"
            self._started = now
            self._poll_count = 1
            self._thread = threading.Thread(
                target=self._prompt_worker, args=(key,), daemon=True
            )
            self._thread.start()
            return False


def cmd_run(args: argparse.Namespace) -> int:
    device = args.device
    if not os.path.exists(device):
        print(
            f"{device} does not exist.\n"
            "Start the U2F gadget first (U2F > Start U2F gadget, or "
            "sudo u2f/setup_u2f_gadget.sh).",
            file=sys.stderr,
        )
        return 1

    try:
        fd = os.open(device, os.O_RDWR)
    except OSError as exc:
        print(f"Cannot open {device}: {exc} (run with sudo).", file=sys.stderr)
        return 1

    write_lock = threading.Lock()

    def write_report(pkt: bytes) -> None:
        with write_lock:
            os.write(fd, pkt)

    def on_event(msg: str) -> None:
        print(f"  {time.strftime('%H:%M:%S')}  {msg}", flush=True)

    confirm = PendingApproval(auto_approve=args.auto_approve, timeout_s=args.timeout)
    token = u2f.U2FToken.from_directory(args.state_dir, confirm=confirm)
    server = U2FServer(token, write_report, on_event=on_event, verbosity=args.verbosity)

    print(f"ZeroFlip U2F key listening on {device} (state: {args.state_dir}, verbosity: {args.verbosity}).")
    print("DEV/LEARNING KEY ONLY — keys are stored on the SD card.")
    print("Open https://demo.yubico.com or https://webauthn.io to test. Ctrl-C to stop.\n",
          flush=True)

    try:
        while True:
            ready, _, _ = select.select([fd], [], [], 0.25)
            now = time.monotonic()
            err = server.assembler.check_timeout(now)
            if err is not None:
                for pkt in ctaphid.encode_error(err.cid, err.code):
                    write_report(pkt)
            if not ready:
                continue
            report = os.read(fd, ctaphid.PACKET_SIZE)
            if not report:
                continue
            server.handle_report(report, now=now)
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        os.close(fd)
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    udcs = os.listdir("/sys/class/udc") if os.path.isdir("/sys/class/udc") else []
    print(f"  UDC         : {', '.join(udcs) if udcs else 'none (not in gadget mode)'}")
    print(f"  HID device  : {args.device} ({'present' if os.path.exists(args.device) else 'missing'})")
    u2f_gadget = os.path.isdir("/sys/kernel/config/usb_gadget/zeroflip-u2f")
    kb_gadget = os.path.isdir("/sys/kernel/config/usb_gadget/zeroflip")
    print(f"  U2F gadget  : {'up' if u2f_gadget else 'down'}"
          + (" (note: keyboard gadget is currently up)" if kb_gadget and not u2f_gadget else ""))
    state_file = os.path.join(args.state_dir, "u2f_state.json")
    if os.path.exists(state_file):
        store = u2f.StateStore(args.state_dir)
        print(f"  State       : {state_file} (counter={store.counter})")
    else:
        print(f"  State       : not created yet (created on first run in {args.state_dir})")
    try:
        import cryptography
        print(f"  cryptography: {cryptography.__version__}")
    except ImportError:
        print("  cryptography: NOT installed")
    return 0


def cmd_self_test(args: argparse.Namespace) -> int:
    """Verify full CTAPHID + U2F register/authenticate crypto flow in memory."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    outbox: list[bytes] = []
    token = u2f.U2FToken(confirm=lambda action, app: True)
    server = U2FServer(token, outbox.append)

    def round_trip(cid: int, cmd: int, payload: bytes) -> ctaphid.Message:
        outbox.clear()
        for pkt in ctaphid.encode_message(cid, cmd, payload):
            server.handle_report(pkt)
        rx = ctaphid.Assembler()
        msg = None
        for pkt in outbox:
            res = rx.feed(pkt)
            if res is not None:
                msg = res
        assert isinstance(msg, ctaphid.Message), f"Unexpected response: {msg}"
        return msg

    # 1. CTAPHID_INIT
    nonce = b"\x01\x02\x03\x04\x05\x06\x07\x08"
    init_resp = round_trip(ctaphid.CID_BROADCAST, ctaphid.CMD_INIT, nonce)
    assert init_resp.payload[:8] == nonce
    cid = struct.unpack_from(">I", init_resp.payload, 8)[0]

    # 2. U2F_VERSION
    ver_resp = round_trip(cid, ctaphid.CMD_MSG, b"\x00\x03\x00\x00\x00")
    assert ver_resp.payload == b"U2F_V2\x90\x00", ver_resp.payload

    # 3. U2F_REGISTER (extended APDU, as browsers send)
    challenge = b"\x11" * 32
    app_param = b"\x22" * 32
    reg_apdu = b"\x00\x01\x00\x00\x00\x00\x40" + challenge + app_param + b"\x00\x00"
    reg_resp = round_trip(cid, ctaphid.CMD_MSG, reg_apdu)
    assert reg_resp.payload[-2:] == b"\x90\x00"
    body = reg_resp.payload[:-2]
    assert body[0] == 0x05
    user_pub_bytes = body[1:66]
    kh_len = body[66]
    key_handle = body[67:67 + kh_len]
    cert_and_sig = body[67 + kh_len:]
    # Read outer DER SEQUENCE length to split the X.509 cert from the ECDSA signature.
    len_byte = cert_and_sig[1]
    if len_byte & 0x80:
        n = len_byte & 0x7F
        cert_len = 2 + n + int.from_bytes(cert_and_sig[2:2 + n], "big")
    else:
        cert_len = 2 + len_byte
    cert = x509.load_der_x509_certificate(cert_and_sig[:cert_len])
    reg_sig = cert_and_sig[cert_len:]
    cert.public_key().verify(
        reg_sig,
        b"\x00" + app_param + challenge + key_handle + user_pub_bytes,
        ec.ECDSA(hashes.SHA256()),
    )

    # 4. U2F_AUTHENTICATE check-only (must return 0x6985 for valid key handle)
    auth_data = challenge + app_param + bytes((kh_len,)) + key_handle
    chk_apdu = b"\x00\x02\x07\x00" + bytes((len(auth_data),)) + auth_data
    chk_resp = round_trip(cid, ctaphid.CMD_MSG, chk_apdu)
    assert chk_resp.payload == b"\x69\x85", chk_resp.payload

    # 5. U2F_AUTHENTICATE enforce-UP
    auth_apdu = b"\x00\x02\x03\x00" + bytes((len(auth_data),)) + auth_data
    auth_resp = round_trip(cid, ctaphid.CMD_MSG, auth_apdu)
    assert auth_resp.payload[-2:] == b"\x90\x00"
    abody = auth_resp.payload[:-2]
    assert abody[0] == 0x01
    counter_bytes = abody[1:5]
    auth_sig = abody[5:]
    user_pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), user_pub_bytes)
    user_pub.verify(
        auth_sig,
        app_param + b"\x01" + counter_bytes + challenge,
        ec.ECDSA(hashes.SHA256()),
    )

    print("U2F self-test PASSED (INIT, VERSION, REGISTER, CHECK-ONLY, AUTHENTICATE).")
    return 0


def cmd_keys(args: argparse.Namespace) -> int:
    """Display non-secret metadata for the dev key and registered credentials."""
    import hashlib
    from cryptography import x509

    state_file = os.path.join(args.state_dir, "u2f_state.json")
    if not os.path.exists(state_file):
        print(f"No saved U2F state yet at {state_file}.")
        print("Run the U2F security key once to initialize the dev master key.")
        return 0

    store = u2f.StateStore(args.state_dir)
    cert = x509.load_der_x509_certificate(store.attestation_cert_der)
    fp = hashlib.sha256(store.attestation_cert_der).hexdigest()
    fp_fmt = ":".join(fp[i:i + 2] for i in range(0, len(fp), 2))
    subject = cert.subject.rfc4514_string()

    print(f"  State file  : {state_file}")
    print(f"  Attestation : {subject}")
    print(f"  Cert SHA256 : {fp_fmt}")
    print(f"  Counter     : {store.counter}")
    print(f"  Key model   : stateless P-256 derived from master key (no private keys listed)")
    print()

    if not store.registrations:
        print("  No recorded registrations yet.")
        print("  (Keys registered before tracking was added appear here on next use.)")
        return 0

    print(f"  {len(store.registrations)} recorded credential(s):")
    for idx, entry in enumerate(store.registrations, 1):
        app_full = str(entry.get("app_hash", ""))
        kh_prefix = str(entry.get("kh_prefix", ""))
        uses = int(entry.get("auth_count", 0))
        created = entry.get("created_at") or "(prior)"
        last_used = entry.get("last_used") or "-"
        print(f"\n  [{idx}]")
        print(f"    App hash   : {app_full}")
        print(f"    KH prefix  : {kh_prefix}")
        print(f"    Uses       : {uses}")
        print(f"    Registered : {created}")
        print(f"    Last used  : {last_used}")
    return 0


def cmd_reset_state(args: argparse.Namespace) -> int:
    if os.path.isdir(args.state_dir):
        shutil.rmtree(args.state_dir)
        print(f"Removed {args.state_dir}. A new key will be generated on next run.")
    else:
        print(f"No state directory at {args.state_dir}.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="ZeroFlip FIDO U2F (CTAP1) software security key."
    )
    subs = parser.add_subparsers(dest="command")

    run = subs.add_parser("run", help="serve U2F over /dev/hidg0")
    run.add_argument("--device", default=DEFAULT_DEVICE)
    run.add_argument("--state-dir", default=DEFAULT_STATE_DIR)
    run.add_argument("--auto-approve", action="store_true",
                     help="auto-approve UP prompts (testing only)")
    run.add_argument("--timeout", type=float, default=20.0)
    run.add_argument("-v", "--verbosity", type=int, choices=(1, 2, 3, 4), default=1,
                     help="1=summary, 2=+polls/cmds, 3=+decoded APDUs, 4=+raw 64B HID hex")
    run.set_defaults(func=cmd_run)

    status = subs.add_parser("status", help="show UDC, gadget, and state status")
    status.add_argument("--device", default=DEFAULT_DEVICE)
    status.add_argument("--state-dir", default=DEFAULT_STATE_DIR)
    status.set_defaults(func=cmd_status)

    selftest = subs.add_parser("self-test", help="in-memory CTAPHID + U2F test")
    selftest.set_defaults(func=cmd_self_test)

    keys = subs.add_parser("keys", help="view dev key metadata and saved registrations")
    keys.add_argument("--state-dir", default=DEFAULT_STATE_DIR)
    keys.set_defaults(func=cmd_keys)

    reset = subs.add_parser("reset-state", help="delete master key and counter")
    reset.add_argument("--state-dir", default=DEFAULT_STATE_DIR)
    reset.set_defaults(func=cmd_reset_state)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 2
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
