"""Unit tests for the minimal canonical CBOR codec."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cbor                                                   # noqa: E402


class CBORTests(unittest.TestCase):

    def test_round_trip_primitives_and_nested_structures(self):
        samples = [
            0, 23, 24, 255, 256, 65535, 65536, 0xFFFFFFFF, 0x123456789ABCDEF0,
            -1, -7, -24, -25, -1000,
            b"", b"\x01\x02\x03", bytes(range(256)),
            "", "FIDO_2_0", "demo.yubico.com",
            True, False, None,
            [1, "two", b"\x03", {"a": True, "b": None}],
            {1: 2, 3: -7, -1: 1, -2: b"\xAA" * 32, -3: b"\xBB" * 32},
        ]
        for value in samples:
            self.assertEqual(cbor.decode(cbor.encode(value)), value, repr(value))

    def test_canonical_map_key_ordering(self):
        # Shorter encoded keys come first, then lexicographical byte order.
        # In CBOR: 1 -> 0x01, 3 -> 0x03, -1 -> 0x20, -2 -> 0x21, -3 -> 0x22.
        encoded = cbor.encode({-3: 0, 3: 0, -1: 0, 1: 0, -2: 0})
        self.assertEqual(encoded, bytes.fromhex("a501000300200021002200"))

        # Text key "b" (2B) sorts before "aa" (3B).
        encoded_str = cbor.encode({"aa": 1, "b": 2})
        self.assertEqual(encoded_str, bytes.fromhex("a261620262616101"))

    def test_rejects_truncated_and_trailing_data(self):
        with self.assertRaises(cbor.CBORError):
            cbor.decode(b"")
        with self.assertRaises(cbor.CBORError):
            cbor.decode(b"\x44\x01\x02")  # bstr len 4, only 2 bytes
        with self.assertRaises(cbor.CBORError):
            cbor.decode(b"\x01\x02")      # trailing byte


if __name__ == "__main__":
    unittest.main()
