"""Pure-Python TI CC1101 driver for ZeroFlip (Sub-GHz, passive/diagnostic).

Built for the Ebyte E07-M1101D-SMA (433 MHz tuned CC1101 module) wired to a
Raspberry Pi Zero 2 W or Pi 3 B+ on SPI0 CE1 (/dev/spidev0.1) with GDO0 on
GPIO23 and optional GDO2 on GPIO22. Uses an injectable transport layer so all
unit tests run without hardware.

Step 2 scope is strictly **receive-only / diagnostic**: SPI probe, register
inspection, GDO0/GDO2 continuity check, calibrated single-frequency RSSI meter,
and Sub-GHz spectrum scanning. It never issues STX.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Callable, Protocol

# SPI header bits (CC1101 datasheet §10.1).
SPI_WRITE = 0x00
SPI_BURST = 0x40
SPI_READ = 0x80
# Status registers (0x30..0x3D) share addresses with command strobes, so
# reading them MUST set both READ and BURST (0xC0).
SPI_READ_STATUS = SPI_READ | SPI_BURST

# Configuration registers (0x00..0x2E).
REG_IOCFG2 = 0x00
REG_IOCFG1 = 0x01
REG_IOCFG0 = 0x02
REG_FIFOTHR = 0x03
REG_SYNC1 = 0x04
REG_SYNC0 = 0x05
REG_PKTLEN = 0x06
REG_PKTCTRL1 = 0x07
REG_PKTCTRL0 = 0x08
REG_ADDR = 0x09
REG_CHANNR = 0x0A
REG_FSCTRL1 = 0x0B
REG_FSCTRL0 = 0x0C
REG_FREQ2 = 0x0D
REG_FREQ1 = 0x0E
REG_FREQ0 = 0x0F
REG_MDMCFG4 = 0x10
REG_MDMCFG3 = 0x11
REG_MDMCFG2 = 0x12
REG_MDMCFG1 = 0x13
REG_MDMCFG0 = 0x14
REG_DEVIATN = 0x15
REG_MCSM2 = 0x16
REG_MCSM1 = 0x17
REG_MCSM0 = 0x18
REG_FOCCFG = 0x19
REG_BSCFG = 0x1A
REG_AGCCTRL2 = 0x1B
REG_AGCCTRL1 = 0x1C
REG_AGCCTRL0 = 0x1D
REG_WOREVT1 = 0x1E
REG_WOREVT0 = 0x1F
REG_WORCTRL = 0x20
REG_FREND1 = 0x21
REG_FREND0 = 0x22
REG_FSCAL3 = 0x23
REG_FSCAL2 = 0x24
REG_FSCAL1 = 0x25
REG_FSCAL0 = 0x26
REG_FSTEST = 0x29
REG_TEST2 = 0x2C
REG_TEST1 = 0x2D
REG_TEST0 = 0x2E
REG_PATABLE = 0x3E

# Status registers (read with SPI_READ_STATUS = 0xC0).
STAT_PARTNUM = 0x30
STAT_VERSION = 0x31
STAT_FREQEST = 0x32
STAT_LQI = 0x33
STAT_RSSI = 0x34
STAT_MARCSTATE = 0x35
STAT_WORTIME1 = 0x36
STAT_WORTIME0 = 0x37
STAT_PKTSTATUS = 0x38
STAT_VCO_VC_DAC = 0x39
STAT_TXBYTES = 0x3A
STAT_RXBYTES = 0x3B

# Command strobes (0x30..0x3D).
STROBE_SRES = 0x30
STROBE_SFSTXON = 0x31
STROBE_SXOFF = 0x32
STROBE_SCAL = 0x33
STROBE_SRX = 0x34
STROBE_STX = 0x35  # never issued by this diagnostic driver
STROBE_SIDLE = 0x36
STROBE_SWOR = 0x38
STROBE_SPWD = 0x39
STROBE_SFRX = 0x3A
STROBE_SFTX = 0x3B
STROBE_SWORRST = 0x3C
STROBE_SNOP = 0x3D

# IOCFG special output values (datasheet Table 41).
IOCFG_SERIAL_DATA_OUT = 0x0D
IOCFG_CHIP_RDYN = 0x29
IOCFG_HIZ = 0x2E
IOCFG_HW0 = 0x2F         # drives pin LOW
IOCFG_HW1 = 0x6F         # HW0 inverted -> drives pin HIGH
IOCFG_CLK_XOSC_192 = 0x3F

# MARCSTATE names (lower 5 bits, datasheet §29.2).
MARCSTATE_NAMES = {
    0x00: "SLEEP",
    0x01: "IDLE",
    0x02: "XOFF",
    0x03: "VCOON_MC",
    0x04: "REGON_MC",
    0x05: "MANCAL",
    0x06: "VCOON",
    0x07: "REGON",
    0x08: "STARTCAL",
    0x09: "BWBOOST",
    0x0A: "FS_LOCK",
    0x0B: "IFADCON",
    0x0C: "ENDCAL",
    0x0D: "RX",
    0x0E: "RX_END",
    0x0F: "RX_RST",
    0x10: "TXRX_SWITCH",
    0x11: "RXFIFO_OVERFLOW",
    0x12: "FSTXON",
    0x13: "TX",
    0x14: "TX_END",
    0x15: "RXTX_SWITCH",
    0x16: "TXFIFO_UNDERFLOW",
}

# OOK PA_TABLE[1] values at 433 MHz (CC1101 DN013; PA_TABLE[0] is always 0x00).
TX_POWER_OOK_433 = {
    "low": 0x26,   # ~-10 dBm (safe close-range desk test)
    "mid": 0x50,   # ~0 dBm
    "high": 0x84,  # ~+5 dBm
    "max": 0xC0,   # ~+10 dBm
}
MAX_TX_REPEATS = 100

# Hardware defaults matching ZeroFlip's E07-M1101D-SMA wiring on Pi Zero 2 W.
DEFAULT_SPI_BUS = 0
DEFAULT_SPI_DEV = 1          # CE1 / Pin 26 (/dev/spidev0.1)
DEFAULT_SPI_HZ = 500_000
DEFAULT_GDO0_PIN = 23        # Pin 16
DEFAULT_GDO2_PIN = 22        # Pin 15 (optional)
DEFAULT_GPIO_CHIP = "/dev/gpiochip0"
DEFAULT_XTAL_HZ = 26_000_000
DEFAULT_RSSI_OFFSET_DB = 74.0  # CC1101 typical @ 433 MHz (datasheet Table 33)

# Ebyte E07-M1101D-SMA rated band (matching network tuned for 433 MHz).
E07_MIN_HZ = 387_000_000
E07_MAX_HZ = 464_000_000

# Full CC1101 silicon operating bands (datasheet §4.1).
CC1101_BANDS_HZ = (
    (300_000_000, 348_000_000),
    (387_000_000, 464_000_000),
    (779_000_000, 928_000_000),
)

# Known ISM markers across all CC1101 silicon bands for spectrum annotations.
BAND_MARKERS_MHZ = {
    315.00: "ISM 315",
    433.05: "LPD ch1",
    433.42: "433.42",
    433.92: "ISM 433.92",
    434.42: "434.42",
    434.78: "LPD ch69",
    865.50: "IN 865-867",
    868.30: "EU 868",
    915.00: "US 915",
}

# Full CC1101 multi-band sweep definitions: (name, start_mhz, stop_mhz, step_khz, note).
ALL_BANDS = (
    ("300-348", 300.0, 348.0, 1000.0, "315 MHz ISM (attenuated on E07 433)"),
    ("387-464", 387.0, 464.0, 1000.0, "433 MHz ISM (E07 tuned band)"),
    ("779-928", 779.0, 928.0, 2000.0, "868/915 MHz ISM (attenuated on E07 433)"),
)

# Flipper-style RX presets (register dicts for 26 MHz crystal).
# Kept intentionally compact & standard; async serial RX on GDO0.
PRESETS: dict[str, dict[int, int]] = {
    "AM650": {
        REG_FSCTRL1: 0x06,
        REG_MDMCFG4: 0x17,   # ~650 kHz RX BW
        REG_MDMCFG3: 0x32,
        REG_MDMCFG2: 0x30,   # ASK/OOK, no sync/preamble
        REG_MDMCFG1: 0x23,
        REG_MDMCFG0: 0xF8,
        REG_DEVIATN: 0x00,
        REG_PKTCTRL1: 0x04,
        REG_PKTCTRL0: 0x32,  # async serial mode, infinite length
        REG_MCSM0: 0x18,     # auto-calibrate IDLE -> RX/TX
        REG_FOCCFG: 0x18,
        REG_AGCCTRL2: 0x07,
        REG_AGCCTRL1: 0x00,
        REG_AGCCTRL0: 0x91,
        REG_FREND1: 0xB6,
        REG_FREND0: 0x11,
        REG_FSCAL3: 0xE9,
        REG_FSCAL2: 0x2A,
        REG_FSCAL1: 0x00,
        REG_FSCAL0: 0x1F,
        REG_TEST2: 0x81,
        REG_TEST1: 0x35,
        REG_TEST0: 0x09,
        REG_IOCFG0: IOCFG_SERIAL_DATA_OUT,
    },
    "AM270": {
        REG_FSCTRL1: 0x06,
        REG_MDMCFG4: 0x67,   # ~270.8 kHz RX BW
        REG_MDMCFG3: 0x32,
        REG_MDMCFG2: 0x30,   # ASK/OOK, no sync/preamble
        REG_MDMCFG1: 0x23,
        REG_MDMCFG0: 0xF8,
        REG_DEVIATN: 0x00,
        REG_PKTCTRL1: 0x04,
        REG_PKTCTRL0: 0x32,
        REG_MCSM0: 0x18,
        REG_FOCCFG: 0x18,
        REG_AGCCTRL2: 0x07,
        REG_AGCCTRL1: 0x00,
        REG_AGCCTRL0: 0x91,
        REG_FREND1: 0xB6,
        REG_FREND0: 0x11,
        REG_FSCAL3: 0xE9,
        REG_FSCAL2: 0x2A,
        REG_FSCAL1: 0x00,
        REG_FSCAL0: 0x1F,
        REG_TEST2: 0x81,
        REG_TEST1: 0x35,
        REG_TEST0: 0x09,
        REG_IOCFG0: IOCFG_SERIAL_DATA_OUT,
    },
    "FM238": {
        REG_FSCTRL1: 0x06,
        REG_MDMCFG4: 0x67,   # ~270.8 kHz RX BW
        REG_MDMCFG3: 0x83,
        REG_MDMCFG2: 0x00,   # 2-FSK, no sync/preamble
        REG_MDMCFG1: 0x22,
        REG_MDMCFG0: 0xF8,
        REG_DEVIATN: 0x15,   # ~2.38 kHz dev (Flipper FM238 approx)
        REG_PKTCTRL1: 0x04,
        REG_PKTCTRL0: 0x32,
        REG_MCSM0: 0x18,
        REG_FOCCFG: 0x16,
        REG_AGCCTRL2: 0x43,
        REG_AGCCTRL1: 0x40,
        REG_AGCCTRL0: 0x91,
        REG_FREND1: 0x56,
        REG_FREND0: 0x10,
        REG_FSCAL3: 0xE9,
        REG_FSCAL2: 0x2A,
        REG_FSCAL1: 0x00,
        REG_FSCAL0: 0x1F,
        REG_TEST2: 0x81,
        REG_TEST1: 0x35,
        REG_TEST0: 0x09,
        REG_IOCFG0: IOCFG_SERIAL_DATA_OUT,
    },
    "FM476": {
        REG_FSCTRL1: 0x06,
        REG_MDMCFG4: 0x57,   # ~325 kHz RX BW
        REG_MDMCFG3: 0x83,
        REG_MDMCFG2: 0x00,   # 2-FSK, no sync/preamble
        REG_MDMCFG1: 0x22,
        REG_MDMCFG0: 0xF8,
        REG_DEVIATN: 0x47,   # ~47.6 kHz dev
        REG_PKTCTRL1: 0x04,
        REG_PKTCTRL0: 0x32,
        REG_MCSM0: 0x18,
        REG_FOCCFG: 0x16,
        REG_AGCCTRL2: 0x43,
        REG_AGCCTRL1: 0x40,
        REG_AGCCTRL0: 0x91,
        REG_FREND1: 0x56,
        REG_FREND0: 0x10,
        REG_FSCAL3: 0xE9,
        REG_FSCAL2: 0x2A,
        REG_FSCAL1: 0x00,
        REG_FSCAL0: 0x1F,
        REG_TEST2: 0x81,
        REG_TEST1: 0x35,
        REG_TEST0: 0x09,
        REG_IOCFG0: IOCFG_SERIAL_DATA_OUT,
    },
    "SCAN": {
        REG_FSCTRL1: 0x06,
        REG_MDMCFG4: 0xB7,   # ~116.1 kHz RX BW (updated dynamically per step)
        REG_MDMCFG3: 0x83,
        REG_MDMCFG2: 0x30,   # ASK/OOK, no sync (pure energy/RSSI detect)
        REG_MDMCFG1: 0x22,
        REG_MDMCFG0: 0xF8,
        REG_DEVIATN: 0x00,
        REG_PKTCTRL1: 0x04,
        REG_PKTCTRL0: 0x32,
        REG_MCSM0: 0x18,     # auto-calibrate IDLE -> RX
        REG_FOCCFG: 0x16,
        REG_AGCCTRL2: 0x03,  # datasheet-friendly RX RSSI AGC defaults
        REG_AGCCTRL1: 0x40,
        REG_AGCCTRL0: 0x91,
        REG_FREND1: 0x56,
        REG_FREND0: 0x10,
        REG_FSCAL3: 0xE9,
        REG_FSCAL2: 0x2A,
        REG_FSCAL1: 0x00,
        REG_FSCAL0: 0x1F,
        REG_TEST2: 0x81,
        REG_TEST1: 0x35,
        REG_TEST0: 0x09,
    },
}

# Standard CC1101 RX channel filter bandwidth options (CHANBW_E, CHANBW_M, kHz @ 26 MHz).
def chanbw_options_khz(xtal_hz: int = DEFAULT_XTAL_HZ) -> list[tuple[int, int, float]]:
    opts = []
    for e in range(4):
        for m in range(4):
            bw_khz = xtal_hz / (8.0 * (4 + m) * (1 << e)) / 1000.0
            opts.append((e, m, bw_khz))
    opts.sort(key=lambda item: item[2])
    return opts


def select_chanbw(target_khz: float, xtal_hz: int = DEFAULT_XTAL_HZ) -> tuple[int, float]:
    """Return `(mdmcfg4_hi_nibble, actual_bw_khz)` for the smallest BW >= target_khz."""
    opts = chanbw_options_khz(xtal_hz)
    for e, m, bw in opts:
        if bw >= target_khz * 0.99:
            return ((e << 6) | (m << 4), bw)
    e, m, bw = opts[-1]
    return ((e << 6) | (m << 4), bw)


def freq_hz_to_regs(freq_hz: int | float, xtal_hz: int = DEFAULT_XTAL_HZ) -> tuple[int, int, int]:
    """Convert frequency in Hz to `(FREQ2, FREQ1, FREQ0)` register bytes."""
    word = round(freq_hz * (1 << 16) / xtal_hz)
    word = max(0, min(0x3FFFFF, word))
    return ((word >> 16) & 0xFF, (word >> 8) & 0xFF, word & 0xFF)


def regs_to_freq_hz(freq2: int, freq1: int, freq0: int, xtal_hz: int = DEFAULT_XTAL_HZ) -> float:
    """Convert `(FREQ2, FREQ1, FREQ0)` register bytes back to Hz."""
    word = ((freq2 & 0xFF) << 16) | ((freq1 & 0xFF) << 8) | (freq0 & 0xFF)
    return word * (xtal_hz / float(1 << 16))


def validate_frequency_hz(freq_hz: float, *, allow_out_of_band: bool = False) -> None:
    """Enforce E07-M1101D-SMA 387-464 MHz band unless `allow_out_of_band=True`."""
    in_silicon = any(lo <= freq_hz <= hi for lo, hi in CC1101_BANDS_HZ)
    if not in_silicon:
        raise CC1101Error(
            f"{freq_hz / 1e6:.3f} MHz is outside CC1101 hardware bands "
            "(300-348, 387-464, 779-928 MHz)."
        )
    if not allow_out_of_band and not (E07_MIN_HZ <= freq_hz <= E07_MAX_HZ):
        raise CC1101Error(
            f"{freq_hz / 1e6:.3f} MHz is outside the E07-M1101D-SMA rated band "
            "(387-464 MHz). Pass --out-of-band to override (reduced RF performance)."
        )


def recommended_fscal2(freq_hz: float) -> int:
    """Return auto-cal FSCAL2 matching the CC1101 VCO core for `freq_hz`.

    Verified live on E07-M1101D-SMA: forcing high VCO (0x2A) below ~417 MHz pins
    FSCAL1 at 0x00 and causes a bogus ~-64 dBm unlocked floor. Low VCO (0x0A)
    locks cleanly across 387-420 MHz.
    """
    if 387_000_000 <= freq_hz < 420_000_000:
        return 0x0A
    if 300_000_000 <= freq_hz < 322_000_000:
        return 0x0A
    if 779_000_000 <= freq_hz < 828_000_000:
        return 0x0A
    return 0x2A


def raw_to_rssi_dbm(raw: int, rssi_offset_db: float = DEFAULT_RSSI_OFFSET_DB) -> float:
    """Convert CC1101 RSSI status byte to calibrated dBm (datasheet §17.3)."""
    signed = raw - 256 if raw >= 128 else raw
    return signed / 2.0 - rssi_offset_db


class CC1101Error(RuntimeError):
    """Raised on SPI/GPIO failure or invalid RF parameters."""


class Transport(Protocol):
    def xfer(self, data: list[int]) -> list[int]: ...
    def read_gpio(self, pin: int) -> int | None: ...
    def close(self) -> None: ...


class SpiGpioTransport:
    """Real Raspberry Pi transport using `spidev` and `libgpiod` (v2, v1, or RPi.GPIO)."""

    def __init__(
        self,
        bus: int = DEFAULT_SPI_BUS,
        dev: int = DEFAULT_SPI_DEV,
        max_speed_hz: int = DEFAULT_SPI_HZ,
        gdo0_pin: int | None = DEFAULT_GDO0_PIN,
        gdo2_pin: int | None = DEFAULT_GDO2_PIN,
        gpio_chip: str = DEFAULT_GPIO_CHIP,
    ):
        import spidev  # lazy import so unit tests need no Pi hardware libs

        self._spi = spidev.SpiDev()
        self._spi.open(bus, dev)
        self._spi.max_speed_hz = max_speed_hz
        self._spi.mode = 0

        self._gpio_pins = [p for p in (gdo0_pin, gdo2_pin) if p is not None]
        self._gpio_backend: str | None = None
        self._gpiod_req = None
        self._gpiod_lines: dict[int, object] = {}
        self._gpiod_chip = None
        self._rpigpio = None
        if self._gpio_pins:
            self._setup_gpios(gpio_chip, self._gpio_pins)

    def _setup_gpios(self, gpio_chip: str, pins: list[int]) -> None:
        try:
            import gpiod
        except ImportError:
            self._setup_gpios_rpigpio(pins)
            return

        if hasattr(gpiod, "request_lines") and hasattr(gpiod, "LineSettings"):
            from gpiod.line import Direction

            cfg = {p: gpiod.LineSettings(direction=Direction.INPUT) for p in pins}
            self._gpiod_req = gpiod.request_lines(
                gpio_chip,
                consumer="zeroflip-subghz",
                config=cfg,
            )
            self._gpio_backend = "gpiod2"
            return

        chip = gpiod.Chip(gpio_chip)
        self._gpiod_chip = chip
        for p in pins:
            line = chip.get_line(p)
            line.request(consumer="zeroflip-subghz", type=gpiod.LINE_REQ_DIR_IN)
            self._gpiod_lines[p] = line
        self._gpio_backend = "gpiod1"

    def _setup_gpios_rpigpio(self, pins: list[int]) -> None:
        import RPi.GPIO as GPIO

        GPIO.setwarnings(False)
        GPIO.setmode(GPIO.BCM)
        for p in pins:
            GPIO.setup(p, GPIO.IN)
        self._rpigpio = GPIO
        self._gpio_backend = "rpigpio"

    def xfer(self, data: list[int]) -> list[int]:
        return list(self._spi.xfer2(data))

    def read_gpio(self, pin: int) -> int | None:
        if pin not in self._gpio_pins:
            return None
        if self._gpio_backend == "gpiod2":
            return int(self._gpiod_req.get_value(pin).value)
        if self._gpio_backend == "gpiod1":
            return int(self._gpiod_lines[pin].get_value())
        if self._gpio_backend == "rpigpio":
            return int(self._rpigpio.input(pin))
        return None

    def close(self) -> None:
        try:
            if self._gpio_backend == "gpiod2" and self._gpiod_req is not None:
                self._gpiod_req.release()
            elif self._gpio_backend == "gpiod1":
                for line in self._gpiod_lines.values():
                    line.release()
                if self._gpiod_chip is not None:
                    self._gpiod_chip.close()
        finally:
            self._spi.close()


@dataclass
class ProbeResult:
    detected: bool
    status: int
    partnum: int
    version: int
    marcstate: int
    freq0_wrote: int
    freq0_read: int
    freq0_test_ok: bool
    default_freq_hz: float
    registers: dict[str, int]
    gdo0_test_ok: bool | None = None
    gdo2_test_ok: bool | None = None
    crystal_toggles: int | None = None


@dataclass
class BandBin:
    freq_mhz: float
    avg_dbm: float
    peak_dbm: float
    min_dbm: float
    last_dbm: float
    samples: int


class CC1101:
    """High-level diagnostic CC1101 controller."""

    def __init__(
        self,
        transport: Transport,
        *,
        xtal_hz: int = DEFAULT_XTAL_HZ,
        rssi_offset_db: float = DEFAULT_RSSI_OFFSET_DB,
        gdo0_pin: int | None = DEFAULT_GDO0_PIN,
        gdo2_pin: int | None = DEFAULT_GDO2_PIN,
        sleep_fn: Callable[[float], None] = time.sleep,
        monotonic_fn: Callable[[], float] = time.monotonic,
    ):
        self._t = transport
        self._xtal_hz = xtal_hz
        self._rssi_offset = rssi_offset_db
        self._gdo0_pin = gdo0_pin
        self._gdo2_pin = gdo2_pin
        self._sleep = sleep_fn
        self._monotonic = monotonic_fn

    def __enter__(self) -> "CC1101":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._t.close()

    # ── Low-level SPI helpers ────────────────────────────────────────────────

    def strobe(self, cmd: int, *, allow_tx: bool = False) -> int:
        if cmd == STROBE_STX and not allow_tx:
            raise CC1101Error("STX requires allow_tx=True.")
        return self._t.xfer([cmd & 0x3F])[0]

    def write_patable_ook(self, on_level: int) -> None:
        """Write 2-byte OOK PA table: index 0 = OFF (0x00), index 1 = ON."""
        self._t.xfer([REG_PATABLE | SPI_BURST, 0x00, on_level & 0xFF])

    def read_reg(self, addr: int) -> int:
        return self._t.xfer([(addr & 0x3F) | SPI_READ, 0x00])[1]

    def read_status(self, addr: int) -> int:
        return self._t.xfer([(addr & 0x3F) | SPI_READ_STATUS, 0x00])[1]

    def write_reg(self, addr: int, val: int) -> int:
        return self._t.xfer([(addr & 0x3F) | SPI_WRITE, val & 0xFF])[0]

    def reset(self) -> int:
        st = self.strobe(STROBE_SRES)
        self._sleep(0.01)
        return st

    def idle(self) -> int:
        return self.strobe(STROBE_SIDLE)

    def marcstate(self) -> int:
        return self.read_status(STAT_MARCSTATE) & 0x1F

    def status_byte(self) -> int:
        return self.strobe(STROBE_SNOP)

    # ── Frequency & preset configuration ─────────────────────────────────────

    def set_frequency_hz(self, freq_hz: float, *, allow_out_of_band: bool = False) -> float:
        validate_frequency_hz(freq_hz, allow_out_of_band=allow_out_of_band)
        f2, f1, f0 = freq_hz_to_regs(freq_hz, self._xtal_hz)
        self.idle()
        self.write_reg(REG_CHANNR, 0x00)
        self.write_reg(REG_FREQ2, f2)
        self.write_reg(REG_FREQ1, f1)
        self.write_reg(REG_FREQ0, f0)
        self.write_reg(REG_FSCAL2, recommended_fscal2(freq_hz))
        return regs_to_freq_hz(f2, f1, f0, self._xtal_hz)

    def get_frequency_hz(self) -> float:
        f2 = self.read_reg(REG_FREQ2)
        f1 = self.read_reg(REG_FREQ1)
        f0 = self.read_reg(REG_FREQ0)
        return regs_to_freq_hz(f2, f1, f0, self._xtal_hz)

    def apply_preset(self, name: str) -> None:
        key = name.upper()
        if key not in PRESETS:
            raise CC1101Error(f"Unknown preset '{name}'. Choices: {', '.join(PRESETS)}.")
        self.idle()
        for reg, val in PRESETS[key].items():
            self.write_reg(reg, val)

    def set_rx_bandwidth_khz(self, bw_khz: float) -> float:
        hi, actual_khz = select_chanbw(bw_khz, self._xtal_hz)
        cur = self.read_reg(REG_MDMCFG4)
        self.write_reg(REG_MDMCFG4, (cur & 0x0F) | hi)
        return actual_khz

    def enter_rx(self, settle_ms: float = 2.0) -> None:
        self.strobe(STROBE_SRX)
        if settle_ms > 0:
            self._sleep(settle_ms / 1000.0)

    # ── Diagnostics ──────────────────────────────────────────────────────────

    def _test_gdo_line(self, iocfg_reg: int, restore_val: int, pin: int | None) -> bool | None:
        if pin is None:
            return None
        vals = []
        for cfg in (IOCFG_HW0, IOCFG_HW1, IOCFG_HW0, IOCFG_HW1):
            self.write_reg(iocfg_reg, cfg)
            self._sleep(0.002)
            v = self._t.read_gpio(pin)
            if v is None:
                self.write_reg(iocfg_reg, restore_val)
                return None
            vals.append(v)
        self.write_reg(iocfg_reg, restore_val)
        return vals == [0, 1, 0, 1]

    def _check_crystal_clock(self, duration_s: float = 0.03) -> int | None:
        if self._gdo0_pin is None:
            return None
        last = self._t.read_gpio(self._gdo0_pin)
        if last is None:
            return None
        self.write_reg(REG_IOCFG0, IOCFG_CLK_XOSC_192)
        toggles = 0
        t0 = self._monotonic()
        while self._monotonic() - t0 < duration_s:
            cur = self._t.read_gpio(self._gdo0_pin)
            if cur is not None and cur != last:
                toggles += 1
                last = cur
        return toggles

    def probe(self, *, test_gpios: bool = True) -> ProbeResult:
        status = self.status_byte()
        partnum = self.read_status(STAT_PARTNUM)
        version = self.read_status(STAT_VERSION)
        marc = self.marcstate()

        # Genuine CC1101 silicon has PARTNUM=0x00 and VERSION in {0x03,0x04,0x05,0x14}.
        detected = (status not in (0xFF,)) and (partnum == 0x00) and (version in (0x03, 0x04, 0x05, 0x14))
        if detected:
            self.reset()
            status = self.status_byte()
            partnum = self.read_status(STAT_PARTNUM)
            version = self.read_status(STAT_VERSION)
            marc = self.marcstate()

        iocfg2 = self.read_reg(REG_IOCFG2)
        iocfg0 = self.read_reg(REG_IOCFG0)
        freq2 = self.read_reg(REG_FREQ2)
        freq1 = self.read_reg(REG_FREQ1)
        freq0 = self.read_reg(REG_FREQ0)
        default_freq_hz = regs_to_freq_hz(freq2, freq1, freq0, self._xtal_hz)

        test_val = (freq0 ^ 0x5A) & 0xFF
        self.write_reg(REG_FREQ0, test_val)
        readback = self.read_reg(REG_FREQ0)
        self.write_reg(REG_FREQ0, freq0)
        freq0_ok = readback == test_val

        gdo0_ok = None
        gdo2_ok = None
        clk_toggles = None
        if detected and test_gpios:
            gdo0_ok = self._test_gdo_line(REG_IOCFG0, iocfg0, self._gdo0_pin)
            gdo2_ok = self._test_gdo_line(REG_IOCFG2, iocfg2, self._gdo2_pin)
            if gdo0_ok:
                clk_toggles = self._check_crystal_clock()

        regs = {
            "IOCFG2": iocfg2,
            "IOCFG0": iocfg0,
            "FREQ2": freq2,
            "FREQ1": freq1,
            "FREQ0": freq0,
            "MDMCFG4": self.read_reg(REG_MDMCFG4),
            "MDMCFG2": self.read_reg(REG_MDMCFG2),
            "MCSM0": self.read_reg(REG_MCSM0),
            "PKTCTRL0": self.read_reg(REG_PKTCTRL0),
            "AGCCTRL2": self.read_reg(REG_AGCCTRL2),
        }
        return ProbeResult(
            detected=detected,
            status=status,
            partnum=partnum,
            version=version,
            marcstate=marc,
            freq0_wrote=test_val,
            freq0_read=readback,
            freq0_test_ok=freq0_ok,
            default_freq_hz=default_freq_hz,
            registers=regs,
            gdo0_test_ok=gdo0_ok,
            gdo2_test_ok=gdo2_ok,
            crystal_toggles=clk_toggles,
        )

    # ── RSSI & spectrum scanning ─────────────────────────────────────────────

    def read_rssi_dbm(self, samples: int = 1) -> float:
        """Read calibrated RSSI (dBm) while already in RX mode."""
        if samples < 1:
            raise CC1101Error("samples must be >= 1")
        total = 0.0
        for _ in range(samples):
            total += raw_to_rssi_dbm(self.read_status(STAT_RSSI), self._rssi_offset)
        return total / samples

    def measure_rssi(
        self,
        freq_hz: float,
        *,
        preset: str = "AM650",
        samples: int = 8,
        dwell_ms: float = 2.0,
        allow_out_of_band: bool = False,
        configure: bool = True,
    ) -> tuple[float, float, float]:
        """Return `(min_dbm, avg_dbm, max_dbm)` on `freq_hz`."""
        if configure:
            self.apply_preset(preset)
            self.set_frequency_hz(freq_hz, allow_out_of_band=allow_out_of_band)
            self.enter_rx(settle_ms=dwell_ms)
        vals = [raw_to_rssi_dbm(self.read_status(STAT_RSSI), self._rssi_offset) for _ in range(samples)]
        return (min(vals), sum(vals) / len(vals), max(vals))

    def scan_band(
        self,
        start_mhz: float = 430.0,
        stop_mhz: float = 438.0,
        step_khz: float = 100.0,
        *,
        sweeps: int = 1,
        dwell_ms: float = 2.0,
        bw_khz: float | None = None,
        allow_out_of_band: bool = False,
    ) -> list[BandBin]:
        """Sweep `[start_mhz, stop_mhz]` and return per-frequency RSSI statistics."""
        if step_khz <= 0:
            raise CC1101Error("step_khz must be > 0")
        if stop_mhz < start_mhz:
            raise CC1101Error("stop_mhz must be >= start_mhz")
        if sweeps < 1:
            raise CC1101Error("sweeps must be >= 1")

        start_hz = start_mhz * 1e6
        stop_hz = stop_mhz * 1e6
        validate_frequency_hz(start_hz, allow_out_of_band=allow_out_of_band)
        validate_frequency_hz(stop_hz, allow_out_of_band=allow_out_of_band)

        step_hz = step_khz * 1e3
        n_steps = int(math.floor((stop_hz - start_hz) / step_hz + 1e-9)) + 1
        freqs = [start_hz + i * step_hz for i in range(n_steps)]

        # Save a tiny snapshot of registers we touch so scan leaves chip clean.
        saved = {
            r: self.read_reg(r)
            for r in (REG_FREQ2, REG_FREQ1, REG_FREQ0, REG_CHANNR, REG_MDMCFG4, REG_FSCAL2)
        }

        sums = [0.0] * n_steps
        peaks = [-999.0] * n_steps
        mins = [999.0] * n_steps
        lasts = [0.0] * n_steps

        try:
            self.apply_preset("SCAN")
            # Cap auto BW at 541.7 kHz: 812.5 kHz clashes with SCAN's TEST2=0x81/TEST1=0x35
            # and raises the floor from ~-100 dBm to a bogus ~-64 dBm across all bands.
            target_bw = bw_khz if bw_khz is not None else max(58.0, min(541.7, step_khz * 1.15))
            self.set_rx_bandwidth_khz(target_bw)

            for _ in range(sweeps):
                last_fscal2: int | None = None
                for i, hz in enumerate(freqs):
                    self.idle()
                    f2, f1, f0 = freq_hz_to_regs(hz, self._xtal_hz)
                    self.write_reg(REG_CHANNR, 0x00)
                    self.write_reg(REG_FREQ2, f2)
                    self.write_reg(REG_FREQ1, f1)
                    self.write_reg(REG_FREQ0, f0)
                    fscal2 = recommended_fscal2(hz)
                    if fscal2 != last_fscal2:
                        self.write_reg(REG_FSCAL2, fscal2)
                        last_fscal2 = fscal2
                    self.strobe(STROBE_SRX)
                    if dwell_ms > 0:
                        self._sleep(dwell_ms / 1000.0)
                    dbm = raw_to_rssi_dbm(self.read_status(STAT_RSSI), self._rssi_offset)
                    sums[i] += dbm
                    if dbm > peaks[i]:
                        peaks[i] = dbm
                    if dbm < mins[i]:
                        mins[i] = dbm
                    lasts[i] = dbm
        finally:
            self.idle()
            for r, v in saved.items():
                self.write_reg(r, v)

        return [
            BandBin(
                freq_mhz=freqs[i] / 1e6,
                avg_dbm=sums[i] / sweeps,
                peak_dbm=peaks[i],
                min_dbm=mins[i],
                last_dbm=lasts[i],
                samples=sweeps,
            )
            for i in range(n_steps)
        ]


# ── Formatting helpers ───────────────────────────────────────────────────────

def _marker_for_range(lo_mhz: float, hi_mhz: float) -> str:
    hits = [label for f, label in BAND_MARKERS_MHZ.items() if lo_mhz <= f <= hi_mhz]
    return hits[0] if hits else ""


def format_spectrum_chart(
    bins: list[BandBin],
    *,
    width: int = 36,
    max_rows: int = 36,
    floor_dbm: float | None = None,
    ceil_dbm: float | None = None,
    round_num: int | None = None,
    total_sweeps: int | None = None,
) -> str:
    """Render a compact ASCII/Unicode dBm spectrum chart."""
    if not bins:
        return "(no data)"

    # Group adjacent bins if there are more than max_rows so output fits SSH cleanly.
    step_group = max(1, math.ceil(len(bins) / max_rows))
    rows: list[tuple[float, float, float, float]] = []
    for i in range(0, len(bins), step_group):
        chunk = bins[i : i + step_group]
        lo = chunk[0].freq_mhz
        hi = chunk[-1].freq_mhz
        avg_v = sum(b.avg_dbm for b in chunk) / len(chunk)
        peak_v = max(b.peak_dbm for b in chunk)
        rows.append((lo, hi, avg_v, peak_v))

    all_avgs = [r[2] for r in rows]
    all_peaks = [r[3] for r in rows]
    lo_db = floor_dbm if floor_dbm is not None else min(-110.0, math.floor(min(all_avgs) / 5.0) * 5.0)
    hi_db = ceil_dbm if ceil_dbm is not None else max(lo_db + 20.0, math.ceil(max(all_peaks) / 5.0) * 5.0)
    span = max(1.0, hi_db - lo_db)

    def _idx(dbm: float) -> int:
        return max(0, min(width, int(round((dbm - lo_db) / span * width))))

    hdr_parts = [
        f"CC1101 Sub-GHz scan  {bins[0].freq_mhz:.2f}–{bins[-1].freq_mhz:.2f} MHz",
        f"({len(bins)} bins" + (f", x{step_group} grouped" if step_group > 1 else "") + ")",
    ]
    if round_num is not None:
        hdr_parts.append(f"round {round_num}")
    if total_sweeps is not None:
        hdr_parts.append(f"{total_sweeps} sweeps")
    lines = [
        "  " + "  ".join(hdr_parts),
        f"  Scale: {lo_db:5.0f} dBm |{'·' * (width - 2)}| {hi_db:5.0f} dBm   (█ avg, │ peak)",
    ]

    for lo, hi, avg_v, peak_v in rows:
        a_n = _idx(avg_v)
        p_n = _idx(peak_v)
        bar = [" "] * width
        for j in range(a_n):
            bar[j] = "█"
        if 0 < p_n <= width and p_n > a_n:
            bar[p_n - 1] = "│"
        marker = _marker_for_range(lo, hi)
        suffix = f"  {marker}" if marker else ""
        lines.append(
            f"  {lo:7.2f} MHz |{''.join(bar)}| {avg_v:6.1f} / {peak_v:6.1f} dBm{suffix}"
        )

    best = max(bins, key=lambda b: b.peak_dbm)
    floor_med = sorted(b.avg_dbm for b in bins)[len(bins) // 2]
    lines.append(
        f"  Noise median: {floor_med:.1f} dBm   •   Peak: {best.peak_dbm:.1f} dBm @ {best.freq_mhz:.3f} MHz"
    )
    return "\n".join(lines)


def format_rssi_meter(
    freq_mhz: float,
    avg_dbm: float,
    peak_dbm: float,
    min_dbm: float,
    *,
    floor_dbm: float = -112.0,
    ceil_dbm: float = -24.0,
    width: int = 38,
) -> str:
    """Format a single-line live dBm signal meter."""
    span = max(1.0, ceil_dbm - floor_dbm)
    a_n = max(0, min(width, int(round((avg_dbm - floor_dbm) / span * width))))
    p_n = max(0, min(width, int(round((peak_dbm - floor_dbm) / span * width))))
    bar = ["·"] * width
    for j in range(a_n):
        bar[j] = "█"
    if 0 < p_n <= width and p_n > a_n:
        bar[p_n - 1] = "│"
    return (
        f"  {freq_mhz:7.3f} MHz |{''.join(bar)}| "
        f"{avg_dbm:6.1f} dBm  (min {min_dbm:6.1f}, peak {peak_dbm:6.1f})"
    )


# ── Raw GDO0 edge capture (libgpiod v2 kernel timestamps) ────────────────────

def events_to_pulses(edges: list[tuple[int, bool]]) -> list[int]:
    """Convert `(timestamp_ns, is_rising)` pairs to signed microsecond durations.

    Between a rising edge and the next falling edge the pin was HIGH (+us).
    Between a falling edge and the next rising edge the pin was LOW (-us).
    """
    pulses: list[int] = []
    for (t0, rising0), (t1, rising1) in zip(edges, edges[1:]):
        if rising0 == rising1:
            continue
        dt_us = max(1, int(round((t1 - t0) / 1000.0)))
        pulses.append(dt_us if rising0 else -dt_us)
    return pulses


def capture_gdo0_raw(
    radio: CC1101,
    freq_hz: float,
    *,
    preset: str = "AM650",
    duration_s: float = 10.0,
    gpio_chip: str = DEFAULT_GPIO_CHIP,
    gdo0_pin: int = DEFAULT_GDO0_PIN,
    rssi_squelch_dbm: float | None = None,
    allow_out_of_band: bool = False,
) -> tuple[list[int], float, float]:
    """Capture raw async serial pulses from `GDO0` using `libgpiod` v2 timestamps.

    Returns `(signed_pulses_us, noise_floor_dbm, peak_rssi_dbm)`.
    When `rssi_squelch_dbm` is set, edges are only kept while recent RSSI is at
    or above that threshold (keeps idle receiver static out of `.sub` files).
    """
    import gpiod
    from gpiod.line import Edge

    radio.apply_preset(preset)
    radio.set_frequency_hz(freq_hz, allow_out_of_band=allow_out_of_band)
    radio.enter_rx(settle_ms=3.0)

    # Measure quick baseline floor before capture.
    baseline_samples = [radio.read_rssi_dbm(1) for _ in range(10)]
    noise_dbm = sorted(baseline_samples)[len(baseline_samples) // 2]
    peak_dbm = max(baseline_samples)

    edges: list[tuple[int, bool]] = []
    try:
        with gpiod.request_lines(
            gpio_chip,
            consumer="zeroflip-subghz-rx",
            config={
                gdo0_pin: gpiod.LineSettings(edge_detection=Edge.BOTH),
            },
            event_buffer_size=4096,
        ) as req:
            deadline = time.monotonic() + duration_s
            active = rssi_squelch_dbm is None
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                cur_rssi = radio.read_rssi_dbm(1)
                if cur_rssi > peak_dbm:
                    peak_dbm = cur_rssi
                wait_s = min(0.02 if rssi_squelch_dbm is not None else 0.05, remaining)
                if req.wait_edge_events(timeout=wait_s):
                    batch = req.read_edge_events()
                    # Re-sample RSSI right as edges arrive so we don't drop the first frame.
                    post_rssi = radio.read_rssi_dbm(1)
                    if post_rssi > peak_dbm:
                        peak_dbm = post_rssi
                    if rssi_squelch_dbm is None or post_rssi >= rssi_squelch_dbm or active:
                        for ev in batch:
                            edges.append((ev.timestamp_ns, ev.event_type == ev.Type.RISING_EDGE))
                    active = rssi_squelch_dbm is None or post_rssi >= rssi_squelch_dbm
                else:
                    active = rssi_squelch_dbm is None or cur_rssi >= rssi_squelch_dbm
    finally:
        radio.idle()

    return (events_to_pulses(edges), noise_dbm, peak_dbm)


# ── Discovery helpers (Frequency Analyzer & auto-save watch) ─────────────────

@dataclass
class FreqHit:
    timestamp: str
    freq_mhz: float
    peak_dbm: float
    baseline_dbm: float

    @property
    def snr_db(self) -> float:
        return self.peak_dbm - self.baseline_dbm


def detect_new_peaks(
    bins: list[BandBin],
    baseline_dbm: list[float],
    *,
    margin_db: float = 15.0,
    min_dbm: float = -85.0,
) -> BandBin | None:
    """Return the strongest bin exceeding both `baseline + margin_db` and `min_dbm`."""
    best: BandBin | None = None
    best_snr = -1.0
    for b, base in zip(bins, baseline_dbm):
        snr = b.peak_dbm - base
        if b.peak_dbm >= min_dbm and snr >= margin_db and snr > best_snr:
            best = b
            best_snr = snr
    return best


def measure_baseline_floor(
    radio: CC1101,
    freq_hz: float,
    *,
    preset: str = "AM650",
    samples: int = 16,
    dwell_ms: float = 3.0,
    allow_out_of_band: bool = False,
) -> float:
    """Return median noise floor (dBm) on `freq_hz` after entering RX."""
    radio.apply_preset(preset)
    radio.set_frequency_hz(freq_hz, allow_out_of_band=allow_out_of_band)
    radio.enter_rx(settle_ms=dwell_ms)
    vals = sorted(radio.read_rssi_dbm(1) for _ in range(max(3, samples)))
    return vals[len(vals) // 2]


def run_frequency_analyzer(
    radio: CC1101,
    *,
    start_mhz: float = 432.5,
    stop_mhz: float = 435.5,
    step_khz: float = 50.0,
    baseline_sweeps: int = 3,
    margin_db: float = 15.0,
    min_dbm: float = -85.0,
    dwell_ms: float = 1.5,
    seconds: float = 0.0,
    use_baseline: bool = True,
    allow_out_of_band: bool = False,
    on_baseline: Callable[[list[BandBin], list[float]], None] | None = None,
    on_hit: Callable[[FreqHit], None] | None = None,
) -> list[FreqHit]:
    """Continuously sweep `[start_mhz, stop_mhz]`, suppressing steady local spurs.

    Performs `baseline_sweeps` calibration passes first so constant spurs
    (e.g. 26 MHz crystal harmonics or Pi clock emissions) raise their own bin's
    floor and only genuine *new* RF bursts trigger `on_hit`.
    """
    bw_khz = max(58.0, min(541.7, step_khz * 1.4))
    if use_baseline:
        cal_bins = radio.scan_band(
            start_mhz=start_mhz,
            stop_mhz=stop_mhz,
            step_khz=step_khz,
            sweeps=max(1, baseline_sweeps),
            dwell_ms=dwell_ms,
            bw_khz=bw_khz,
            allow_out_of_band=allow_out_of_band,
        )
        # Use per-bin peak during calibration so intermittent local spurs stay suppressed.
        baseline = [b.peak_dbm for b in cal_bins]
    else:
        cal_bins = radio.scan_band(
            start_mhz=start_mhz,
            stop_mhz=stop_mhz,
            step_khz=step_khz,
            sweeps=1,
            dwell_ms=dwell_ms,
            bw_khz=bw_khz,
            allow_out_of_band=allow_out_of_band,
        )
        baseline = [-110.0] * len(cal_bins)

    if on_baseline is not None:
        on_baseline(cal_bins, baseline)

    hits: list[FreqHit] = []
    t0 = time.monotonic()
    deadline = t0 + seconds if seconds > 0 else None
    while deadline is None or time.monotonic() < deadline:
        cur = radio.scan_band(
            start_mhz=start_mhz,
            stop_mhz=stop_mhz,
            step_khz=step_khz,
            sweeps=1,
            dwell_ms=dwell_ms,
            bw_khz=bw_khz,
            allow_out_of_band=allow_out_of_band,
        )
        best = detect_new_peaks(cur, baseline, margin_db=margin_db, min_dbm=min_dbm)
        if best is not None:
            idx = cur.index(best)
            hit = FreqHit(
                timestamp=time.strftime("%H:%M:%S"),
                freq_mhz=best.freq_mhz,
                peak_dbm=best.peak_dbm,
                baseline_dbm=baseline[idx],
            )
            hits.append(hit)
            if on_hit is not None:
                on_hit(hit)
    return hits


def scan_all_bands(
    radio: CC1101,
    *,
    sweeps: int = 2,
    dwell_ms: float = 1.5,
    step_scale: float = 1.0,
) -> list[tuple[str, str, list[BandBin]]]:
    """Sweep all three CC1101 silicon bands (300-348, 387-464, 779-928 MHz).

    Note: Ebyte E07-M1101D-SMA has a 433 MHz RF matching network, so 300-348 and
    779-928 MHz work with reduced sensitivity (still catches nearby transmitters).
    """
    scale = max(0.25, float(step_scale))
    results: list[tuple[str, str, list[BandBin]]] = []
    for name, start_mhz, stop_mhz, base_step_khz, note in ALL_BANDS:
        step_khz = max(50.0, base_step_khz * scale)
        bins = radio.scan_band(
            start_mhz=start_mhz,
            stop_mhz=stop_mhz,
            step_khz=step_khz,
            sweeps=sweeps,
            dwell_ms=dwell_ms,
            allow_out_of_band=True,
        )
        results.append((name, note, bins))
    return results


def _signal_hint(freq_mhz: float) -> str:
    """Return a short best-effort label for well-known ISM bands or clock harmonics."""
    # Exact 26 MHz CC1101 crystal harmonics (e.g. 312, 338, 390, 416, 442 MHz).
    n = round(freq_mhz / 26.0)
    if n >= 11 and abs(freq_mhz - n * 26.0) <= 0.6:
        return f"26 MHz XTAL (x{n})"
    if 399.0 <= freq_mhz <= 401.0:
        return "400 MHz clock spur"
    if 314.0 <= freq_mhz <= 316.0:
        return "315 MHz ISM"
    if 433.05 <= freq_mhz <= 434.79:
        return "433 MHz ISM / LPD"
    if 865.0 <= freq_mhz <= 867.0:
        return "IN 865-867 IoT/LoRa"
    if 868.0 <= freq_mhz <= 868.6:
        return "EU 868 ISM"
    if 869.0 <= freq_mhz <= 894.0:
        return "Cellular B5 DL"
    if 902.0 <= freq_mhz <= 928.0:
        return "US 915 ISM"
    return ""


def format_all_bands_report(
    band_results: list[tuple[str, str, list[BandBin]]],
    *,
    width: int = 30,
    max_rows_per_band: int = 12,
    top_n: int = 10,
    round_num: int | None = None,
    total_sweeps: int | None = None,
) -> str:
    """Render a compact multi-band report covering all 3 CC1101 hardware bands."""
    hdr = "CC1101 ALL-BAND SCAN (300–348, 387–464, 779–928 MHz)"
    if round_num is not None:
        hdr += f"  round {round_num}"
    if total_sweeps is not None:
        hdr += f"  {total_sweeps} sweeps"
    lines = [
        "  " + hdr,
        "  Note: 300–348 & 779–928 MHz are attenuated on the 433 MHz-tuned E07-M1101D-SMA.",
    ]

    per_band_top: list[tuple[str, list[BandBin], float]] = []
    for name, note, bins in band_results:
        if not bins:
            continue
        med = sorted(b.avg_dbm for b in bins)[len(bins) // 2]
        top_bins = sorted(bins, key=lambda b: b.peak_dbm, reverse=True)
        per_band_top.append((name, top_bins, med))
        lines.append("")
        lines.append(f"  ── Band {name} MHz: {note} ──")
        chart = format_spectrum_chart(
            bins,
            width=width,
            max_rows=max_rows_per_band,
        )
        # Skip the generic first header line inside each sub-chart.
        lines.extend(chart.splitlines()[1:])

    if per_band_top:
        lines.append("")
        lines.append("  ── Top 3 signals per band ──")
        lines.append("    Band     Freq MHz     Peak      Avg    Min     +SNR   Hint")
        for bname, top_bins, med in per_band_top:
            picks: list[BandBin] = []
            for cand in top_bins:
                if all(abs(cand.freq_mhz - p.freq_mhz) >= 1.5 for p in picks):
                    picks.append(cand)
                if len(picks) == 3:
                    break
            if len(picks) < 3:
                for cand in top_bins:
                    if cand not in picks:
                        picks.append(cand)
                    if len(picks) == 3:
                        break
            for b in picks:
                snr = b.peak_dbm - med
                hint = _signal_hint(b.freq_mhz)
                lines.append(
                    f"    {bname:<7s}  {b.freq_mhz:7.2f}   "
                    f"{b.peak_dbm:6.1f}   {b.avg_dbm:6.1f}  {b.min_dbm:6.1f}  "
                    f"+{snr:4.1f}dB  {hint}"
                )
    return "\n".join(lines)


def watch_gdo0_bursts(
    radio: CC1101,
    freq_hz: float,
    *,
    preset: str = "AM650",
    margin_db: float = 15.0,
    squelch_dbm: float | None = None,
    idle_commit_s: float = 0.35,
    seconds: float = 0.0,
    gpio_chip: str = DEFAULT_GPIO_CHIP,
    gdo0_pin: int = DEFAULT_GDO0_PIN,
    allow_out_of_band: bool = False,
    on_armed: Callable[[float, float], None] | None = None,
    on_capture: Callable[[list[int], float, float], None] | None = None,
) -> int:
    """Stay armed passively and invoke `on_capture(pulses, noise_dbm, peak_dbm)` per press.

    Automatically measures the noise floor and sets squelch to
    `baseline + margin_db` unless `squelch_dbm` is explicitly supplied.
    """
    import gpiod
    from gpiod.line import Edge

    noise_dbm = measure_baseline_floor(
        radio,
        freq_hz,
        preset=preset,
        allow_out_of_band=allow_out_of_band,
    )
    thresh = squelch_dbm if squelch_dbm is not None else max(-95.0, noise_dbm + margin_db)
    if on_armed is not None:
        on_armed(noise_dbm, thresh)

    captures = 0
    edges: list[tuple[int, bool]] = []
    peak_dbm = noise_dbm
    in_burst = False
    last_strong_mono = 0.0
    hang_s = 0.05

    try:
        with gpiod.request_lines(
            gpio_chip,
            consumer="zeroflip-subghz-watch",
            config={gdo0_pin: gpiod.LineSettings(edge_detection=Edge.BOTH)},
            event_buffer_size=4096,
        ) as req:
            deadline = time.monotonic() + seconds if seconds > 0 else None
            while True:
                now = time.monotonic()
                if deadline is not None and now >= deadline:
                    break
                cur_rssi = radio.read_rssi_dbm(1)
                if cur_rssi >= thresh:
                    last_strong_mono = now
                    if not in_burst:
                        in_burst = True
                        peak_dbm = cur_rssi
                    elif cur_rssi > peak_dbm:
                        peak_dbm = cur_rssi
                wait_s = 0.02 if deadline is None else min(0.02, max(0.001, deadline - now))
                if req.wait_edge_events(timeout=wait_s):
                    batch = req.read_edge_events()
                    post_rssi = radio.read_rssi_dbm(1)
                    now2 = time.monotonic()
                    if post_rssi >= thresh:
                        last_strong_mono = now2
                        if not in_burst:
                            in_burst = True
                            peak_dbm = post_rssi
                        elif post_rssi > peak_dbm:
                            peak_dbm = post_rssi
                    if in_burst and (post_rssi >= thresh or (now2 - last_strong_mono) <= hang_s):
                        for ev in batch:
                            edges.append((ev.timestamp_ns, ev.event_type == ev.Type.RISING_EDGE))
                # Commit as soon as strong RF has been quiet for idle_commit_s,
                # even if idle OOK static edges continue ticking on GDO0.
                if in_burst and (time.monotonic() - last_strong_mono) >= idle_commit_s:
                    pulses = events_to_pulses(edges)
                    edges = []
                    in_burst = False
                    if pulses and on_capture is not None:
                        captures += 1
                        on_capture(pulses, noise_dbm, peak_dbm)
                    peak_dbm = noise_dbm
            # Flush any trailing active capture on exit.
            if edges and on_capture is not None:
                pulses = events_to_pulses(edges)
                if pulses:
                    captures += 1
                    on_capture(pulses, noise_dbm, peak_dbm)
    finally:
        radio.idle()
    return captures


def _sleep_until_ns(target_ns: int) -> None:
    """Hybrid sleep + spin wait for crisp microsecond OOK pulse timing."""
    while True:
        rem_ns = target_ns - time.perf_counter_ns()
        if rem_ns <= 0:
            return
        if rem_ns > 2_000_000:
            time.sleep((rem_ns - 1_500_000) / 1e9)


def transmit_raw_ook(
    radio: CC1101,
    freq_hz: float,
    pulses_us: list[int],
    *,
    preset: str = "AM650",
    power: str = "mid",
    repeats: int = 1,
    repeat_gap_us: int = 10_000,
    gpio_chip: str = DEFAULT_GPIO_CHIP,
    gdo0_pin: int = DEFAULT_GDO0_PIN,
    allow_out_of_band: bool = False,
) -> int:
    """Transmit signed microsecond OOK pulses by keying `GDO0` in async TX mode.

    Bounded to 1..100 repeats and requires an OOK preset (`AM650`/`AM270`).
    Returns the total number of pulse segments sent.
    """
    import gpiod
    from gpiod.line import Direction, Value

    key = preset.upper()
    if key not in ("AM650", "AM270"):
        raise CC1101Error(f"OOK TX supports AM650/AM270 only (got '{preset}').")
    pwr = power.lower()
    if pwr not in TX_POWER_OOK_433:
        raise CC1101Error(f"Unknown TX power '{power}'. Choices: {', '.join(TX_POWER_OOK_433)}.")
    if not (1 <= repeats <= MAX_TX_REPEATS):
        raise CC1101Error(f"repeats must be between 1 and {MAX_TX_REPEATS}.")
    if not pulses_us:
        raise CC1101Error("No pulse data to transmit.")

    cleaned = [int(p) for p in pulses_us if int(p) != 0]
    if not cleaned:
        raise CC1101Error("No non-zero pulse data to transmit.")

    radio.apply_preset(key)
    radio.set_frequency_hz(freq_hz, allow_out_of_band=allow_out_of_band)
    radio.write_reg(REG_IOCFG0, IOCFG_HIZ)  # High-Z so Pi drives GDO0 cleanly
    radio.write_reg(REG_FREND0, 0x11)       # PA_POWER=1 -> OOK index 0/1
    radio.write_patable_ook(TX_POWER_OOK_433[pwr])

    sent = 0
    try:
        with gpiod.request_lines(
            gpio_chip,
            consumer="zeroflip-subghz-tx",
            config={
                gdo0_pin: gpiod.LineSettings(
                    direction=Direction.OUTPUT,
                    output_value=Value.INACTIVE,
                ),
            },
        ) as req:
            radio.strobe(STROBE_STX, allow_tx=True)
            time.sleep(0.002)  # synth settle + auto-cal
            deadline = time.perf_counter_ns()
            for rep in range(repeats):
                for p in cleaned:
                    val = Value.ACTIVE if p > 0 else Value.INACTIVE
                    req.set_value(gdo0_pin, val)
                    deadline += abs(p) * 1000
                    _sleep_until_ns(deadline)
                    sent += 1
                req.set_value(gdo0_pin, Value.INACTIVE)
                if rep < repeats - 1 and repeat_gap_us > 0:
                    deadline += repeat_gap_us * 1000
                    _sleep_until_ns(deadline)
            req.set_value(gdo0_pin, Value.INACTIVE)
    finally:
        radio.idle()
        radio.write_reg(REG_IOCFG0, IOCFG_SERIAL_DATA_OUT)
    return sent
