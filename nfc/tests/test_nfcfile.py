"""Unit tests for Flipper Zero `.nfc` file parsing and formatting."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import nfcfile                                                # noqa: E402
from si512.cards import CardInfo                              # noqa: E402


class NFCFileTests(unittest.TestCase):

    def test_round_trips_card_metadata_and_swaps_atqa(self):
        card = CardInfo(uid_bytes=(0xAB, 0x36, 0x2D, 0x63),
                        atqa_bytes=(0x04, 0x00), sak_byte=0x08)
        text = nfcfile.format_device(nfcfile.NFCDevice.from_card(card))
        self.assertIn("Filetype: Flipper NFC device", text)
        self.assertIn("Version: 4", text)
        self.assertIn("Device type: Mifare Classic", text)
        self.assertIn("UID: AB 36 2D 63", text)
        self.assertIn("ATQA: 00 04", text)
        self.assertIn("SAK: 08", text)

        parsed = nfcfile.parse(text)
        self.assertEqual(parsed.uid, "AB:36:2D:63")
        self.assertEqual(parsed.atqa_wire, (0x04, 0x00))
        self.assertEqual(parsed.sak_byte, 0x08)
        self.assertEqual(parsed.resolved_device_type, "Mifare Classic")

    def test_round_trips_mifare_blocks_including_unknowns(self):
        card = CardInfo(uid_bytes=(0x11, 0x22, 0x33, 0x44),
                        atqa_bytes=(0x04, 0x00), sak_byte=0x08)
        blocks = {0: bytes(range(16)), 1: None}
        text = nfcfile.format_device(nfcfile.NFCDevice.from_card(card, blocks))
        self.assertIn("Mifare Classic type: 1K", text)
        self.assertIn("Data format version: 2", text)
        self.assertIn("Block 1: " + nfcfile.UNKNOWN_BLOCK, text)

        parsed = nfcfile.parse(text)
        self.assertEqual(parsed.blocks[0], bytes(range(16)))
        self.assertIsNone(parsed.blocks[1])

    def test_rejects_bad_filetype_and_version(self):
        with self.assertRaises(nfcfile.NFCFileError):
            nfcfile.parse("Filetype: Something Else\nVersion: 4\n")
        with self.assertRaises(nfcfile.NFCFileError):
            nfcfile.parse("Filetype: Flipper NFC device\nVersion: 99\n")

    def test_rejects_bad_block_length(self):
        bad = (
            "Filetype: Flipper NFC device\n"
            "Version: 4\n"
            "Device type: Mifare Classic\n"
            "UID: 11 22 33 44\n"
            "Block 0: 01 02 03\n"
        )
        with self.assertRaises(nfcfile.NFCFileError):
            nfcfile.parse(bad)

    def test_save_refuses_overwrite_unless_asked(self):
        card = CardInfo(uid_bytes=(0x04, 0x11, 0x22, 0x33, 0x44, 0x55, 0x66),
                        atqa_bytes=(0x44, 0x00), sak_byte=0x00)
        dev = nfcfile.NFCDevice.from_card(card)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "tag.nfc")
            nfcfile.save(dev, path)
            with self.assertRaises(FileExistsError):
                nfcfile.save(dev, path)
            nfcfile.save(dev, path, overwrite=True)
            loaded = nfcfile.load(path)
            self.assertEqual(loaded.resolved_device_type, "NTAG/Ultralight")
            self.assertEqual(loaded.uid, "04:11:22:33:44:55:66")


if __name__ == "__main__":
    unittest.main()
