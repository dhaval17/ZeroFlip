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

import cbor                                                   # noqa: E402
import ctap2                                                  # noqa: E402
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
        ctap2_token: ctap2.CTAP2Token | None = None,
        on_event: Callable[[str], None] | None = None,
        on_cancel: Callable[[], bool] | None = None,
        verbosity: int = 1,
    ):
        self.token = token
        self.ctap2_token = ctap2_token
        self.write_report = write_report
        self.on_event = on_event or (lambda msg: None)
        self.on_cancel = on_cancel or (lambda: False)
        self.verbosity = max(1, min(4, int(verbosity)))
        self.assembler = ctaphid.Assembler()
        self.channels = ctaphid.ChannelAllocator()
        self._suppressed_polls = 0
        self._suppressed_winks = 0
        self._polling_op: str | None = None

    def _flush_suppressed(self) -> None:
        if self._suppressed_polls or self._suppressed_winks:
            parts = []
            if self._suppressed_polls:
                parts.append(f"{self._suppressed_polls} polls")
            if self._suppressed_winks:
                parts.append(f"{self._suppressed_winks} winks")
            self._log(2, f"  ({', '.join(parts)} suppressed while waiting for approval)")
            self._suppressed_polls = 0
            self._suppressed_winks = 0
        self._polling_op = None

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
            caps = ctaphid.CAPABILITY_WINK
            if self.ctap2_token is not None:
                caps |= ctaphid.CAPABILITY_CBOR
            self._send(ctaphid.encode_init_response(msg.payload, cid, capabilities=caps))
            self._log(1, f"INIT -> allocated CID 0x{cid:08x} (caps=0x{caps:02x})")
            self._log(2, f"  INIT nonce={msg.payload.hex()} proto=v{ctaphid.CTAPHID_PROTOCOL_VERSION}")
            return

        if msg.cmd == ctaphid.CMD_PING:
            self._log(2, f"PING cid=0x{msg.cid:08x} ({len(msg.payload)}B)")
            self._log(3, f"  PING data={msg.payload.hex()}")
            self._send(ctaphid.encode_message(msg.cid, ctaphid.CMD_PING, msg.payload))
            return

        if msg.cmd == ctaphid.CMD_WINK:
            if self.verbosity < 4 and self._polling_op is not None:
                self._suppressed_winks += 1
            else:
                self._log(1, "WINK")
            self._send(ctaphid.encode_message(msg.cid, ctaphid.CMD_WINK, b""))
            return

        if msg.cmd == ctaphid.CMD_LOCK:
            self._log(2, f"LOCK cid=0x{msg.cid:08x}")
            self._send(ctaphid.encode_message(msg.cid, ctaphid.CMD_LOCK, b""))
            return

        if msg.cmd == ctaphid.CMD_CBOR:
            if self.ctap2_token is None:
                self._log(1, "CBOR probe (0x90) -> ERR_INVALID_CMD (CTAP1-only fallback)")
                self._log(3, f"  CBOR payload={msg.payload.hex()}")
                self._send(ctaphid.encode_error(msg.cid, ctaphid.ERR_INVALID_CMD))
                return
            cmd_byte = msg.payload[0] if msg.payload else -1
            op = {
                ctap2.CMD_GET_INFO: "GetInfo",
                ctap2.CMD_MAKE_CREDENTIAL: "MakeCredential",
                ctap2.CMD_GET_ASSERTION: "GetAssertion",
                ctap2.CMD_GET_NEXT_ASSERTION: "GetNextAssertion",
                ctap2.CMD_CLIENT_PIN: "ClientPIN",
                ctap2.CMD_RESET: "Reset",
            }.get(cmd_byte, f"0x{cmd_byte:02x}")
            self._log(2, f"CTAP2 {op} ({len(msg.payload)}B)")
            if self.verbosity >= 3 and len(msg.payload) > 1:
                try:
                    decoded = cbor.decode(msg.payload[1:])
                    self._log(3, f"  RX CBOR {op}: {decoded}")
                except cbor.CBORError:
                    self._log(3, f"  RX CBOR raw={msg.payload.hex()}")
            resp = self.ctap2_token.handle_cbor(msg.payload)
            status = resp[0] if resp else 0xFF
            packets = ctaphid.encode_message(msg.cid, ctaphid.CMD_CBOR, resp)
            if op != "GetInfo" or self.verbosity >= 2:
                self._log(1, f"CTAP2 {op} -> status 0x{status:02x} ({len(resp)}B, {len(packets)} pkts)")
            if self.verbosity >= 3 and len(resp) > 1:
                try:
                    self._log(3, f"  TX CBOR {op}: {cbor.decode(resp[1:])}")
                except cbor.CBORError:
                    self._log(3, f"  TX CBOR raw={resp.hex()}")
            self._send(packets)
            return

        if msg.cmd == ctaphid.CMD_CANCEL:
            self._flush_suppressed()
            cancelled = self.on_cancel()
            self._log(1, "CANCEL (pending prompt aborted)" if cancelled else "CANCEL")
            return

        if msg.cmd == ctaphid.CMD_MSG:
            apdu = u2f.parse_apdu(msg.payload)
            op = {
                u2f.INS_REGISTER: "REGISTER",
                u2f.INS_AUTHENTICATE: f"AUTH(p1=0x{apdu.p1:02x})" if apdu else "AUTH",
                u2f.INS_VERSION: "VERSION",
            }.get(apdu.ins, f"INS=0x{apdu.ins:02x}") if apdu else "BAD_APDU"
            is_check_only = bool(
                apdu is not None
                and apdu.ins == u2f.INS_AUTHENTICATE
                and apdu.p1 == u2f.AUTH_CHECK_ONLY
            )
            suppress_repeat = (
                self.verbosity < 4
                and not is_check_only
                and self._polling_op == op
            )
            if apdu is not None and not suppress_repeat:
                self._log(3, f"  RX APDU {op}: {_format_apdu_summary(apdu)}")
            resp = self.token.handle_apdu(msg.payload)
            packets = ctaphid.encode_message(msg.cid, ctaphid.CMD_MSG, resp)
            sw = resp[-2:].hex().upper() if len(resp) >= 2 else "??"
            if sw == "6985" and not is_check_only:
                if self.verbosity < 4 and self._polling_op == op:
                    self._suppressed_polls += 1
                else:
                    self._polling_op = op
                    self._log(2, f"{op} -> SW {sw} (poll waiting for UP)")
                    self._log(3, f"  TX RESP {op}: {_format_resp_summary(apdu, resp)}")
            else:
                self._flush_suppressed()
                self._log(1, f"{op} -> SW {sw} ({len(resp)}B, {len(packets)} pkts)")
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

    def __init__(
        self,
        auto_approve: bool = False,
        timeout_s: float = 20.0,
        resolve_label: Callable[[bytes], str | None] | None = None,
    ):
        self.auto_approve = auto_approve
        self.timeout_s = timeout_s
        self.resolve_label = resolve_label or (lambda app_param: None)
        self._lock = threading.Lock()
        self._pending_key: tuple[str, bytes] | None = None
        self._status: str = "idle"  # idle | waiting | approved | denied
        self._started: float = 0.0
        self._poll_count: int = 0
        self._cancel_evt = threading.Event()
        self._thread: threading.Thread | None = None

    def cancel(self) -> bool:
        """Abort any in-flight user-presence prompt (called on CTAPHID_CANCEL)."""
        with self._lock:
            if self._status != "waiting":
                return False
            self._status = "idle"
            self._pending_key = None
            self._cancel_evt.set()
            return True

    def _format_target(self, app_param: bytes) -> str:
        label = self.resolve_label(app_param)
        app_hex = app_param.hex()
        return f"[{label}] (app hash {app_hex})" if label else f"(app hash {app_hex})"

    def _prompt_worker(self, key: tuple[str, bytes], cancel_evt: threading.Event) -> None:
        action, app_param = key
        print(f"\n  >>> {action} request {self._format_target(app_param)}", flush=True)
        print("      Press Enter to APPROVE, or type 'n' + Enter to deny: ",
              end="", flush=True)
        deadline = time.monotonic() + self.timeout_s
        try:
            while time.monotonic() < deadline:
                if cancel_evt.is_set():
                    print("\n      [CANCELLED by browser]", flush=True)
                    return
                ready, _, _ = select.select([sys.stdin], [], [], 0.1)
                if ready:
                    answer = sys.stdin.readline().strip().lower()
                    if cancel_evt.is_set():
                        return
                    approved = answer in ("", "y", "yes")
                    with self._lock:
                        if self._pending_key == key:
                            self._status = "approved" if approved else "denied"
                    print(f"      [{'APPROVED — sending on next poll' if approved else 'DENIED'}]",
                          flush=True)
                    return
            print("\n      [TIMED OUT — denied]", flush=True)
            with self._lock:
                if self._pending_key == key and self._status == "waiting":
                    self._status = "idle"
                    self._pending_key = None
        except Exception:
            with self._lock:
                if self._pending_key == key:
                    self._status = "idle"
                    self._pending_key = None

    def __call__(self, action: str, app_param: bytes) -> bool:
        if self.auto_approve:
            print(f"  [AUTO-APPROVED] {action} {self._format_target(app_param)}", flush=True)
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
            self._cancel_evt = threading.Event()
            self._thread = threading.Thread(
                target=self._prompt_worker, args=(key, self._cancel_evt), daemon=True
            )
            self._thread.start()
            return False


class CTAP2Confirm:
    """Blocking user-presence prompt for CTAP2 with CTAPHID_KEEPALIVE support."""

    def __init__(
        self,
        write_report: Callable[[bytes], None],
        get_cid: Callable[[], int | None],
        *,
        auto_approve: bool = False,
        timeout_s: float = 20.0,
    ):
        self.write_report = write_report
        self.get_cid = get_cid
        self.auto_approve = auto_approve
        self.timeout_s = timeout_s
        self._cancel_evt = threading.Event()

    def cancel(self) -> bool:
        if not self._cancel_evt.is_set():
            self._cancel_evt.set()
            return True
        return False

    def __call__(self, action: str, rp_id: str, user_label: str) -> bool:
        who = f" user={user_label!r}" if user_label else ""
        if self.auto_approve:
            print(f"  [AUTO-APPROVED] {action} [{rp_id}]{who}", flush=True)
            return True

        self._cancel_evt = threading.Event()
        cancel_evt = self._cancel_evt
        stop_ka = threading.Event()
        cid = self.get_cid()

        print(f"\n  >>> {action} [{rp_id}]{who}", flush=True)
        print("      Press Enter to APPROVE, or type 'n' + Enter to deny: ",
              end="", flush=True)

        def keepalive_loop() -> None:
            while not stop_ka.wait(0.1):
                if cid is not None and not cancel_evt.is_set():
                    try:
                        for pkt in ctaphid.encode_keepalive(cid, ctaphid.STATUS_UPNEEDED):
                            self.write_report(pkt)
                    except OSError:
                        return

        ka_thread = threading.Thread(target=keepalive_loop, daemon=True)
        ka_thread.start()
        deadline = time.monotonic() + self.timeout_s
        try:
            while time.monotonic() < deadline:
                if cancel_evt.is_set():
                    print("\n      [CANCELLED by browser]", flush=True)
                    return False
                ready, _, _ = select.select([sys.stdin], [], [], 0.1)
                if ready:
                    answer = sys.stdin.readline().strip().lower()
                    if cancel_evt.is_set():
                        return False
                    approved = answer in ("", "y", "yes")
                    print(f"      [{'APPROVED' if approved else 'DENIED'}]", flush=True)
                    return approved
            print("\n      [TIMED OUT — denied]", flush=True)
            return False
        finally:
            stop_ka.set()
            ka_thread.join(timeout=0.5)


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
    active_cid: list[int | None] = [None]

    def write_report(pkt: bytes) -> None:
        with write_lock:
            os.write(fd, pkt)

    def on_event(msg: str) -> None:
        print(f"  {time.strftime('%H:%M:%S')}  {msg}", flush=True)

    store = u2f.StateStore(args.state_dir)
    confirm = PendingApproval(
        auto_approve=args.auto_approve,
        timeout_s=args.timeout,
        resolve_label=store.label_for,
    )
    ctap2_confirm = CTAP2Confirm(
        write_report,
        lambda: active_cid[0],
        auto_approve=args.auto_approve,
        timeout_s=args.timeout,
    )
    token = u2f.U2FToken(store=store, confirm=confirm)
    ctap2_token = (
        None
        if args.ctap1_only
        else ctap2.CTAP2Token(store=store, confirm=ctap2_confirm, internal_uv=args.internal_uv)
    )

    def on_cancel() -> bool:
        c1 = confirm.cancel()
        c2 = ctap2_confirm.cancel()
        return c1 or c2

    server = U2FServer(
        token,
        write_report,
        ctap2_token=ctap2_token,
        on_event=on_event,
        on_cancel=on_cancel,
        verbosity=args.verbosity,
    )

    mode = "U2F/CTAP1 only" if args.ctap1_only else "FIDO2/CTAP2 + U2F/CTAP1"
    if args.internal_uv and not args.ctap1_only:
        mode += ", internal-uv dev mode"
    print(f"ZeroFlip security key ({mode}) on {device} (state: {args.state_dir}, verbosity: {args.verbosity}).")
    print("DEV/LEARNING KEY ONLY — keys are stored on the SD card.")
    print("Open https://webauthn.io or https://demo.yubico.com to test. Ctrl-C to stop.\n",
          flush=True)

    # Run slow CTAP2 requests (waiting on UP) on a worker thread so this loop
    # stays free to receive CTAPHID_CANCEL from the browser.
    worker_lock = threading.Lock()
    in_flight: list[threading.Thread] = []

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
            if len(report) >= 4:
                cid = struct.unpack_from(">I", report, 0)[0]
                if cid != ctaphid.CID_BROADCAST:
                    active_cid[0] = cid
            if server.verbosity >= 4:
                on_event(f"RX[{len(report)}B] {report.hex(' ')}")
            res = server.assembler.feed(report, now=now)
            if res is None:
                continue
            if isinstance(res, ctaphid.FrameError):
                server._log(2, f"FRAME_ERR cid=0x{res.cid:08x} code=0x{res.code:02x}")
                server._send(ctaphid.encode_error(res.cid, res.code))
                continue
            if res.cmd == ctaphid.CMD_CBOR and ctap2_token is not None:
                with worker_lock:
                    in_flight[:] = [t for t in in_flight if t.is_alive()]
                    t = threading.Thread(target=server.dispatch, args=(res,), daemon=True)
                    in_flight.append(t)
                    t.start()
            else:
                server.dispatch(res)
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
        pin_state = f"set (retries={store.pin_retries})" if store.pin_hash else "not set"
        print(f"  State       : {state_file} (counter={store.counter}, PIN={pin_state})")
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
    if args.label is not None:
        target, new_label = args.label
        updated = store.set_label(target, new_label)
        if not updated:
            print(f"No recorded credential matches {target!r}.", file=sys.stderr)
            return 1
        if new_label.strip():
            print(f"Labelled {updated} credential(s) as {new_label.strip()!r}.\n")
        else:
            print(f"Cleared label on {updated} credential(s).\n")

    cert = x509.load_der_x509_certificate(store.attestation_cert_der)
    fp = hashlib.sha256(store.attestation_cert_der).hexdigest()
    fp_fmt = ":".join(fp[i:i + 2] for i in range(0, len(fp), 2))
    subject = cert.subject.rfc4514_string()

    print(f"  State file  : {state_file}")
    print(f"  Attestation : {subject}")
    print(f"  Cert SHA256 : {fp_fmt}")
    pin_state = f"set (retries remaining: {store.pin_retries})" if store.pin_hash else "not set"
    print(f"  Counter     : {store.counter}")
    print(f"  Client PIN  : {pin_state}")
    print(f"  Key model   : stateless P-256 derived from master key (no private keys listed)")
    print()

    if store.resident_keys:
        print(f"  {len(store.resident_keys)} passkey(s) (CTAP2 resident credentials):")
        for idx, entry in enumerate(store.resident_keys, 1):
            print(f"\n  [P{idx}]")
            print(f"    RP ID      : {entry.get('rp_id')}")
            if entry.get("user_name") or entry.get("user_display_name"):
                print(f"    User       : {entry.get('user_name') or entry.get('user_display_name')}")
            print(f"    Cred ID    : {entry.get('cred_id', '')}")
            print(f"    Uses       : {int(entry.get('auth_count', 0))}")
            print(f"    Registered : {entry.get('created_at') or '(unknown)'}")
            print(f"    Last used  : {entry.get('last_used') or '-'}")
        print()

    if not store.registrations:
        if not store.resident_keys:
            print("  No recorded registrations yet.")
            print("  (Keys registered before tracking was added appear here on next use.)")
        return 0

    print(f"  {len(store.registrations)} U2F / non-resident credential(s):")
    for idx, entry in enumerate(store.registrations, 1):
        app_full = str(entry.get("app_hash", ""))
        kh_prefix = str(entry.get("kh_prefix", ""))
        uses = int(entry.get("auth_count", 0))
        created = entry.get("created_at") or "(prior)"
        last_used = entry.get("last_used") or "-"
        print(f"\n  [{idx}]")
        if entry.get("label"):
            print(f"    Label      : {entry['label']}")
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
    run.add_argument("--ctap1-only", action="store_true",
                     help="disable FIDO2/CTAP2 and advertise U2F/CTAP1 only")
    run.add_argument("--internal-uv", action="store_true",
                     help="dev/test only: advertise built-in uv=true for browsers/webviews without a PIN dialog")
    run.set_defaults(func=cmd_run)

    status = subs.add_parser("status", help="show UDC, gadget, and state status")
    status.add_argument("--device", default=DEFAULT_DEVICE)
    status.add_argument("--state-dir", default=DEFAULT_STATE_DIR)
    status.set_defaults(func=cmd_status)

    selftest = subs.add_parser("self-test", help="in-memory CTAPHID + U2F test")
    selftest.set_defaults(func=cmd_self_test)

    keys = subs.add_parser("keys", help="view dev key metadata and saved registrations")
    keys.add_argument("--state-dir", default=DEFAULT_STATE_DIR)
    keys.add_argument(
        "--label",
        nargs=2,
        metavar=("INDEX_OR_HASH", "LABEL"),
        default=None,
        help="set (or clear with '') a friendly label for a saved credential",
    )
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
