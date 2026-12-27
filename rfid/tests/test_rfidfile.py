"""Tests for Flipper .rfid files."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import em4100                                   # noqa: E402
import rfidfile                                 # noqa: E402

# Flipper's own example, copied from its lfrfid_file_format documentation.
EXAMPLE = """Filetype: Flipper RFID key
Version: 1
Key type: EM4100
Data: 01 23 45 67 89
"""


class RFIDFileTests(unittest.TestCase):

    def test_flippers_example_loads(self):
        self.assertEqual(rfidfile.parse(EXAMPLE).card.hex, "0123456789")

    def test_we_write_exactly_what_flipper_documents(self):
        card = em4100.Card(bytes.fromhex("0123456789"))
        self.assertEqual(rfidfile.format(card), EXAMPLE)

    def test_windows_line_endings_and_comments(self):
        text = EXAMPLE.replace("Version", "# copied over\nVersion")
        text = text.replace("\n", "\r\n")
        self.assertEqual(rfidfile.parse(text).card.hex, "0123456789")

    def test_the_faster_em4100_types_are_the_same_card(self):
        for name in ("EM4100/32", "EM4100/16"):
            key = rfidfile.parse(EXAMPLE.replace("EM4100", name))
            self.assertEqual(key.key_type, name)
            self.assertEqual(key.card.hex, "0123456789")

    def test_other_key_types_load_but_are_not_em4100_cards(self):
        text = EXAMPLE.replace("EM4100", "H10301").replace(" 67 89", "")
        key = rfidfile.parse(text)
        self.assertEqual(key.key_type, "H10301")
        self.assertEqual(key.data, bytes.fromhex("012345"))
        self.assertIsNone(key.card)

    def test_broken_files_are_refused(self):
        broken = {
            "empty": "",
            "another filetype": EXAMPLE.replace("RFID key", "NFC device"),
            "a newer version": EXAMPLE.replace("Version: 1", "Version: 2"),
            "no version": EXAMPLE.replace("Version: 1\n", ""),
            "no key type": EXAMPLE.replace("Key type: EM4100\n", ""),
            "no data": EXAMPLE.replace("Data: 01 23 45 67 89\n", ""),
            "empty data": EXAMPLE.replace("01 23 45 67 89", ""),
            "not hex": EXAMPLE.replace("89", "ZZ"),
            "too big for a byte": EXAMPLE.replace("89", "189"),
            "negative": EXAMPLE.replace("89", "-1"),
            "too short": EXAMPLE.replace(" 89", ""),
            "too long": EXAMPLE.replace("89", "89 AB"),
        }
        for why, text in broken.items():
            with self.subTest(why):
                with self.assertRaises(rfidfile.RFIDFileError):
                    rfidfile.parse(text)

    def test_saving_and_loading(self):
        card = em4100.Card(bytes.fromhex("3500A1B2C3"))
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "office.rfid")
            rfidfile.save(card, path)
            self.assertEqual(rfidfile.load(path).card, card)

    def test_a_saved_card_is_not_replaced_by_accident(self):
        first = em4100.Card(bytes.fromhex("3500A1B2C3"))
        second = em4100.Card(bytes.fromhex("0123456789"))
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "office.rfid")
            rfidfile.save(first, path)
            with self.assertRaises(FileExistsError):
                rfidfile.save(second, path)
            self.assertEqual(rfidfile.load(path).card, first)
            rfidfile.save(second, path, overwrite=True)
            self.assertEqual(rfidfile.load(path).card, second)

    def test_a_binary_file_is_an_error_not_a_crash(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "x.rfid")
            with open(path, "wb") as f:
                f.write(b"\xff\xfe\x00\x80")
            with self.assertRaises(rfidfile.RFIDFileError):
                rfidfile.load(path)


if __name__ == "__main__":
    unittest.main()
