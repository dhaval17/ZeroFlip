"""Hardware transport abstractions (I2C and SPI) for the Si512 reader."""

from __future__ import annotations

from abc import ABC, abstractmethod

from .registers import DEFAULT_I2C_ADDRESS


class Transport(ABC):
    """Minimal byte-register transport interface implemented by I2C and SPI backends."""

    @abstractmethod
    def read_reg(self, reg: int) -> int:
        """Read a single 8-bit register."""

    @abstractmethod
    def write_reg(self, reg: int, val: int) -> None:
        """Write a single 8-bit register."""

    @abstractmethod
    def close(self) -> None:
        """Release underlying OS device handles."""

    @property
    def description(self) -> str:
        return self.__class__.__name__


class I2CTransport(Transport):
    """Linux I2C transport using ``smbus2`` (tested on HW-147C V0.0.1 at address 0x28)."""

    def __init__(self, bus: int = 1, address: int = DEFAULT_I2C_ADDRESS):
        from smbus2 import SMBus  # Lazy import so SPI-only / test envs do not require smbus2

        self.bus_num = bus
        self.address = address
        self._bus = SMBus(bus)

    @property
    def description(self) -> str:
        return f"I2C(/dev/i2c-{self.bus_num}, addr=0x{self.address:02X})"

    def read_reg(self, reg: int) -> int:
        return int(self._bus.read_byte_data(self.address, reg & 0x3F))

    def write_reg(self, reg: int, val: int) -> None:
        self._bus.write_byte_data(self.address, reg & 0x3F, val & 0xFF)

    def close(self) -> None:
        self._bus.close()


class SPITransport(Transport):
    """Linux SPI transport using ``spidev``.

    Si512 / PN512 / MFRC522 SPI framing:
      * Write: ``[(reg << 1) & 0x7E, val]``
      * Read:  ``[((reg << 1) & 0x7E) | 0x80, 0x00]``

    Note: Implemented from the Si512/PN512 specification; I2C is the primary
    hardware-verified backend on HW-147C V0.0.1.
    """

    def __init__(self, bus: int = 0, device: int = 0, max_speed_hz: int = 1_000_000):
        import spidev  # Lazy import so I2C-only / test envs do not require spidev

        self.bus_num = bus
        self.device = device
        self.max_speed_hz = max_speed_hz
        self._spi = spidev.SpiDev()
        self._spi.open(bus, device)
        self._spi.max_speed_hz = max_speed_hz
        self._spi.mode = 0

    @staticmethod
    def encode_read_addr(reg: int) -> int:
        return ((reg << 1) & 0x7E) | 0x80

    @staticmethod
    def encode_write_addr(reg: int) -> int:
        return (reg << 1) & 0x7E

    @property
    def description(self) -> str:
        return f"SPI(/dev/spidev{self.bus_num}.{self.device}, {self.max_speed_hz} Hz)"

    def read_reg(self, reg: int) -> int:
        resp = self._spi.xfer2([self.encode_read_addr(reg), 0x00])
        return int(resp[1])

    def write_reg(self, reg: int, val: int) -> None:
        self._spi.xfer2([self.encode_write_addr(reg), val & 0xFF])

    def close(self) -> None:
        self._spi.close()
