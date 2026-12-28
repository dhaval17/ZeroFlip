"""Hardware-free unit tests for ISO 14443-4 (ISO-DEP) framing."""

from __future__ import annotations

import unittest

from si512.isodep import IsoDep, IsoDepError, parse_ats
from si512.registers import STATUS_OK


def _crc_a(data: list[int]) -> list[int]:
    crc = 0x6363
    for byte in data:
        b = byte ^ (crc & 0xFF)
        b ^= (b << 4) & 0xFF
        crc = ((crc >> 8) ^ (b << 8) ^ (b << 3) ^ (b >> 4)) & 0xFFFF
    return [crc & 0xFF, (crc >> 8) & 0xFF]


class FakeIsoDepReader:
    """Minimal Si512 stand-in with scripted ISO-DEP frame responses."""

    def __init__(self, responses: list[list[int]]):
        self._responses = list(responses)
        self.sent: list[list[int]] = []
        self.timer_ms = 24.0

    def calc_crc(self, data: list[int]) -> list[int]:
        return _crc_a(data)

    def get_timer_ms(self) -> float:
        return self.timer_ms

    def set_timer_ms(self, timeout_ms: float) -> None:
        self.timer_ms = timeout_ms

    def transceive_raw(
        self,
        send_data: list[int],
        *,
        tx_last_bits: int = 0,
        timeout_s: float = 0.05,
    ) -> tuple[int, list[int], int]:
        # Strip CRC before recording sent frame body
        self.sent.append(send_data[:-2])
        if not self._responses:
            return 1, [], 0
        resp = self._responses.pop(0)
        full = [*resp, *_crc_a(resp)]
        return STATUS_OK, full, len(full) * 8


class TestIsoDep(unittest.TestCase):
    def test_parse_ats_full(self) -> None:
        # TL=6, T0=0x75 (TA, TB, TC present, FSCI=5 -> 64B), TA=0x81, TB=0x71 (FWI=7, SFGI=1), TC=0x02, hist=0xAA
        ats = parse_ats(bytes([0x06, 0x75, 0x81, 0x71, 0x02, 0xAA]))
        self.assertEqual(ats.fsci, 5)
        self.assertEqual(ats.fsc, 64)
        self.assertEqual(ats.ta, 0x81)
        self.assertEqual(ats.fwi, 7)
        self.assertEqual(ats.sfgi, 1)
        self.assertTrue(ats.supports_cid)
        self.assertFalse(ats.supports_nad)
        self.assertEqual(ats.historical_bytes, b"\xAA")

    def test_activate_and_simple_apdu(self) -> None:
        # ATS: TL=5, T0=0x75, TA=0x00, TB=0x40 (FWI=4), TC=0x02
        reader = FakeIsoDepReader(
            [
                [0x05, 0x75, 0x00, 0x40, 0x02],       # ATS
                [0x02, 0x6F, 0x10, 0x90, 0x00],       # I(0) response + SW=9000
                [0xC2],                               # S(DESELECT) ack
            ]
        )
        isodep = IsoDep(reader)  # type: ignore[arg-type]
        ats = isodep.activate()
        self.assertEqual(ats.fsc, 64)
        data, sw1, sw2 = isodep.transceive_apdu(bytes.fromhex("00A4040000"))
        self.assertEqual(data, b"\x6F\x10")
        self.assertEqual((sw1, sw2), (0x90, 0x00))
        self.assertEqual(reader.sent[0], [0xE0, 0x50])  # RATS FSDI=5, CID=0
        self.assertEqual(reader.sent[1], [0x02, 0x00, 0xA4, 0x04, 0x00, 0x00])
        self.assertEqual(isodep.block_num, 1)
        self.assertTrue(isodep.deselect())
        self.assertEqual(reader.timer_ms, 24.0)

    def test_rx_wtx_and_chaining(self) -> None:
        reader = FakeIsoDepReader(
            [
                [0x04, 0x65, 0x40, 0x02],             # ATS (TB=0x40, TC=0x02, FSC=64)
                [0xF2, 0x02],                         # S(WTX) WTXM=2
                [0x12, 0x6F, 0x01],                   # I(0) chained chunk 1
                [0x03, 0x02, 0x90, 0x00],             # I(1) final chunk 2 + SW=9000
            ]
        )
        isodep = IsoDep(reader)  # type: ignore[arg-type]
        isodep.activate()
        data, sw1, sw2 = isodep.transceive_apdu(b"\x00\xA4\x04\x00\x00")
        self.assertEqual(data, b"\x6F\x01\x02")
        self.assertEqual((sw1, sw2), (0x90, 0x00))
        self.assertEqual(reader.sent[2], [0xF2, 0x02])  # echoed S(WTX)
        self.assertEqual(reader.sent[3], [0xA3])        # R(ACK) for block 1

    def test_tx_chaining(self) -> None:
        # Force tiny FSC=16 -> max_tx_inf = 13 bytes
        reader = FakeIsoDepReader(
            [
                [0x02, 0x00],                         # ATS: FSCI=0 (FSC=16B)
                [0xA2],                               # R(ACK) for chunk 0
                [0x03, 0xAA, 0x90, 0x00],             # Final I(1) reply
            ]
        )
        isodep = IsoDep(reader)  # type: ignore[arg-type]
        isodep.activate()
        self.assertEqual(isodep.max_tx_inf, 13)
        payload = bytes(range(20))
        data, sw1, sw2 = isodep.transceive_apdu(payload)
        self.assertEqual(data, b"\xAA")
        self.assertEqual((sw1, sw2), (0x90, 0x00))
        self.assertEqual(reader.sent[1][0], 0x12)  # I(0) with chaining bit
        self.assertEqual(reader.sent[2][0], 0x03)  # I(1) final chunk

    def test_block_number_mismatch_raises(self) -> None:
        reader = FakeIsoDepReader(
            [
                [0x02, 0x05],                         # ATS: FSCI=5
                [0x03, 0x90, 0x00],                   # Wrong block num (1 instead of 0)
            ]
        )
        isodep = IsoDep(reader)  # type: ignore[arg-type]
        isodep.activate()
        with self.assertRaises(IsoDepError):
            isodep.transceive_apdu(b"\x00\xA4\x04\x00\x00")


if __name__ == "__main__":
    unittest.main()
