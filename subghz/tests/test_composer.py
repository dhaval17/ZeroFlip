"""Unit tests for the built-in custom signal composer (encoders + CLI)."""

import contextlib
import io
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import protocols                   # noqa: E402
import subfile                     # noqa: E402
import zeroflip_subghz as zsub     # noqa: E402


class ComposerTests(unittest.TestCase):

    def test_protocol_encode_decode_roundtrips(self):
        cases = [
            ("ev1527", "0x0FBA61", "EV1527", 0x0FBA61),
            ("ht12e", "0xA5C", "HT12E", 0xA5C),
            ("came12", "0xABC", "Came-12", 0xABC),
            ("came24", "0x123456", "Came-24", 0x123456),
            ("nice12", "0x5A3", "NiceFLO-12", 0x5A3),
            ("nice24", "0x654321", "NiceFLO-24", 0x654321),
        ]
        for proto, val, expect_name, expect_code in cases:
            pulses, _, _, _ = protocols.encode_custom_signal(proto, val)
            # Strip optional trailing long sync LOW for direct decode.
            seq = pulses[:-1] if pulses[-1] < -2000 else pulses
            dec = protocols.decode_burst_primary(seq)
            self.assertIsNotNone(dec, f"failed to decode {proto}")
            self.assertEqual(dec.protocol, expect_name)
            self.assertEqual(dec.code, expect_code)

    def test_pt2262_tristate_encode_roundtrip(self):
        pulses, te, code, _ = protocols.encode_custom_signal("pt2262", "0011 FF00 110F")
        self.assertEqual(te, 334)
        self.assertEqual(protocols.pt2262_tristate(code, 24), "0011FF00110F")
        dec = protocols.decode_burst_primary(pulses[:-1])
        self.assertIsNotNone(dec)
        self.assertEqual(dec.code, code)

    def test_custom_bits_and_raw_encodings(self):
        ook = protocols.encode_raw_bits("11001", mode="ook", te_us=250)
        self.assertEqual(ook, [500, -500, 250])

        man = protocols.encode_raw_bits("01", mode="manchester", te_us=200)
        self.assertEqual(man, [200, -400, 200])

        pwm = protocols.encode_raw_bits("10", mode="pwm", te_us=300)
        self.assertEqual(pwm, [900, -300, 300, -900, 300])

        raw = protocols.parse_raw_timings("350, -1050 1050 -350")
        self.assertEqual(raw, [350, -1050, 1050, -350])

    def test_cli_compose_save_and_tx_guard(self):
        with tempfile.TemporaryDirectory() as td:
            raw_out = os.path.join(td, "custom.sub")
            princ_out = os.path.join(td, "key.sub")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = zsub.main([
                    "compose",
                    "--protocol", "ev1527",
                    "--value", "0x123456",
                    "--save", raw_out,
                    "--save-princeton", princ_out,
                ])
            self.assertEqual(rc, 0)
            self.assertIn("Waveform", buf.getvalue())
            self.assertIn("0x123456", buf.getvalue())
            sf = subfile.load_sub_file(raw_out)
            self.assertEqual(sf.frequency_hz, 433_920_000)
            with open(princ_out, encoding="utf-8") as fh:
                self.assertIn("00 00 00 00 00 12 34 56", fh.read())

        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = zsub.main(["compose", "--protocol", "ev1527", "--value", "0x123456", "--tx"])
        self.assertEqual(rc, 2)
        self.assertIn("--confirm-tx", err.getvalue())


if __name__ == "__main__":
    unittest.main()
