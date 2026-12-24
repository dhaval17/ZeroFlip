"""Tests for reading and writing Flipper .ir files."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import irfile  # noqa: E402
import irproto  # noqa: E402

REMOTES = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "remotes")

SAMPLE = """Filetype: IR signals file
Version: 1
#
name: Power
type: parsed
protocol: NEC
address: 04 00 00 00
command: 08 00 00 00
#
name: Raw_btn
type: raw
frequency: 38000
duty_cycle: 0.330000
data: 9000 4500 560 560 560 1690
"""


class HexByteTests(unittest.TestCase):
    def test_little_endian_decode(self):
        self.assertEqual(irfile._hex_bytes_to_int("04 00 00 00"), 0x04)
        self.assertEqual(irfile._hex_bytes_to_int("34 12 00 00"), 0x1234)

    def test_encode_is_little_endian(self):
        self.assertEqual(irfile.int_to_hex_bytes(0x1234), "34 12 00 00")
        self.assertEqual(irfile.int_to_hex_bytes(0x04), "04 00 00 00")

    def test_hex_bytes_round_trip(self):
        for value in (0, 0x04, 0x1234, 0xABCDEF):
            self.assertEqual(irfile._hex_bytes_to_int(irfile.int_to_hex_bytes(value)),
                             value)


class ParseTests(unittest.TestCase):
    def test_parses_both_signal_types(self):
        signals = irfile.parse(SAMPLE)
        self.assertEqual(len(signals), 2)
        parsed, raw = signals
        self.assertEqual(parsed, {"name": "Power", "type": "parsed",
                                  "protocol": "NEC", "address": 0x04, "command": 0x08})
        self.assertEqual(raw["type"], "raw")
        self.assertEqual(raw["data"], [9000, 4500, 560, 560, 560, 1690])
        self.assertEqual(raw["frequency"], 38000)

    def test_a_parsed_signal_missing_a_field_is_rejected(self):
        bad = "#\nname: X\ntype: parsed\nprotocol: NEC\naddress: 01 00 00 00\n"
        with self.assertRaises(irfile.IRFileError):
            irfile.parse(bad)

    def test_a_raw_signal_with_no_data_is_rejected(self):
        bad = "#\nname: X\ntype: raw\nfrequency: 38000\n"
        with self.assertRaises(irfile.IRFileError):
            irfile.parse(bad)

    def test_an_unknown_type_is_rejected(self):
        with self.assertRaises(irfile.IRFileError):
            irfile.parse("#\nname: X\ntype: magic\n")


class FormatTests(unittest.TestCase):
    def test_format_then_parse_round_trip(self):
        signals = irfile.parse(SAMPLE)
        self.assertEqual(irfile.parse(irfile.format(signals)), signals)

    def test_output_has_the_header(self):
        self.assertTrue(irfile.format([]).startswith("Filetype: IR signals file"))

    def test_save_then_load(self):
        signals = irfile.parse(SAMPLE)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "x.ir")
            irfile.save(signals, path)
            self.assertEqual(irfile.load(path), signals)


class ShippedRemoteTests(unittest.TestCase):
    def test_every_shipped_remote_parses_and_its_signals_encode(self):
        checked = 0
        for fn in sorted(os.listdir(REMOTES)):
            if not fn.endswith(".ir"):
                continue
            signals = irfile.load(os.path.join(REMOTES, fn))
            self.assertTrue(signals, "%s has no signals" % fn)
            for sig in signals:
                if sig["type"] == "parsed":
                    # A shipped parsed signal must be a protocol we can transmit.
                    self.assertIn(sig["protocol"], irproto.SUPPORTED,
                                  "%s: %s" % (fn, sig["protocol"]))
                    irproto.encode(sig)
                checked += 1
        self.assertGreater(checked, 0)


if __name__ == "__main__":
    unittest.main()
