"""Hardware-free unit tests for the si512 package."""

from __future__ import annotations

import unittest

from si512.cards import CardInfo, identify_card, is_mifare_classic_trailer
from si512.driver import Si512
from si512.registers import (
    CMD_CALC_CRC,
    CMD_SOFT_RESET,
    CMD_TRANSCEIVE,
    CTRL_INITIATOR,
    DIV_IRQ_CRC,
    IRQ_RX,
    PICC_ANTICOLL_1,
    PICC_ANTICOLL_2,
    PICC_CT,
    PICC_HLTA,
    PICC_REQA,
    REG_COMMAND,
    REG_COM_IRQ,
    REG_CONTROL,
    REG_CRC_RESULT_H,
    REG_CRC_RESULT_L,
    REG_DIV_IRQ,
    REG_ERROR,
    REG_FIFO_DATA,
    REG_FIFO_LEVEL,
    REG_MODE,
    REG_RF_CFG,
    REG_TX_ASK,
    REG_TX_CONTROL,
    REG_VERSION,
    RX_GAIN_43DB,
    RX_GAIN_48DB,
)
from si512.transport import SPITransport, Transport


def _crc_a(data: list[int]) -> list[int]:
    """Software ISO 14443A CRC-A (matches Si512 CalcCRC coprocessor)."""
    crc = 0x6363
    for byte in data:
        b = byte ^ (crc & 0xFF)
        b ^= (b << 4) & 0xFF
        crc = ((crc >> 8) ^ (b << 8) ^ (b << 3) ^ (b >> 4)) & 0xFFFF
    return [crc & 0xFF, (crc >> 8) & 0xFF]


class FakeSi512Transport(Transport):
    """In-memory mock mimicking Si512 register behavior for unit tests."""

    def __init__(self, card_uid: list[int] | None = None, sak: int = 0x08):
        self.regs: dict[int, int] = {
            REG_COMMAND: 0x20,
            REG_MODE: 0x3B,
            REG_TX_CONTROL: 0x80,
            REG_RF_CFG: 0x44,
            REG_VERSION: 0x82,
        }
        self.fifo: list[int] = []
        self.card_uid = card_uid
        self.sak = sak
        self.closed = False

    def read_reg(self, reg: int) -> int:
        if reg == REG_FIFO_LEVEL:
            return len(self.fifo)
        if reg == REG_FIFO_DATA:
            return self.fifo.pop(0) if self.fifo else 0
        return self.regs.get(reg, 0)

    def write_reg(self, reg: int, val: int) -> None:
        val &= 0xFF
        if reg == REG_FIFO_LEVEL and (val & 0x80):
            self.fifo.clear()
            return
        if reg == REG_FIFO_DATA:
            self.fifo.append(val)
            return
        if reg == REG_COMMAND:
            if val == CMD_SOFT_RESET:
                self.regs[REG_COMMAND] = 0x00  # PowerDown cleared
                self.regs[REG_CONTROL] = 0x00
                self.regs[REG_TX_CONTROL] = 0x80
                self.regs[REG_RF_CFG] = 0x44
                return
            if val == CMD_CALC_CRC:
                crc = _crc_a(self.fifo)
                self.fifo.clear()
                self.regs[REG_CRC_RESULT_L] = crc[0]
                self.regs[REG_CRC_RESULT_H] = crc[1]
                self.regs[REG_DIV_IRQ] = DIV_IRQ_CRC
                return
            if val == CMD_TRANSCEIVE:
                self._handle_transceive()
                return
        self.regs[reg] = val

    def _handle_transceive(self) -> None:
        tx = list(self.fifo)
        self.fifo.clear()
        self.regs[REG_ERROR] = 0x00
        self.regs[REG_CONTROL] = self.regs.get(REG_CONTROL, 0) & ~0x07

        # Must be in Initiator mode to transmit!
        if (self.regs.get(REG_CONTROL, 0) & CTRL_INITIATOR) == 0:
            self.regs[REG_COM_IRQ] = 0x04
            return

        if not self.card_uid:
            self.regs[REG_COM_IRQ] = 0x45  # TxIRq + TimerIRq
            return

        cmd = tx[0]
        if cmd == PICC_REQA:
            self.fifo = [0x04, 0x00]
            self.regs[REG_COM_IRQ] = IRQ_RX
        elif cmd == PICC_ANTICOLL_1 and tx[1] == 0x20:
            if len(self.card_uid) == 4:
                b4 = self.card_uid[:4]
            else:
                b4 = [PICC_CT, *self.card_uid[:3]]
            bcc = b4[0] ^ b4[1] ^ b4[2] ^ b4[3]
            self.fifo = [*b4, bcc]
            self.regs[REG_COM_IRQ] = IRQ_RX
        elif cmd == PICC_ANTICOLL_1 and tx[1] == 0x70:
            sak_byte = 0x04 if len(self.card_uid) > 4 else self.sak
            self.fifo = [sak_byte, *_crc_a([sak_byte])]
            self.regs[REG_COM_IRQ] = IRQ_RX
        elif cmd == PICC_ANTICOLL_2 and tx[1] == 0x20:
            b4 = self.card_uid[3:7]
            bcc = b4[0] ^ b4[1] ^ b4[2] ^ b4[3]
            self.fifo = [*b4, bcc]
            self.regs[REG_COM_IRQ] = IRQ_RX
        elif cmd == PICC_ANTICOLL_2 and tx[1] == 0x70:
            self.fifo = [self.sak, *_crc_a([self.sak])]
            self.regs[REG_COM_IRQ] = IRQ_RX
        elif cmd == PICC_HLTA:
            self.regs[REG_COM_IRQ] = 0x45
        else:
            self.regs[REG_COM_IRQ] = 0x45

    def close(self) -> None:
        self.closed = True


class TestSi512(unittest.TestCase):
    def test_identify_card(self) -> None:
        self.assertIn("MIFARE Classic 1K", identify_card(0x08, 4))
        self.assertIn("NTAG21x", identify_card(0x00, 7))
        self.assertIn("DESFire", identify_card(0x20, 4))
        self.assertIn("0x7F", identify_card(0x7F, 4))

    def test_spi_address_framing(self) -> None:
        self.assertEqual(SPITransport.encode_write_addr(REG_COMMAND), 0x02)
        self.assertEqual(SPITransport.encode_read_addr(REG_VERSION), 0xEE)
        self.assertEqual(SPITransport.encode_read_addr(REG_CONTROL), 0x98)

    def test_init_sets_initiator_and_preserves_rf_nibble(self) -> None:
        fake = FakeSi512Transport()
        with Si512(transport=fake, rx_gain=RX_GAIN_48DB) as reader:
            self.assertEqual(reader.read_reg(REG_CONTROL), CTRL_INITIATOR)
            self.assertEqual(reader.read_reg(REG_TX_ASK), 0x40)
            self.assertEqual(reader.read_reg(REG_MODE), 0x3D)
            self.assertEqual(reader.read_reg(REG_TX_CONTROL), 0x83)
            self.assertEqual(reader.read_reg(REG_RF_CFG), 0x74)
            test = reader.self_test()
            self.assertTrue(test["initiator_mode"])
            self.assertTrue(test["antenna_on"])
            self.assertTrue(test["crc_ok"])
            self.assertEqual(test["version"], "0x82")
        self.assertTrue(fake.closed)
        self.assertEqual(fake.regs[REG_TX_CONTROL] & 0x03, 0x00)

    def test_read_card_4byte_uid(self) -> None:
        uid = [0xAB, 0x36, 0x2D, 0x63]
        with Si512(transport=FakeSi512Transport(card_uid=uid, sak=0x08)) as reader:
            card = reader.read_card()
            self.assertIsInstance(card, CardInfo)
            assert card is not None
            self.assertEqual(card.uid, "AB:36:2D:63")
            self.assertEqual(card.uid_int, 2872454499)
            self.assertEqual(card.atqa, "04 00")
            self.assertEqual(card.sak, "0x08")
            self.assertEqual(card.card_type, "MIFARE Classic 1K, 4-byte UID")

    def test_read_card_7byte_cascade_uid(self) -> None:
        uid = [0x04, 0xA1, 0xB2, 0xC3, 0xD4, 0xE5, 0xF6]
        with Si512(transport=FakeSi512Transport(card_uid=uid, sak=0x00)) as reader:
            card = reader.read_card()
            assert card is not None
            self.assertEqual(card.uid, "04:A1:B2:C3:D4:E5:F6")
            self.assertEqual(len(card.uid_bytes), 7)
            self.assertIn("NTAG21x", card.card_type)

    def test_write_block_safety_guards(self) -> None:
        self.assertTrue(is_mifare_classic_trailer(3))
        self.assertTrue(is_mifare_classic_trailer(7))
        self.assertFalse(is_mifare_classic_trailer(4))
        with Si512(transport=FakeSi512Transport(), rx_gain=RX_GAIN_43DB) as reader:
            with self.assertRaises(ValueError):
                reader.write_block(0, b"\x00" * 16)
            with self.assertRaises(ValueError):
                reader.write_block(3, b"\x00" * 16)
            with self.assertRaises(ValueError):
                reader.write_block(4, b"\x00" * 8)

    def test_calc_crc_hlta(self) -> None:
        with Si512(transport=FakeSi512Transport()) as reader:
            self.assertEqual(reader.calc_crc([PICC_HLTA, 0x00]), [0x57, 0xCD])


if __name__ == "__main__":
    unittest.main()
