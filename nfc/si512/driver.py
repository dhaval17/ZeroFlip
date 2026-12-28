"""High-level driver for the HW-147C (Si512 / PN512-compatible) 13.56 MHz NFC/RFID reader."""

from __future__ import annotations

import time
from typing import Iterable

from .cards import CardInfo, is_mifare_classic_trailer
from .registers import (
    CMD_CALC_CRC,
    CMD_IDLE,
    CMD_MF_AUTHENT,
    CMD_SOFT_RESET,
    CMD_TRANSCEIVE,
    CTRL_INITIATOR,
    CTRL_RX_LAST_BITS,
    DEFAULT_I2C_ADDRESS,
    DIV_IRQ_CRC,
    ERR_FATAL_MASK,
    IRQ_IDLE,
    IRQ_RX,
    IRQ_TIMER,
    PICC_ANTICOLL_1,
    PICC_ANTICOLL_2,
    PICC_ANTICOLL_3,
    PICC_AUTH_KEY_A,
    PICC_AUTH_KEY_B,
    PICC_CT,
    PICC_HLTA,
    PICC_READ,
    PICC_REQA,
    PICC_WRITE,
    PICC_WUPA,
    REG_BIT_FRAMING,
    REG_COM_IEN,
    REG_COM_IRQ,
    REG_COMMAND,
    REG_CONTROL,
    REG_CRC_RESULT_H,
    REG_CRC_RESULT_L,
    REG_DIV_IRQ,
    REG_ERROR,
    REG_FIFO_DATA,
    REG_FIFO_LEVEL,
    REG_MOD_WIDTH,
    REG_MODE,
    REG_RF_CFG,
    REG_RX_MODE,
    REG_STATUS2,
    REG_T_MODE,
    REG_T_PRESCALER,
    REG_T_RELOAD_H,
    REG_T_RELOAD_L,
    REG_TX_ASK,
    REG_TX_CONTROL,
    REG_TX_MODE,
    REG_VERSION,
    RX_GAIN_43DB,
    STATUS2_MFC_CRYPTO1_ON,
    STATUS_ERROR,
    STATUS_NO_TAG,
    STATUS_OK,
)
from .transport import I2CTransport, SPITransport, Transport


class Si512:
    """Driver for the Si512 (HW-147C) NFC/RFID reader IC over I2C or SPI.

    Key hardware quirk handled automatically by :meth:`init`:
        Unlike a standard MFRC522, the Si512 / PN512 powers up with
        ``ControlReg`` (``0x0C``) bit 4 (``Initiator``) cleared (passive target
        mode). Without setting ``ControlReg = 0x10``, ``TRANSCEIVE`` stalls with
        ``FIFO=1`` and never transmits RF frames.
    """

    def __init__(
        self,
        transport: Transport | None = None,
        *,
        bus: int = 1,
        address: int = DEFAULT_I2C_ADDRESS,
        rx_gain: int = RX_GAIN_43DB,
        auto_init: bool = True,
    ):
        self.transport: Transport = (
            transport if transport is not None else I2CTransport(bus=bus, address=address)
        )
        self.rx_gain = rx_gain & 0x70
        if auto_init:
            self.init()

    @classmethod
    def from_i2c(
        cls,
        bus: int = 1,
        address: int = DEFAULT_I2C_ADDRESS,
        rx_gain: int = RX_GAIN_43DB,
    ) -> Si512:
        """Create a reader connected over I2C (HW-147C DIP switch: ``1=ON, 2=OFF``)."""
        return cls(transport=I2CTransport(bus=bus, address=address), rx_gain=rx_gain)

    @classmethod
    def from_spi(
        cls,
        bus: int = 0,
        device: int = 0,
        max_speed_hz: int = 1_000_000,
        rx_gain: int = RX_GAIN_43DB,
    ) -> Si512:
        """Create a reader connected over SPI (HW-147C DIP switch: ``1=OFF, 2=ON``)."""
        return cls(
            transport=SPITransport(bus=bus, device=device, max_speed_hz=max_speed_hz),
            rx_gain=rx_gain,
        )

    def close(self) -> None:
        """Turn off the 13.56 MHz RF field and close the underlying transport."""
        try:
            self.antenna_off()
        finally:
            self.transport.close()

    def __enter__(self) -> Si512:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    # ------------------------------------------------------------------
    # Low-level register helpers
    # ------------------------------------------------------------------
    def read_reg(self, reg: int) -> int:
        return self.transport.read_reg(reg)

    def write_reg(self, reg: int, val: int) -> None:
        self.transport.write_reg(reg, val & 0xFF)

    def set_bits(self, reg: int, mask: int) -> None:
        self.write_reg(reg, self.read_reg(reg) | mask)

    def clear_bits(self, reg: int, mask: int) -> None:
        self.write_reg(reg, self.read_reg(reg) & (~mask & 0xFF))

    def get_version(self) -> int:
        """Read ``VersionReg`` (``0x37``). Returns ``0x82`` on Si512 / PN512 v2."""
        return self.read_reg(REG_VERSION)

    # ------------------------------------------------------------------
    # Lifecycle & RF control
    # ------------------------------------------------------------------
    def reset(self, timeout_s: float = 0.05) -> None:
        """Issue a soft reset and wait for the ``PowerDown`` bit to clear."""
        self.write_reg(REG_COMMAND, CMD_SOFT_RESET)
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            time.sleep(0.005)
            if (self.read_reg(REG_COMMAND) & 0x10) == 0:
                break

    def init(self) -> None:
        """Reset and configure the Si512 for 106 kbps ISO 14443A reader mode."""
        self.reset()
        self.write_reg(REG_COMMAND, CMD_IDLE)
        # CRITICAL on Si512/PN512: enable Initiator (reader) mode!
        self.write_reg(REG_CONTROL, CTRL_INITIATOR)
        # 100% ASK modulation for ISO 14443A
        self.write_reg(REG_TX_ASK, 0x40)
        # Timer: auto-start at end of TX, default ~24 ms timeout
        self.write_reg(REG_T_MODE, 0x8D)
        self.write_reg(REG_T_PRESCALER, 0x3E)
        self.set_timer_ms(24.0)
        # CRC preset 0x6363 (ISO 14443A), TxWaitRF=1, PolMFin=1
        self.write_reg(REG_MODE, 0x3D)
        self.write_reg(REG_TX_MODE, 0x00)
        self.write_reg(REG_RX_MODE, 0x00)
        self.write_reg(REG_MOD_WIDTH, 0x26)
        # Set receiver gain while preserving lower reserved nibble
        rf_cfg = self.read_reg(REG_RF_CFG)
        self.write_reg(REG_RF_CFG, (rf_cfg & 0x8F) | self.rx_gain)
        self.antenna_on()

    def antenna_on(self) -> None:
        """Enable both TX1 and TX2 RF antenna drivers."""
        val = self.read_reg(REG_TX_CONTROL)
        if (val & 0x03) != 0x03:
            self.write_reg(REG_TX_CONTROL, val | 0x03)

    def antenna_off(self) -> None:
        """Disable the RF antenna drivers."""
        self.clear_bits(REG_TX_CONTROL, 0x03)

    # ------------------------------------------------------------------
    # CRC & RF frame transceive
    # ------------------------------------------------------------------
    def calc_crc(self, data: Iterable[int], timeout_s: float = 0.05) -> list[int]:
        """Compute ISO 14443A CRC-A using the chip's built-in ``CalcCRC`` engine."""
        self.write_reg(REG_COMMAND, CMD_IDLE)
        self.write_reg(REG_DIV_IRQ, DIV_IRQ_CRC)
        self.set_bits(REG_FIFO_LEVEL, 0x80)  # Flush FIFO
        for b in data:
            self.write_reg(REG_FIFO_DATA, b)
        self.write_reg(REG_COMMAND, CMD_CALC_CRC)
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self.read_reg(REG_DIV_IRQ) & DIV_IRQ_CRC:
                self.write_reg(REG_COMMAND, CMD_IDLE)
                return [
                    self.read_reg(REG_CRC_RESULT_L),
                    self.read_reg(REG_CRC_RESULT_H),
                ]
            time.sleep(0.001)
        self.write_reg(REG_COMMAND, CMD_IDLE)
        raise TimeoutError("Si512 CalcCRC timed out")

    def set_timer_ms(self, timeout_ms: float) -> None:
        """Configure the internal auto-timer reload value (0.5 ms per tick at prescaler 0xD3E)."""
        ticks = int(round(max(0.5, timeout_ms) / 0.5))
        ticks = max(1, min(0xFFFF, ticks))
        self.write_reg(REG_T_RELOAD_H, (ticks >> 8) & 0xFF)
        self.write_reg(REG_T_RELOAD_L, ticks & 0xFF)

    def get_timer_ms(self) -> float:
        """Return the currently configured internal auto-timer timeout in milliseconds."""
        ticks = (self.read_reg(REG_T_RELOAD_H) << 8) | self.read_reg(REG_T_RELOAD_L)
        return ticks * 0.5

    def transceive_raw(
        self,
        send_data: list[int],
        *,
        tx_last_bits: int = 0,
        timeout_s: float = 0.05,
    ) -> tuple[int, list[int], int]:
        """Public wrapper around low-level RF frame transceive (used by ISO-DEP / Type B layers)."""
        return self._transceive(send_data, tx_last_bits=tx_last_bits, timeout_s=timeout_s)

    def _transceive(
        self,
        send_data: list[int],
        tx_last_bits: int = 0,
        timeout_s: float = 0.05,
    ) -> tuple[int, list[int], int]:
        self.write_reg(REG_COMMAND, CMD_IDLE)
        self.write_reg(REG_COM_IEN, 0xF7)
        self.write_reg(REG_COM_IRQ, 0x7F)
        self.set_bits(REG_FIFO_LEVEL, 0x80)  # Flush FIFO

        for b in send_data:
            self.write_reg(REG_FIFO_DATA, b)

        self.write_reg(REG_BIT_FRAMING, tx_last_bits & 0x07)
        self.write_reg(REG_COMMAND, CMD_TRANSCEIVE)
        self.set_bits(REG_BIT_FRAMING, 0x80)  # StartSend = 1

        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            irq = self.read_reg(REG_COM_IRQ)
            if irq & (IRQ_RX | IRQ_IDLE):
                break
            if irq & IRQ_TIMER:
                self.clear_bits(REG_BIT_FRAMING, 0x80)
                return STATUS_NO_TAG, [], 0
            time.sleep(0.001)
        else:
            self.clear_bits(REG_BIT_FRAMING, 0x80)
            return STATUS_NO_TAG, [], 0

        self.clear_bits(REG_BIT_FRAMING, 0x80)

        err = self.read_reg(REG_ERROR)
        if err & ERR_FATAL_MASK:
            return STATUS_ERROR, [], 0

        fifo_len = self.read_reg(REG_FIFO_LEVEL)
        if fifo_len == 0:
            return STATUS_NO_TAG, [], 0

        last_bits = self.read_reg(REG_CONTROL) & CTRL_RX_LAST_BITS
        data = [self.read_reg(REG_FIFO_DATA) for _ in range(min(fifo_len, 64))]
        total_bits = (fifo_len - 1) * 8 + last_bits if last_bits else fifo_len * 8
        return STATUS_OK, data, total_bits

    # ------------------------------------------------------------------
    # ISO 14443A card discovery
    # ------------------------------------------------------------------
    def request(self, req_mode: int = PICC_REQA) -> tuple[int, int] | None:
        """Send REQA (``0x26``) or WUPA (``0x52``) and return ATQA ``(b0, b1)`` or None."""
        status, back, bits = self._transceive([req_mode], tx_last_bits=7)
        if status == STATUS_OK and bits == 16 and len(back) == 2:
            return (back[0], back[1])
        return None

    def _anticoll(self, cascade_cmd: int) -> list[int] | None:
        status, back, _ = self._transceive([cascade_cmd, 0x20], tx_last_bits=0)
        if status == STATUS_OK and len(back) == 5:
            bcc = 0
            for b in back[:4]:
                bcc ^= b
            if bcc == back[4]:
                return back
        return None

    def _select(self, cascade_cmd: int, raw5: list[int]) -> int | None:
        frame = [cascade_cmd, 0x70, *raw5]
        frame.extend(self.calc_crc(frame))
        status, back, bits = self._transceive(frame, tx_last_bits=0)
        if status == STATUS_OK and bits == 24 and len(back) == 3:
            if back[1:3] == self.calc_crc(back[:1]):
                return back[0]
        return None

    def read_card(self, wake_all: bool = False) -> CardInfo | None:
        """Poll once for an ISO 14443A card/tag/phone (4-, 7-, or 10-byte UID).

        Set ``wake_all=True`` to send WUPA (also wakes cards currently in HALT state).
        """
        self.stop_crypto()
        atqa = self.request(PICC_WUPA if wake_all else PICC_REQA)
        if atqa is None:
            return None

        uid_bytes: list[int] = []
        sak: int | None = None
        for cmd in (PICC_ANTICOLL_1, PICC_ANTICOLL_2, PICC_ANTICOLL_3):
            raw = self._anticoll(cmd)
            if raw is None:
                return None
            sak = self._select(cmd, raw)
            if sak is None:
                return None
            if raw[0] == PICC_CT:
                uid_bytes.extend(raw[1:4])
            else:
                uid_bytes.extend(raw[0:4])
                break

        if sak is None or not uid_bytes:
            return None

        return CardInfo(
            uid_bytes=tuple(uid_bytes),
            atqa_bytes=atqa,
            sak_byte=sak,
        )

    def halt(self) -> None:
        """Send ISO 14443A ``HLTA`` to put the currently selected card to sleep."""
        frame = [PICC_HLTA, 0x00]
        frame.extend(self.calc_crc(frame))
        self._transceive(frame, timeout_s=0.02)

    def stop_crypto(self) -> None:
        """Clear active MIFARE Crypto1 authentication state."""
        self.clear_bits(REG_STATUS2, STATUS2_MFC_CRYPTO1_ON)

    # ------------------------------------------------------------------
    # MIFARE Classic & NTAG / Ultralight memory helpers
    # ------------------------------------------------------------------
    def auth_key(
        self,
        block: int,
        key: bytes | Iterable[int],
        uid_bytes: Iterable[int],
        *,
        use_key_b: bool = False,
    ) -> bool:
        """Authenticate a MIFARE Classic block using a 6-byte Key A or Key B."""
        key_bytes = bytes(key)
        if len(key_bytes) != 6:
            raise ValueError(f"MIFARE key must be 6 bytes, got {len(key_bytes)}")
        uid4 = list(uid_bytes)[-4:]
        mode = PICC_AUTH_KEY_B if use_key_b else PICC_AUTH_KEY_A

        self.write_reg(REG_COMMAND, CMD_IDLE)
        self.write_reg(REG_COM_IRQ, 0x7F)
        self.set_bits(REG_FIFO_LEVEL, 0x80)
        for b in (mode, block & 0xFF, *key_bytes, *uid4):
            self.write_reg(REG_FIFO_DATA, b)
        self.write_reg(REG_COMMAND, CMD_MF_AUTHENT)

        deadline = time.monotonic() + 0.05
        while time.monotonic() < deadline:
            irq = self.read_reg(REG_COM_IRQ)
            if irq & IRQ_IDLE:
                break
            if irq & IRQ_TIMER:
                return False
            time.sleep(0.001)

        err = self.read_reg(REG_ERROR)
        status2 = self.read_reg(REG_STATUS2)
        return (err & ERR_FATAL_MASK) == 0 and (status2 & STATUS2_MFC_CRYPTO1_ON) != 0

    def read_page(self, page_or_block: int) -> bytes | None:
        """Read 16 bytes (4 consecutive 4-byte pages on NTAG/Ultralight, or 1 block on MIFARE Classic)."""
        frame = [PICC_READ, page_or_block & 0xFF]
        frame.extend(self.calc_crc(frame))
        status, back, _ = self._transceive(frame, timeout_s=0.05)
        if status == STATUS_OK and len(back) == 18:
            if back[16:18] == self.calc_crc(back[:16]):
                return bytes(back[:16])
        return None

    def read_block(self, block: int) -> bytes | None:
        """Alias for :meth:`read_page` for MIFARE Classic block reads (requires :meth:`auth_key`)."""
        return self.read_page(block)

    def write_block(
        self,
        block: int,
        data: bytes,
        *,
        allow_trailer: bool = False,
    ) -> bool:
        """Write 16 bytes to an authenticated MIFARE Classic block.

        Refuses to overwrite sector trailer blocks (3, 7, 11, ...) unless
        ``allow_trailer=True`` to help prevent accidentally locking sectors.
        """
        if len(data) != 16:
            raise ValueError(f"MIFARE Classic block data must be 16 bytes, got {len(data)}")
        if block == 0:
            raise ValueError("Refusing to write manufacturer block 0")
        if is_mifare_classic_trailer(block) and not allow_trailer:
            raise ValueError(
                f"Block {block} is a sector trailer; pass allow_trailer=True to overwrite keys/access bits"
            )

        # Phase 1: send WRITE command + block number + CRC; expect 4-bit ACK (0x0A)
        cmd_frame = [PICC_WRITE, block & 0xFF]
        cmd_frame.extend(self.calc_crc(cmd_frame))
        status, back, bits = self._transceive(cmd_frame, timeout_s=0.05)
        if not (status == STATUS_OK and bits == 4 and len(back) == 1 and (back[0] & 0x0F) == 0x0A):
            return False

        # Phase 2: send 16-byte payload + CRC; expect 4-bit ACK (0x0A)
        payload = list(data)
        payload.extend(self.calc_crc(payload))
        status, back, bits = self._transceive(payload, timeout_s=0.05)
        return status == STATUS_OK and bits == 4 and len(back) == 1 and (back[0] & 0x0F) == 0x0A

    # ------------------------------------------------------------------
    # Diagnostics
    # ------------------------------------------------------------------
    def self_test(self) -> dict[str, object]:
        """Run a quick non-destructive hardware self-test against the Si512."""
        ver = self.get_version()
        ctrl = self.read_reg(REG_CONTROL)
        tx = self.read_reg(REG_TX_CONTROL)
        rf = self.read_reg(REG_RF_CFG)
        crc = self.calc_crc([PICC_HLTA, 0x00])  # Standard ISO 14443A HLTA CRC is [0x57, 0xCD]
        return {
            "transport": self.transport.description,
            "version": f"0x{ver:02X}",
            "control_reg": f"0x{ctrl:02X}",
            "initiator_mode": (ctrl & CTRL_INITIATOR) != 0,
            "tx_control": f"0x{tx:02X}",
            "antenna_on": (tx & 0x03) == 0x03,
            "rf_cfg": f"0x{rf:02X}",
            "hlta_crc": [f"0x{b:02X}" for b in crc],
            "crc_ok": crc == [0x57, 0xCD],
        }
