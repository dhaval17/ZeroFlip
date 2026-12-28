"""Hardware-free unit tests for the contactless EMV reader."""

from __future__ import annotations

import datetime
import unittest

from si512.emv import EMVReader, build_pdol_data, format_expiry, mask_pan, parse_afl, parse_track2


def _tlv(tag: bytes, value: bytes) -> bytes:
    assert len(value) < 0x80
    return tag + bytes([len(value)]) + value


class FakeIsoDep:
    """Minimal IsoDep stand-in replying to scripted APDU commands."""

    def __init__(self, handler):
        self._handler = handler
        self.apdus: list[bytes] = []

    def transceive_apdu(self, apdu: bytes) -> tuple[bytes, int, int]:
        self.apdus.append(apdu)
        return self._handler(apdu)


class TestEMV(unittest.TestCase):
    def test_mask_pan_and_expiry(self) -> None:
        self.assertEqual(mask_pan("4111111111111234"), "4111 11** **** 1234")
        self.assertEqual(mask_pan("4111 1111 1111 1234"), "4111 11** **** 1234")
        self.assertEqual(format_expiry("2912"), "12/29")
        self.assertIsNone(format_expiry(None))

    def test_parse_afl_and_track2(self) -> None:
        entries = parse_afl(bytes.fromhex("08 01 02 00 10 01 01 01"))
        self.assertEqual(len(entries), 2)
        self.assertEqual((entries[0].sfi, entries[0].first_record, entries[0].last_record), (1, 1, 2))
        self.assertEqual((entries[1].sfi, entries[1].first_record, entries[1].last_record), (2, 1, 1))

        pan, exp = parse_track2(bytes.fromhex("4111111111111234D2912201123456789F"))
        self.assertEqual(pan, "4111111111111234")
        self.assertEqual(exp, "2912")

    def test_build_pdol_data(self) -> None:
        pdol = bytes.fromhex("9F6604 9F0206 9F1A02 5F2A02 9A03 9F3704")
        built = build_pdol_data(
            pdol,
            country_code=0x0356,
            currency_code=0x0356,
            unpredictable_number=b"\x01\x02\x03\x04",
            date=datetime.date(2026, 12, 28),
        )
        self.assertEqual(
            built,
            bytes.fromhex(
                "36004000"      # 9F66 TTQ
                "000000000000"  # 9F02 Amount = 0
                "0356"          # 9F1A Country
                "0356"          # 5F2A Currency
                "261228"        # 9A Date
                "01020304"      # 9F37 UN
            ),
        )

    def test_build_pdol_data_with_amount(self) -> None:
        pdol = bytes.fromhex("9F6604 9F0206 9F1A02 5F2A02 9A03 9F3704")
        built = build_pdol_data(
            pdol,
            amount_cents=100,  # $1.00 USD
            country_code=0x0840,
            currency_code=0x0840,
            unpredictable_number=b"\x01\x02\x03\x04",
            date=datetime.date(2026, 12, 28),
        )
        self.assertEqual(
            built,
            bytes.fromhex(
                "36004000"      # 9F66 TTQ
                "000000000100"  # 9F02 Amount = $1.00
                "0840"          # 9F1A Country = US
                "0840"          # 5F2A Currency = USD
                "261228"        # 9A Date
                "01020304"      # 9F37 UN
            ),
        )

    def test_full_emv_flow_format2_with_record(self) -> None:
        visa_aid = bytes.fromhex("A0000000031010")
        ppse = _tlv(
            b"\x6F",
            _tlv(b"\x84", b"2PAY.SYS.DDF01")
            + _tlv(
                b"\xA5",
                _tlv(
                    b"\xBF\x0C",
                    _tlv(
                        b"\x61",
                        _tlv(b"\x4F", visa_aid) + _tlv(b"\x50", b"VISA CREDIT") + _tlv(b"\x87", b"\x01"),
                    ),
                ),
            ),
        )
        fci = _tlv(
            b"\x6F",
            _tlv(b"\x84", visa_aid)
            + _tlv(
                b"\xA5",
                _tlv(b"\x50", b"VISA CREDIT") + _tlv(b"\x9F\x38", bytes.fromhex("9F66049F0206")),
            ),
        )
        gpo = _tlv(
            b"\x77",
            _tlv(b"\x82", b"\x20\x00") + _tlv(b"\x94", bytes.fromhex("08010100")),
        )
        rec = _tlv(
            b"\x70",
            _tlv(b"\x57", bytes.fromhex("4111111111111234D2912201000000000F"))
            + _tlv(b"\x5F\x20", b"DOE/JOHN")
            + _tlv(b"\x5F\x28", b"\x03\x56")
            + _tlv(b"\x5F\x34", b"\x01"),
        )

        def handler(apdu: bytes) -> tuple[bytes, int, int]:
            if apdu[:4] == b"\x00\xA4\x04\x00" and b"2PAY" in apdu:
                return ppse, 0x90, 0x00
            if apdu[:4] == b"\x00\xA4\x04\x00" and visa_aid in apdu:
                return fci, 0x90, 0x00
            if apdu[:4] == b"\x80\xA8\x00\x00":
                return gpo, 0x90, 0x00
            if apdu[:4] == b"\x00\xB2\x01\x0C":  # SFI=1, rec=1
                return rec, 0x90, 0x00
            return b"", 0x6A, 0x82

        iso = FakeIsoDep(handler)
        card = EMVReader(iso).read_card()  # type: ignore[arg-type]
        self.assertEqual(card.selected_aid, "A0000000031010")
        self.assertEqual(card.app_label, "VISA CREDIT")
        self.assertEqual(card.masked_pan, "4111 11** **** 1234")
        self.assertEqual(card.expiry_formatted, "12/29")
        self.assertEqual(card.cardholder_name, "DOE/JOHN")
        self.assertEqual(card.issuer_country_code, "0356")
        self.assertEqual(card.pan_sequence, "01")
        self.assertEqual(card.aip, b"\x20\x00")
        self.assertEqual(len(card.afl or []), 1)

    def test_gpo_format1_response(self) -> None:
        visa_aid = bytes.fromhex("A0000000031010")
        gpo_fmt1 = _tlv(b"\x80", bytes.fromhex("1980 08010200"))

        iso = FakeIsoDep(lambda apdu: (gpo_fmt1, 0x90, 0x00))
        aip, afl, _ = EMVReader(iso).get_processing_options()  # type: ignore[arg-type]
        self.assertEqual(aip, b"\x19\x80")
        self.assertEqual(len(afl), 1)
        self.assertEqual((afl[0].sfi, afl[0].first_record, afl[0].last_record), (1, 1, 2))
        self.assertTrue(iso.apdus[0].startswith(b"\x80\xA8\x00\x00\x02\x83\x00\x00"))
        _ = visa_aid


if __name__ == "__main__":
    unittest.main()
