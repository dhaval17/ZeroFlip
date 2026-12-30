"""Unit tests for the zeroflip_nfc CLI helpers (no hardware required)."""

import contextlib
import io
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import nfcfile                                                # noqa: E402
import zeroflip_nfc as zn                                     # noqa: E402
from si512.cards import CardInfo                              # noqa: E402


class ParserTests(unittest.TestCase):

    def parse(self, *argv):
        return zn.build_parser().parse_args(list(argv))

    def test_every_subcommand_parses(self):
        self.assertEqual(self.parse("info").command, "info")
        self.assertEqual(self.parse("scan", "-s", "10").seconds, 10)
        self.assertEqual(self.parse("read", "--save", "badge").save, "badge")
        self.assertEqual(self.parse("dump-mifare", "--key", "A0A1A2A3A4A5").key,
                         bytes.fromhex("A0A1A2A3A4A5"))
        self.assertEqual(self.parse("read-ntag").command, "read-ntag")
        self.assertFalse(self.parse("emv").unmasked)
        self.assertFalse(self.parse("emv").continuous)
        self.assertEqual(self.parse("emv").pause, 1.0)
        emv_cont = self.parse("emv", "--unmasked", "--continuous", "--pause", "0")
        self.assertTrue(emv_cont.unmasked)
        self.assertTrue(emv_cont.continuous)
        self.assertEqual(emv_cont.pause, 0.0)
        self.assertEqual(self.parse("emv", "--continuous", "--pause", "2.5").pause, 2.5)
        pos = self.parse("pos")
        self.assertEqual(str(pos.amount), "1.00")
        self.assertEqual(pos.currency, "USD")
        self.assertFalse(pos.unmasked)
        pos_custom = self.parse("pos", "--amount", "25.50", "--currency", "inr", "--unmasked", "--tlv")
        self.assertEqual(str(pos_custom.amount), "25.50")
        self.assertEqual(pos_custom.currency, "INR")
        self.assertTrue(pos_custom.unmasked)
        self.assertTrue(pos_custom.tlv)
        self.assertEqual(self.parse("probe").command, "probe")
        self.assertEqual(self.parse("probe", "-s", "15").seconds, 15)
        self.assertEqual(self.parse("list").command, "list")
        self.assertEqual(self.parse("show", "badge").name, "badge")

    def test_no_command_returns_2(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(zn.main([]), 2)

    def test_bad_key_length_is_refused(self):
        with self.assertRaises(SystemExit):
            with contextlib.redirect_stderr(io.StringIO()):
                self.parse("dump-mifare", "--key", "AABB")

    def test_bad_emv_pause_is_refused(self):
        for bad in (
            ("emv", "--pause", "-0.1"),
            ("emv", "--pause", "nan"),
            ("emv", "--pause", "inf"),
            ("emv", "--pause", "abc"),
        ):
            with self.assertRaises(SystemExit):
                with contextlib.redirect_stderr(io.StringIO()):
                    self.parse(*bad)

    def test_bad_pos_amount_or_currency_is_refused(self):
        for bad in (
            ("pos", "--amount", "-1"),
            ("pos", "--amount", "1.234"),
            ("pos", "--amount", "abc"),
            ("pos", "--currency", "XYZ"),
        ):
            with self.assertRaises(SystemExit):
                with contextlib.redirect_stderr(io.StringIO()):
                    self.parse(*bad)


class ListAndShowTests(unittest.TestCase):

    def test_list_and_show_saved_card(self):
        card = CardInfo(uid_bytes=(0xAB, 0x36, 0x2D, 0x63),
                        atqa_bytes=(0x04, 0x00), sak_byte=0x08)
        with tempfile.TemporaryDirectory() as tmp:
            nfcfile.save(nfcfile.NFCDevice.from_card(card, {0: b"\x01" * 16}),
                         os.path.join(tmp, "office.nfc"))
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = zn.main(["list", "--dir", tmp])
            self.assertEqual(code, 0)
            self.assertIn("office", buf.getvalue())
            self.assertIn("AB:36:2D:63", buf.getvalue())
            self.assertIn("1/1 blocks", buf.getvalue())

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = zn.main(["show", "office", "--dir", tmp])
            self.assertEqual(code, 0)
            self.assertIn("Mifare Classic", buf.getvalue())
            self.assertIn("Block  0:", buf.getvalue())

    def test_list_empty_directory_is_clean(self):
        with tempfile.TemporaryDirectory() as tmp:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = zn.main(["list", "--dir", tmp])
            self.assertEqual(code, 0)
            self.assertIn("No saved NFC cards", buf.getvalue())

    def test_show_missing_card_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(zn.main(["show", "nope", "--dir", tmp]), 1)


class DesfireDecoderTests(unittest.TestCase):

    def test_decodes_desfire_ev1_4k_frames(self):
        frames = [
            bytes.fromhex("04 01 01 01 00 18 05"),
            bytes.fromhex("04 01 01 01 04 18 05"),
            bytes.fromhex("04 5E 47 1A 0D 77 80 B9 0C 23 4D 20 32 23"),
        ]
        decoded = zn.decode_desfire_version(frames)
        self.assertIsNotNone(decoded)
        self.assertEqual(decoded["Vendor"], "NXP Semiconductors (0x04)")
        self.assertEqual(decoded["Chip"], "MIFARE DESFire EV1 (subtype 0x01)")
        self.assertEqual(decoded["HW"], "v1.0")
        self.assertEqual(decoded["SW"], "v1.4")
        self.assertEqual(decoded["Storage"], "4 KB")
        self.assertEqual(decoded["Protocol"], "ISO/IEC 14443-4")
        self.assertEqual(decoded["UID"], "04:5E:47:1A:0D:77:80")
        self.assertEqual(decoded["Batch"], "B9 0C 23 4D 20")
        self.assertEqual(decoded["Produced"], "Week 32, 2023")

    def test_short_or_empty_frames_return_none(self):
        self.assertIsNone(zn.decode_desfire_version([]))
        self.assertIsNone(zn.decode_desfire_version([b"\x04\x01"]))

    def test_describe_sw_known_and_unknown(self):
        self.assertEqual(zn._describe_sw(0x6A, 0x82), "file / app not found")
        self.assertEqual(zn._describe_sw(0x6D, 0x00), "command not supported")
        self.assertEqual(zn._describe_sw(0x91, 0xAE), "authentication required")
        self.assertEqual(zn._describe_sw(0x91, 0x00), "OK")
        self.assertEqual(zn._describe_sw(0x99, 0x99), "")


if __name__ == "__main__":
    unittest.main()
