"""Unit tests for BER-TLV and EMV DOL parsing."""

from __future__ import annotations

import unittest

from si512.tlv import TLVError, find_all_tags, find_tag, format_tlv, parse_dol, parse_tlv


class TestTLV(unittest.TestCase):
    def test_parse_ppse_response(self) -> None:
        # Synthetic EMV PPSE FCI response:
        # 6F (FCI) -> 84 ("2PAY.SYS.DDF01"), A5 -> BF0C -> 61 (4F=Visa AID, 50="VISA", 87=01)
        inner_61 = bytes.fromhex("4F07A0000000031010" "500456495341" "870101")
        t61 = bytes([0x61, len(inner_61)]) + inner_61
        tbf0c = bytes([0xBF, 0x0C, len(t61)]) + t61
        ta5 = bytes([0xA5, len(tbf0c)]) + tbf0c
        t84 = bytes([0x84, 0x0E]) + b"2PAY.SYS.DDF01"
        ppse = bytes([0x6F, len(t84) + len(ta5)]) + t84 + ta5

        nodes = parse_tlv(ppse)
        self.assertEqual(len(nodes), 1)
        self.assertEqual(nodes[0].tag_hex, "6F")
        self.assertTrue(nodes[0].is_constructed)

        df = find_tag(nodes, 0x84)
        assert df is not None
        self.assertEqual(df.value, b"2PAY.SYS.DDF01")

        aid = find_tag(nodes, 0x4F)
        assert aid is not None
        self.assertEqual(aid.value.hex().upper(), "A0000000031010")

        label = find_tag(nodes, 0x50)
        assert label is not None
        self.assertEqual(label.value.decode("ascii"), "VISA")

    def test_parse_multiple_aids_and_padding(self) -> None:
        a1 = bytes.fromhex("61094F07A0000000031010")
        a2 = bytes.fromhex("61094F07A0000000041010")
        raw = b"\x00\xFF" + a1 + b"\x00" + a2 + b"\xFF"
        nodes = parse_tlv(raw)
        apps = find_all_tags(nodes, 0x61)
        self.assertEqual(len(apps), 2)
        aids = [n.value.hex().upper() for n in find_all_tags(apps, 0x4F)]
        self.assertEqual(aids, ["A0000000031010", "A0000000041010"])

    def test_long_length_encoding(self) -> None:
        # Primitive tag 0x80 with 130-byte payload (0x81 0x82 length)
        payload = bytes(range(130))
        raw = bytes([0x80, 0x81, len(payload)]) + payload
        nodes = parse_tlv(raw)
        self.assertEqual(len(nodes), 1)
        self.assertEqual(nodes[0].tag, 0x80)
        self.assertFalse(nodes[0].is_constructed)
        self.assertEqual(nodes[0].value, payload)

        # Constructed tag 0x70 wrapping that 133-byte primitive TLV
        wrapped = bytes([0x70, 0x81, len(raw)]) + raw
        outer = parse_tlv(wrapped)
        self.assertEqual(len(outer), 1)
        self.assertEqual(outer[0].tag, 0x70)
        self.assertTrue(outer[0].is_constructed)
        self.assertEqual(len(outer[0].children), 1)
        self.assertEqual(outer[0].children[0].value, payload)

    def test_parse_dol_pdol(self) -> None:
        # Typical Visa qVSDC PDOL: TTQ(9F66, 4), Amount(9F02, 6), Country(9F1A, 2), Currency(5F2A, 2), UN(9F37, 4)
        pdol = bytes.fromhex("9F6604 9F0206 9F1A02 5F2A02 9F3704")
        entries = parse_dol(pdol)
        self.assertEqual(
            entries,
            [
                (0x9F66, 4),
                (0x9F02, 6),
                (0x9F1A, 2),
                (0x5F2A, 2),
                (0x9F37, 4),
            ],
        )

    def test_format_tlv_redaction(self) -> None:
        raw = bytes.fromhex("5A084111111111111234" "500456495341")
        nodes = parse_tlv(raw)
        rendered = format_tlv(nodes, redact_tags={0x5A})
        self.assertIn("<REDACTED 8 bytes>", rendered)
        self.assertNotIn("41 11", rendered)
        self.assertIn("50 (Application Label): 56 49 53 41", rendered)

    def test_malformed_tlv_raises(self) -> None:
        with self.assertRaises(TLVError):
            parse_tlv(bytes.fromhex("9F"))          # truncated multi-byte tag
        with self.assertRaises(TLVError):
            parse_tlv(bytes.fromhex("50"))          # missing length
        with self.assertRaises(TLVError):
            parse_tlv(bytes.fromhex("50 80 01 00")) # indefinite length
        with self.assertRaises(TLVError):
            parse_tlv(bytes.fromhex("50 05 01 02")) # truncated value


if __name__ == "__main__":
    unittest.main()
