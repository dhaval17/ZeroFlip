"""Unit tests for U2F (CTAP1) APDU parsing, stateless keys, and crypto."""

import contextlib
import io
import os
import stat
import struct
import sys
import tempfile
import unittest

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import u2f                                                    # noqa: E402
import zeroflip_u2f as zu                                     # noqa: E402


class APDUTests(unittest.TestCase):

    def test_short_and_extended_apdu_parsing(self):
        short_ver = u2f.parse_apdu(b"\x00\x03\x00\x00\x00")
        self.assertEqual((short_ver.cla, short_ver.ins, short_ver.data), (0, 3, b""))

        ext_ver = u2f.parse_apdu(b"\x00\x03\x00\x00\x00\x00\x00")
        self.assertEqual((ext_ver.cla, ext_ver.ins, ext_ver.data), (0, 3, b""))

        payload = bytes(range(64))
        ext_reg = u2f.parse_apdu(b"\x00\x01\x00\x00\x00\x00\x40" + payload + b"\x00\x00")
        self.assertEqual(ext_reg.ins, u2f.INS_REGISTER)
        self.assertEqual(ext_reg.data, payload)

        short_reg = u2f.parse_apdu(b"\x00\x01\x00\x00\x40" + payload)
        self.assertEqual(short_reg.data, payload)

    def test_malformed_apdu_returns_none(self):
        self.assertIsNone(u2f.parse_apdu(b"\x00\x01"))
        self.assertIsNone(u2f.parse_apdu(b"\x00\x01\x00\x00\x10\xaa\xbb"))


class U2FTokenTests(unittest.TestCase):

    def _register(self, token, challenge, app_param):
        apdu = b"\x00\x01\x00\x00\x00\x00\x40" + challenge + app_param + b"\x00\x00"
        resp = token.handle_apdu(apdu)
        self.assertEqual(resp[-2:], b"\x90\x00")
        body = resp[:-2]
        self.assertEqual(body[0], 0x05)
        user_pub = body[1:66]
        kh_len = body[66]
        kh = body[67:67 + kh_len]
        rest = body[67 + kh_len:]
        len_byte = rest[1]
        if len_byte & 0x80:
            n = len_byte & 0x7F
            cert_len = 2 + n + int.from_bytes(rest[2:2 + n], "big")
        else:
            cert_len = 2 + len_byte
        cert = x509.load_der_x509_certificate(rest[:cert_len])
        sig = rest[cert_len:]
        return user_pub, kh, cert, sig

    def _auth_apdu(self, p1, challenge, app_param, kh):
        data = challenge + app_param + bytes((len(kh),)) + kh
        return b"\x00\x02" + bytes((p1, 0x00)) + struct.pack(">BH", 0, len(data)) + data

    def test_version_and_error_status_words(self):
        token = u2f.U2FToken()
        self.assertEqual(token.handle_apdu(b"\x00\x03\x00\x00\x00"), b"U2F_V2\x90\x00")
        self.assertEqual(token.handle_apdu(b"\x01\x03\x00\x00\x00"), b"\x6e\x00")
        self.assertEqual(token.handle_apdu(b"\x00\x99\x00\x00\x00"), b"\x6d\x00")

    def test_register_check_only_and_authenticate_verify(self):
        token = u2f.U2FToken(confirm=lambda action, app: True)
        ch = b"\xAA" * 32
        app = b"\xBB" * 32

        user_pub, kh, cert, reg_sig = self._register(token, ch, app)
        cert.public_key().verify(
            reg_sig,
            b"\x00" + app + ch + kh + user_pub,
            ec.ECDSA(hashes.SHA256()),
        )

        # Check-only returns 0x6985 for valid key handle, 0x6A80 for wrong app or tampered handle.
        self.assertEqual(
            token.handle_apdu(self._auth_apdu(u2f.AUTH_CHECK_ONLY, ch, app, kh)),
            b"\x69\x85",
        )
        self.assertEqual(
            token.handle_apdu(self._auth_apdu(u2f.AUTH_CHECK_ONLY, ch, b"\xCC" * 32, kh)),
            b"\x6a\x80",
        )
        tampered = bytes((kh[0] ^ 0xFF,)) + kh[1:]
        self.assertEqual(
            token.handle_apdu(self._auth_apdu(u2f.AUTH_CHECK_ONLY, ch, app, tampered)),
            b"\x6a\x80",
        )

        # Two enforce-UP authentications produce valid signatures and strictly increasing counters.
        pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), user_pub)
        counters = []
        for idx in range(2):
            c2 = bytes((idx,)) * 32
            resp = token.handle_apdu(self._auth_apdu(u2f.AUTH_ENFORCE_UP, c2, app, kh))
            self.assertEqual(resp[-2:], b"\x90\x00")
            body = resp[:-2]
            self.assertEqual(body[0], 0x01)
            counter = struct.unpack_from(">I", body, 1)[0]
            counters.append(counter)
            pub.verify(
                body[5:],
                app + b"\x01" + body[1:5] + c2,
                ec.ECDSA(hashes.SHA256()),
            )
        self.assertLess(counters[0], counters[1])

    def test_denied_user_presence_returns_6985(self):
        token = u2f.U2FToken(confirm=lambda action, app: False)
        apdu = b"\x00\x01\x00\x00\x00\x00\x40" + (b"\x01" * 64) + b"\x00\x00"
        self.assertEqual(token.handle_apdu(apdu), b"\x69\x85")

    def test_state_store_persists_master_key_and_counter(self):
        with tempfile.TemporaryDirectory() as tmp:
            t1 = u2f.U2FToken.from_directory(tmp, confirm=lambda a, p: True)
            ch, app = b"\x01" * 32, b"\x02" * 32
            _, kh, _, _ = self._register(t1, ch, app)
            resp1 = t1.handle_apdu(self._auth_apdu(u2f.AUTH_ENFORCE_UP, ch, app, kh))
            c1 = struct.unpack_from(">I", resp1, 1)[0]
            mode = stat.S_IMODE(os.stat(os.path.join(tmp, "u2f_state.json")).st_mode)
            self.assertEqual(mode, 0o600)

            # Reload from disk — same key handle still authenticates with counter + 1.
            t2 = u2f.U2FToken.from_directory(tmp, confirm=lambda a, p: True)
            resp2 = t2.handle_apdu(self._auth_apdu(u2f.AUTH_ENFORCE_UP, ch, app, kh))
            self.assertEqual(resp2[-2:], b"\x90\x00")
            c2 = struct.unpack_from(">I", resp2, 1)[0]
            self.assertEqual(c2, c1 + 1)

            # Registration metadata and auth count are recorded and shown by `keys`.
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(zu.main(["keys", "--state-dir", tmp]), 0)
            out = buf.getvalue()
            self.assertIn(app.hex(), out)
            self.assertIn("CN=ZeroFlip U2F Dev Key", out)
            self.assertIn("Uses       : 2", out)

            # Friendly label can be set by index and resolves in label_for().
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(
                    zu.main(["keys", "--state-dir", tmp, "--label", "1", "demo.yubico.com"]),
                    0,
                )
            self.assertIn("Label      : demo.yubico.com", buf.getvalue())
            reloaded = u2f.StateStore(tmp)
            self.assertEqual(reloaded.label_for(app), "demo.yubico.com")

            # Missing target fails cleanly, and blank label clears it.
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(
                    zu.main(["keys", "--state-dir", tmp, "--label", "99", "nope"]),
                    1,
                )
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(
                    zu.main(["keys", "--state-dir", tmp, "--label", "1", ""]),
                    0,
                )
            self.assertIsNone(u2f.StateStore(tmp).label_for(app))

    def test_keys_empty_state_dir_is_clean(self):
        with tempfile.TemporaryDirectory() as tmp:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(zu.main(["keys", "--state-dir", tmp]), 0)
            self.assertIn("No saved U2F state", buf.getvalue())

    def test_verbosity_levels_control_logged_detail(self):
        import ctaphid

        def run_level(level, confirm_ok):
            logs = []
            token = u2f.U2FToken(confirm=lambda a, p: confirm_ok)
            srv = zu.U2FServer(token, lambda pkt: None, on_event=logs.append,
                               verbosity=level)
            apdu = b"\x00\x01\x00\x00\x00\x00\x40" + (b"\x11" * 32) + (b"\x22" * 32) + b"\x00\x00"
            for pkt in ctaphid.encode_message(1, ctaphid.CMD_MSG, apdu):
                srv.handle_report(pkt)
            return "\n".join(logs)

        l1 = run_level(1, False)
        self.assertEqual(l1, "")

        l2 = run_level(2, False)
        self.assertIn("poll waiting for UP", l2)
        self.assertNotIn("RX APDU", l2)

        l3 = run_level(3, True)
        self.assertIn("RX APDU REGISTER", l3)
        self.assertIn("22222222", l3)
        self.assertIn("TX RESP REGISTER", l3)
        self.assertNotIn("RX[64B]", l3)

        l4 = run_level(4, True)
        self.assertIn("RX[64B]", l4)
        self.assertIn("TX[1/", l4)

        with self.assertRaises(SystemExit):
            with contextlib.redirect_stderr(io.StringIO()):
                zu.build_parser().parse_args(["run", "--verbosity", "5"])

    def test_cbor_probe_label_and_poll_suppression_and_cancel(self):
        import ctaphid

        logs = []
        state = {"ok": False, "cancelled": False}

        def on_cancel():
            state["cancelled"] = True
            return True

        token = u2f.U2FToken(confirm=lambda a, p: state["ok"])
        srv = zu.U2FServer(token, lambda pkt: None, on_event=logs.append,
                           on_cancel=on_cancel, verbosity=2)

        # 1. CBOR probe (0x90) is clearly labelled instead of UNKNOWN.
        for pkt in ctaphid.encode_message(1, ctaphid.CMD_CBOR, b"\x04"):
            srv.handle_report(pkt)
        self.assertTrue(any("CBOR probe (0x90)" in line for line in logs))
        self.assertFalse(any("UNKNOWN" in line for line in logs))

        # 2. Repeated 6985 polls and WINKs are collapsed until approval.
        apdu = b"\x00\x01\x00\x00\x00\x00\x40" + (b"\x11" * 32) + (b"\x22" * 32) + b"\x00\x00"
        for _ in range(4):
            for pkt in ctaphid.encode_message(1, ctaphid.CMD_MSG, apdu):
                srv.handle_report(pkt)
            for pkt in ctaphid.encode_message(1, ctaphid.CMD_WINK, b""):
                srv.handle_report(pkt)
        state["ok"] = True
        for pkt in ctaphid.encode_message(1, ctaphid.CMD_MSG, apdu):
            srv.handle_report(pkt)
        joined = "\n".join(logs)
        self.assertIn("3 polls, 4 winks suppressed", joined)
        self.assertIn("REGISTER -> SW 9000", joined)

        # 3. CANCEL invokes on_cancel callback and logs clearly.
        for pkt in ctaphid.encode_message(1, ctaphid.CMD_CANCEL, b""):
            srv.handle_report(pkt)
        self.assertTrue(state["cancelled"])
        self.assertTrue(any("pending prompt aborted" in line for line in logs))

    def test_pending_approval_cancel_resets_waiting_state(self):
        pa = zu.PendingApproval(auto_approve=False, timeout_s=5.0)
        self.assertFalse(pa.cancel())
        with pa._lock:
            pa._pending_key = ("REGISTER", b"\x01" * 32)
            pa._status = "waiting"
            pa._started = 1e12
        self.assertTrue(pa.cancel())
        self.assertTrue(pa._cancel_evt.is_set())
        self.assertIsNone(pa._pending_key)
        self.assertEqual(pa._status, "idle")

    def test_cli_self_test_passes(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = zu.main(["self-test"])
        self.assertEqual(code, 0)
        self.assertIn("PASSED", buf.getvalue())

    def test_pending_approval_polling_state_machine(self):
        # Verify non-blocking CTAP1 polling semantics without touching stdin.
        pa = zu.PendingApproval(auto_approve=False, timeout_s=5.0)
        key = ("REGISTER", b"\x42" * 32)
        with pa._lock:
            pa._pending_key = key
            pa._status = "waiting"
            pa._started = 1e12
        self.assertFalse(pa(*key))
        with pa._lock:
            pa._status = "approved"
        self.assertTrue(pa(*key))
        # Consumed approval resets state to idle.
        self.assertIsNone(pa._pending_key)
        self.assertEqual(pa._status, "idle")


if __name__ == "__main__":
    unittest.main()
