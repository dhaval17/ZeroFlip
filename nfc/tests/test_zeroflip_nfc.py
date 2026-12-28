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
        self.assertTrue(self.parse("emv", "--unmasked").unmasked)
        self.assertEqual(self.parse("list").command, "list")
        self.assertEqual(self.parse("show", "badge").name, "badge")

    def test_no_command_returns_2(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(zn.main([]), 2)

    def test_bad_key_length_is_refused(self):
        with self.assertRaises(SystemExit):
            with contextlib.redirect_stderr(io.StringIO()):
                self.parse("dump-mifare", "--key", "AABB")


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


if __name__ == "__main__":
    unittest.main()
