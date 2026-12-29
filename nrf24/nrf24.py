"""Pure-Python nRF24L01+ driver for ZeroFlip (passive scan & ESB listen).

Designed to run on a Raspberry Pi 3 B+ or Zero 2 W using `spidev` (/dev/spidev0.0)
and `libgpiod` v2 (GPIO25 for CE), with an injectable transport layer so unit
tests run without hardware.

This driver is intentionally **receive-only / diagnostic**: it exposes register
inspection, passive 2.4 GHz carrier-detect (RPD) spectrum scanning, and passive
Enhanced ShockBurst (ESB) listening (with auto-ACK disabled so it never
transmits). It does not implement jamming or continuous-carrier TX modes.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Iterable, Protocol

# SPI instruction words (nRF24L01+ datasheet §8.3.1).
CMD_R_REGISTER = 0x00
CMD_W_REGISTER = 0x20
CMD_R_RX_PAYLOAD = 0x61
CMD_W_TX_PAYLOAD = 0xA0
CMD_FLUSH_TX = 0xE1
CMD_FLUSH_RX = 0xE2
CMD_R_RX_PL_WID = 0x60
CMD_ACTIVATE = 0x50
CMD_NOP = 0xFF

# Register map (datasheet §9.1).
REG_CONFIG = 0x00
REG_EN_AA = 0x01
REG_EN_RXADDR = 0x02
REG_SETUP_AW = 0x03
REG_SETUP_RETR = 0x04
REG_RF_CH = 0x05
REG_RF_SETUP = 0x06
REG_STATUS = 0x07
REG_OBSERVE_TX = 0x08
REG_RPD = 0x09  # Received Power Detector (CD on non-plus).
REG_RX_ADDR_P0 = 0x0A
REG_RX_ADDR_P1 = 0x0B
REG_TX_ADDR = 0x10
REG_RX_PW_P0 = 0x11
REG_FIFO_STATUS = 0x17
REG_DYNPD = 0x1C
REG_FEATURE = 0x1D

# CONFIG bits.
CFG_EN_CRC = 1 << 3
CFG_CRCO = 1 << 2
CFG_PWR_UP = 1 << 1
CFG_PRIM_RX = 1 << 0

# STATUS bits.
ST_RX_DR = 1 << 6
ST_TX_DS = 1 << 5
ST_MAX_RT = 1 << 4
ST_RX_P_NO_MASK = 0x0E

# RF_SETUP bits.
RF_CONT_WAVE = 1 << 7
RF_DR_LOW = 1 << 5
RF_DR_HIGH = 1 << 3

# FEATURE bits.
FEAT_EN_DPL = 1 << 2

# Default hardware settings matching ZeroFlip's wiring diagram.
DEFAULT_SPI_BUS = 0
DEFAULT_SPI_DEV = 0
DEFAULT_SPI_HZ = 2_000_000
DEFAULT_CE_PIN = 25
DEFAULT_GPIO_CHIP = "/dev/gpiochip0"

NUM_CHANNELS = 126  # 2400 MHz .. 2525 MHz (1 MHz step).

# Notable 2.4 GHz channel overlays for spectrum charts.
WIFI_CHANNELS = {
    1: (1, 23),   # 2412 MHz center (2401..2423)
    6: (26, 48),  # 2437 MHz center (2426..2448)
    11: (51, 73), # 2462 MHz center (2451..2473)
}
BLE_ADV_CHANNELS = {
    37: 2,   # 2402 MHz
    38: 26,  # 2426 MHz
    39: 80,  # 2480 MHz
}

DATA_RATES = {
    "250k": RF_DR_LOW,
    "1m": 0,
    "2m": RF_DR_HIGH,
}

# RF_SETUP RF_PWR bits [2:1] (datasheet §9.1).
POWER_LEVELS = {
    "min": 0x00,   # -18 dBm (safe default for desk tests)
    "low": 0x02,   # -12 dBm
    "high": 0x04,  # -6 dBm
    "max": 0x06,   # 0 dBm (PA+LNA amplifies above this — attach antenna!)
}


class NRF24Error(RuntimeError):
    """Raised when SPI/GPIO communication fails or arguments are invalid."""


class Transport(Protocol):
    def xfer(self, data: list[int]) -> list[int]: ...
    def set_ce(self, high: bool) -> None: ...
    def close(self) -> None: ...


class SpiGpioTransport:
    """Real Raspberry Pi transport using `spidev` and `libgpiod` (v2 or v1)."""

    def __init__(
        self,
        bus: int = DEFAULT_SPI_BUS,
        dev: int = DEFAULT_SPI_DEV,
        max_speed_hz: int = DEFAULT_SPI_HZ,
        ce_pin: int = DEFAULT_CE_PIN,
        gpio_chip: str = DEFAULT_GPIO_CHIP,
    ):
        import spidev  # imported lazily so unit tests need no hardware libs

        self._spi = spidev.SpiDev()
        self._spi.open(bus, dev)
        self._spi.max_speed_hz = max_speed_hz
        self._spi.mode = 0
        self._ce_pin = ce_pin
        self._gpio_backend: str | None = None
        self._gpiod_req = None
        self._gpiod_line = None
        self._setup_ce(gpio_chip, ce_pin)

    def _setup_ce(self, gpio_chip: str, ce_pin: int) -> None:
        try:
            import gpiod
        except ImportError:
            self._setup_ce_rpigpio(ce_pin)
            return

        # libgpiod v2 (Debian Trixie / Pi OS 2025+, gpiod >= 2.0).
        if hasattr(gpiod, "request_lines") and hasattr(gpiod, "LineSettings"):
            from gpiod.line import Direction, Value

            self._gpiod_value = Value
            self._gpiod_req = gpiod.request_lines(
                gpio_chip,
                consumer="zeroflip-nrf24",
                config={ce_pin: gpiod.LineSettings(direction=Direction.OUTPUT, output_value=Value.INACTIVE)},
            )
            self._gpio_backend = "gpiod2"
            return

        # libgpiod v1 fallback (older Bookworm images).
        chip = gpiod.Chip(gpio_chip)
        line = chip.get_line(ce_pin)
        line.request(consumer="zeroflip-nrf24", type=gpiod.LINE_REQ_DIR_OUT, default_val=0)
        self._gpiod_chip = chip
        self._gpiod_line = line
        self._gpio_backend = "gpiod1"

    def _setup_ce_rpigpio(self, ce_pin: int) -> None:
        import RPi.GPIO as GPIO

        GPIO.setwarnings(False)
        GPIO.setmode(GPIO.BCM)
        GPIO.setup(ce_pin, GPIO.OUT, initial=GPIO.LOW)
        self._rpigpio = GPIO
        self._gpio_backend = "rpigpio"

    def xfer(self, data: list[int]) -> list[int]:
        return list(self._spi.xfer2(data))

    def set_ce(self, high: bool) -> None:
        if self._gpio_backend == "gpiod2":
            val = self._gpiod_value.ACTIVE if high else self._gpiod_value.INACTIVE
            self._gpiod_req.set_value(self._ce_pin, val)
        elif self._gpio_backend == "gpiod1":
            self._gpiod_line.set_value(1 if high else 0)
        elif self._gpio_backend == "rpigpio":
            self._rpigpio.output(self._ce_pin, self._rpigpio.HIGH if high else self._rpigpio.LOW)

    def close(self) -> None:
        try:
            self.set_ce(False)
        except Exception:
            pass
        if self._gpiod_req is not None:
            try:
                self._gpiod_req.release()
            except Exception:
                pass
            self._gpiod_req = None
        if self._gpiod_line is not None:
            try:
                self._gpiod_line.release()
            except Exception:
                pass
            self._gpiod_line = None
        if getattr(self, "_gpio_backend", None) == "gpiod1":
            try:
                self._gpiod_chip.close()
            except Exception:
                pass
        try:
            self._spi.close()
        except Exception:
            pass


@dataclass(frozen=True)
class ProbeResult:
    detected: bool
    is_plus: bool
    status: int
    registers: dict[str, bytes]
    rf_ch_test_ok: bool
    rf_ch_wrote: int
    rf_ch_read: int


@dataclass(frozen=True)
class TxResult:
    acked: bool
    max_rt: bool
    timed_out: bool
    retransmits: int
    lost_total: int
    status: int
    brownout: bool


def parse_address(addr_text: str) -> bytes:
    """Parse a hex ESB address like 'E7:E7:E7:E7:E7' or 'E7E7E7E7E7' (3-5 bytes)."""
    cleaned = addr_text.strip().replace(":", "").replace("-", "").replace(" ", "")
    if cleaned.lower().startswith("0x"):
        cleaned = cleaned[2:]
    try:
        raw = bytes.fromhex(cleaned)
    except ValueError as exc:
        raise NRF24Error(f"Invalid hex address {addr_text!r}: {exc}") from exc
    if len(raw) not in (3, 4, 5):
        raise NRF24Error(f"Address must be 3, 4, or 5 bytes (got {len(raw)}).")
    return raw


class NRF24:
    """High-level interface to an nRF24L01+ transceiver (passive/RX focus)."""

    def __init__(self, transport: Transport, *, sleep_fn=time.sleep):
        self.transport = transport
        self._sleep = sleep_fn

    def close(self) -> None:
        self.transport.close()

    def __enter__(self) -> NRF24:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def nop(self) -> int:
        return self.transport.xfer([CMD_NOP])[0]

    def read_reg(self, reg: int) -> int:
        return self.transport.xfer([CMD_R_REGISTER | (reg & 0x1F), CMD_NOP])[1]

    def read_reg_multi(self, reg: int, length: int) -> bytes:
        resp = self.transport.xfer([CMD_R_REGISTER | (reg & 0x1F)] + [CMD_NOP] * length)
        return bytes(resp[1:])

    def write_reg(self, reg: int, value: int) -> int:
        return self.transport.xfer([CMD_W_REGISTER | (reg & 0x1F), value & 0xFF])[0]

    def write_reg_multi(self, reg: int, data: bytes) -> int:
        return self.transport.xfer([CMD_W_REGISTER | (reg & 0x1F)] + list(data))[0]

    def flush_rx(self) -> None:
        self.transport.xfer([CMD_FLUSH_RX])

    def flush_tx(self) -> None:
        self.transport.xfer([CMD_FLUSH_TX])

    def clear_irq(self) -> None:
        self.write_reg(REG_STATUS, ST_RX_DR | ST_TX_DS | ST_MAX_RT)

    def set_channel(self, channel: int) -> None:
        if not 0 <= channel < NUM_CHANNELS:
            raise NRF24Error(f"Channel must be 0..125 (got {channel}).")
        self.write_reg(REG_RF_CH, channel)

    def power_down(self) -> None:
        self.transport.set_ce(False)
        cfg = self.read_reg(REG_CONFIG)
        self.write_reg(REG_CONFIG, cfg & ~CFG_PWR_UP)

    def is_plus_variant(self) -> bool:
        """Detect nRF24L01+ by verifying RF_DR_LOW (250 kbps) bit latches."""
        orig = self.read_reg(REG_RF_SETUP)
        # Never set CONT_WAVE during probe.
        test_val = (orig & ~RF_CONT_WAVE) | RF_DR_LOW
        self.write_reg(REG_RF_SETUP, test_val)
        readback = self.read_reg(REG_RF_SETUP)
        self.write_reg(REG_RF_SETUP, orig)
        return bool(readback & RF_DR_LOW)

    def probe(self) -> ProbeResult:
        """Non-destructive SPI check and register snapshot."""
        status = self.nop()
        reg_defs = [
            ("CONFIG", REG_CONFIG, 1),
            ("EN_AA", REG_EN_AA, 1),
            ("EN_RXADDR", REG_EN_RXADDR, 1),
            ("SETUP_AW", REG_SETUP_AW, 1),
            ("SETUP_RETR", REG_SETUP_RETR, 1),
            ("RF_CH", REG_RF_CH, 1),
            ("RF_SETUP", REG_RF_SETUP, 1),
            ("STATUS", REG_STATUS, 1),
            ("RPD", REG_RPD, 1),
            ("RX_ADDR_P0", REG_RX_ADDR_P0, 5),
            ("TX_ADDR", REG_TX_ADDR, 5),
            ("FIFO_STATUS", REG_FIFO_STATUS, 1),
            ("DYNPD", REG_DYNPD, 1),
            ("FEATURE", REG_FEATURE, 1),
        ]
        snapshot = {name: self.read_reg_multi(addr, n) for name, addr, n in reg_defs}

        orig_ch = snapshot["RF_CH"][0]
        test_ch = 0x4C if orig_ch != 0x4C else 0x2A
        self.write_reg(REG_RF_CH, test_ch)
        read_ch = self.read_reg(REG_RF_CH)
        self.write_reg(REG_RF_CH, orig_ch)
        rf_ch_ok = (read_ch == test_ch)

        detected = rf_ch_ok and status not in (0x00, 0xFF)
        is_plus = self.is_plus_variant() if detected else False
        return ProbeResult(
            detected=detected,
            is_plus=is_plus,
            status=status,
            registers=snapshot,
            rf_ch_test_ok=rf_ch_ok,
            rf_ch_wrote=test_ch,
            rf_ch_read=read_ch,
        )

    def scan_spectrum(
        self,
        sweeps: int = 25,
        dwell_us: int = 200,
        channels: Iterable[int] | None = None,
    ) -> list[int]:
        """Passive 2.4 GHz carrier-detect sweep using the RPD register (>= -64 dBm).

        Returns a 126-element list of hit counts indexed by channel (2400..2525 MHz).
        Restores original CONFIG, EN_AA, and RF_CH on exit.
        """
        ch_list = list(range(NUM_CHANNELS) if channels is None else channels)
        for ch in ch_list:
            if not 0 <= ch < NUM_CHANNELS:
                raise NRF24Error(f"Channel out of range: {ch}")
        if sweeps < 1:
            raise NRF24Error("sweeps must be >= 1")

        orig_cfg = self.read_reg(REG_CONFIG)
        orig_aa = self.read_reg(REG_EN_AA)
        orig_ch = self.read_reg(REG_RF_CH)
        hits = [0] * NUM_CHANNELS
        dwell_s = max(0.0, dwell_us / 1_000_000.0)

        try:
            self.transport.set_ce(False)
            self.write_reg(REG_EN_AA, 0x00)
            self.write_reg(REG_CONFIG, (orig_cfg | CFG_PWR_UP | CFG_PRIM_RX))
            self._sleep(0.002)  # Tpd2stby (1.5 ms max).
            for _ in range(sweeps):
                for ch in ch_list:
                    self.write_reg(REG_RF_CH, ch)
                    self.transport.set_ce(True)
                    if dwell_s:
                        self._sleep(dwell_s)
                    self.transport.set_ce(False)
                    if self.read_reg(REG_RPD) & 0x01:
                        hits[ch] += 1
        finally:
            self.transport.set_ce(False)
            self.write_reg(REG_RF_CH, orig_ch)
            self.write_reg(REG_EN_AA, orig_aa)
            self.write_reg(REG_CONFIG, orig_cfg)
        return hits

    def configure_rx(
        self,
        *,
        channel: int = 76,
        address: bytes = b"\xe7\xe7\xe7\xe7\xe7",
        data_rate: str = "2m",
        payload_size: int = 32,
        dynamic: bool = False,
        crc: int = 2,
    ) -> None:
        """Put the radio into passive RX mode (EN_AA=0 so it never transmits)."""
        if data_rate not in DATA_RATES:
            raise NRF24Error(f"Unsupported data rate {data_rate!r}; choose 250k, 1m, or 2m.")
        if len(address) not in (3, 4, 5):
            raise NRF24Error(f"Address must be 3, 4, or 5 bytes (got {len(address)}).")
        if not 1 <= payload_size <= 32:
            raise NRF24Error("payload_size must be 1..32.")
        if crc not in (0, 1, 2):
            raise NRF24Error("crc must be 0, 1, or 2 bytes.")

        self.transport.set_ce(False)
        self.write_reg(REG_EN_AA, 0x00)           # Passive: never auto-ACK/TX.
        self.write_reg(REG_EN_RXADDR, 0x01)       # Pipe 0 only.
        self.write_reg(REG_SETUP_AW, len(address) - 2)
        # Note: nRF24L01+ expects address LSB first on SPI.
        self.write_reg_multi(REG_RX_ADDR_P0, address[::-1])
        self.set_channel(channel)

        # Keep LNA gain / 0 dBm default; only set data rate bits.
        rf_setup = DATA_RATES[data_rate] | 0x06
        self.write_reg(REG_RF_SETUP, rf_setup)

        if dynamic:
            self.write_reg(REG_FEATURE, FEAT_EN_DPL)
            self.write_reg(REG_DYNPD, 0x01)
            self.write_reg(REG_RX_PW_P0, 0)
        else:
            self.write_reg(REG_DYNPD, 0x00)
            self.write_reg(REG_FEATURE, 0x00)
            self.write_reg(REG_RX_PW_P0, payload_size)

        cfg = CFG_PWR_UP | CFG_PRIM_RX
        if crc == 1:
            cfg |= CFG_EN_CRC
        elif crc == 2:
            cfg |= CFG_EN_CRC | CFG_CRCO
        self.write_reg(REG_CONFIG, cfg)
        self.flush_rx()
        self.clear_irq()
        self._sleep(0.002)
        self.transport.set_ce(True)

    def read_rx_packet(self, *, dynamic: bool = False, payload_size: int = 32) -> tuple[int, bytes] | None:
        """Read one queued packet from the RX FIFO, or None if empty."""
        status = self.nop()
        pipe = (status & ST_RX_P_NO_MASK) >> 1
        if pipe == 7:
            return None
        if dynamic:
            width = self.transport.xfer([CMD_R_RX_PL_WID, CMD_NOP])[1]
            if width > 32 or width == 0:
                self.flush_rx()
                self.clear_irq()
                return None
        else:
            width = payload_size
        raw = self.transport.xfer([CMD_R_RX_PAYLOAD] + [CMD_NOP] * width)
        self.write_reg(REG_STATUS, ST_RX_DR)
        return pipe, bytes(raw[1:])

    def transmit(
        self,
        payload: bytes,
        *,
        channel: int = 76,
        address: bytes = b"\xe7\xe7\xe7\xe7\xe7",
        data_rate: str = "2m",
        power: str = "min",
        retries: int = 3,
        retry_delay_us: int = 1000,
        crc: int = 2,
        auto_ack: bool = True,
        dynamic: bool = True,
        timeout_s: float = 0.1,
    ) -> TxResult:
        """Send one bounded Enhanced ShockBurst (ESB) test packet.

        Requires the SMA antenna attached and a 10-100 uF capacitor across
        VCC/GND on PA+LNA modules. Returns TX_DS/MAX_RT outcome, OBSERVE_TX
        counters, and a brownout flag (True if RF_CH or PWR_UP reset mid-TX).
        """
        if not 1 <= len(payload) <= 32:
            raise NRF24Error(f"Payload must be 1..32 bytes (got {len(payload)}).")
        if data_rate not in DATA_RATES:
            raise NRF24Error(f"Unsupported data rate {data_rate!r}; choose 250k, 1m, or 2m.")
        if power not in POWER_LEVELS:
            raise NRF24Error(f"Unsupported power level {power!r}; choose min, low, high, or max.")
        if len(address) not in (3, 4, 5):
            raise NRF24Error(f"Address must be 3, 4, or 5 bytes (got {len(address)}).")
        if not 0 <= retries <= 15:
            raise NRF24Error("retries must be 0..15.")
        if crc not in (0, 1, 2):
            raise NRF24Error("crc must be 0, 1, or 2 bytes.")

        ard = max(0, min(15, (retry_delay_us // 250) - 1))
        self.transport.set_ce(False)
        self.write_reg(REG_EN_AA, 0x01 if auto_ack else 0x00)
        self.write_reg(REG_EN_RXADDR, 0x01)
        self.write_reg(REG_SETUP_AW, len(address) - 2)
        self.write_reg(REG_SETUP_RETR, (ard << 4) | (retries & 0x0F))
        lsb_addr = address[::-1]
        self.write_reg_multi(REG_TX_ADDR, lsb_addr)
        self.write_reg_multi(REG_RX_ADDR_P0, lsb_addr)  # needed for auto-ACK
        self.set_channel(channel)
        self.write_reg(REG_RF_SETUP, DATA_RATES[data_rate] | POWER_LEVELS[power])
        if dynamic:
            self.write_reg(REG_FEATURE, FEAT_EN_DPL)
            self.write_reg(REG_DYNPD, 0x01)
        else:
            self.write_reg(REG_DYNPD, 0x00)
            self.write_reg(REG_FEATURE, 0x00)

        cfg = CFG_PWR_UP
        if crc == 1:
            cfg |= CFG_EN_CRC
        elif crc == 2:
            cfg |= CFG_EN_CRC | CFG_CRCO
        self.write_reg(REG_CONFIG, cfg)
        self.flush_tx()
        self.clear_irq()
        self._sleep(0.002)

        # Pad short payloads to 32B? No — send exact bytes if receiver matches,
        # or W_TX_PAYLOAD accepts 1..32 bytes directly.
        self.transport.xfer([CMD_W_TX_PAYLOAD] + list(payload))
        self.transport.set_ce(True)
        self._sleep(0.00002)  # >= 10 us pulse (Thce).
        self.transport.set_ce(False)

        deadline = time.monotonic() + timeout_s
        status = self.nop()
        timed_out = False
        while not (status & (ST_TX_DS | ST_MAX_RT)):
            if time.monotonic() >= deadline:
                timed_out = True
                break
            self._sleep(0.0005)
            status = self.nop()

        observe = self.read_reg(REG_OBSERVE_TX)
        post_cfg = self.read_reg(REG_CONFIG)
        post_ch = self.read_reg(REG_RF_CH)
        brownout = (not (post_cfg & CFG_PWR_UP)) or (post_ch != channel)

        self.clear_irq()
        if status & ST_MAX_RT:
            self.flush_tx()

        return TxResult(
            acked=bool(status & ST_TX_DS),
            max_rt=bool(status & ST_MAX_RT),
            timed_out=timed_out,
            retransmits=observe & 0x0F,
            lost_total=(observe >> 4) & 0x0F,
            status=status,
            brownout=brownout,
        )


def channel_annotations(ch: int) -> str:
    """Return short Wi-Fi / BLE labels for a 2.4 GHz channel index (0..125)."""
    tags: list[str] = []
    for ble_ch, idx in BLE_ADV_CHANNELS.items():
        if ch == idx:
            tags.append(f"BLE {ble_ch}")
    for wifi_ch, (lo, hi) in WIFI_CHANNELS.items():
        if ch == (lo + hi) // 2:
            tags.append(f"WiFi ch {wifi_ch}")
    return " · ".join(tags)


def format_spectrum_chart(
    hits: list[int],
    sweeps: int,
    width: int = 44,
    *,
    recent_hits: list[int] | None = None,
    bin_size: int = 2,
    round_num: int | None = None,
) -> str:
    """Render an ASCII bar chart covering channels 0..125 (2400..2525 MHz).

    When *recent_hits* is supplied (cumulative `--watch` mode), bars auto-scale
    to the busiest channel across all rounds and channels hit during the latest
    round are marked with `*`.
    """
    if len(hits) != NUM_CHANNELS:
        raise ValueError(f"Expected {NUM_CHANNELS} channels, got {len(hits)}")
    if recent_hits is not None and len(recent_hits) != NUM_CHANNELS:
        raise ValueError(f"Expected {NUM_CHANNELS} recent_hits channels, got {len(recent_hits)}")
    if bin_size not in (1, 2, 4):
        raise ValueError("bin_size must be 1, 2, or 4")

    total_sweeps = max(1, sweeps)
    peak = max(hits) if hits else 0
    total_hits = sum(hits)
    scale = max(1, peak) if recent_hits is not None else total_sweeps

    hdr = f"2.4 GHz RPD spectrum (2400-2525 MHz, {sweeps} sweeps"
    if round_num is not None:
        hdr += f", round {round_num}"
    hdr += ", threshold >= -64 dBm)"
    lines = [
        hdr,
        f"Total hits: {total_hits}  |  Peak: {peak}/{sweeps} ({(100.0 * peak / total_sweeps):.1f}%)",
    ]

    # Top-5 busiest individual 1 MHz channels.
    top = sorted(((ch, h) for ch, h in enumerate(hits) if h > 0), key=lambda x: (-x[1], x[0]))[:5]
    if top:
        parts = []
        for ch, h in top:
            tag = channel_annotations(ch)
            parts.append(f"{2400 + ch} MHz{f' {tag}' if tag else ''} ({h})")
        lines.append("Top active: " + ", ".join(parts))
    else:
        lines.append("Top active: (none yet >= -64 dBm)")
    if recent_hits is not None:
        lines.append("Legend: bar = cumulative (auto-scaled)   * = hit in latest round")
    lines.append("")

    blocks = " ░▒▓█"
    for start in range(0, NUM_CHANNELS, bin_size):
        lo = start
        hi = min(start + bin_size - 1, NUM_CHANNELS - 1)
        val = max(hits[lo:hi + 1])
        is_now = bool(recent_hits is not None and any(recent_hits[lo:hi + 1]))
        freq = 2400 + lo
        bar_f = (val / scale) * width if val > 0 else 0.0
        full = int(bar_f)
        frac = bar_f - full
        bar = "█" * full
        if val > 0 and full == 0:
            bar = blocks[1]
        elif full < width and frac > 0.0:
            bar += blocks[min(len(blocks) - 1, int(frac * (len(blocks) - 1)) + 1)]
        bar = bar.ljust(width)
        notes = []
        for c in range(lo, hi + 1):
            t = channel_annotations(c)
            if t and t not in notes:
                notes.append(t)
        suffix = f"  [{', '.join(notes)}]" if notes else ""
        pct = 100.0 * val / total_sweeps
        mark = "*" if is_now else " "
        ch_lbl = f"ch{lo:03d}" if bin_size == 1 else f"ch{lo:03d}-{hi:03d}"
        lines.append(f"{freq:4d} MHz {ch_lbl} |{bar}| {mark}{val:3d}/{sweeps:<3d} ({pct:5.1f}%){suffix}")
    return "\n".join(lines)
