"""Build USB HID keyboard reports and exchange them with a Linux HID gadget.

A boot-keyboard input report is 8 bytes: [modifier, reserved, k1..k6]. A key is
"tapped" by writing a report with the key held, then a report of zeros.

The host also sends us *output* reports - one byte of keyboard LED state - which
is the only way a keyboard learns whether Caps Lock is on. That matters: if the
target has Caps Lock on, every letter a payload types comes out inverted.
"""
import os
import select
import time

REPORT_LEN = 8
EMPTY_REPORT = bytes(REPORT_LEN)

# Bits of the keyboard LED output report the host sends us.
LED_NUM_LOCK = 0x01
LED_CAPS_LOCK = 0x02
LED_SCROLL_LOCK = 0x04
LED_COMPOSE = 0x08
LED_KANA = 0x10


def build_report(modifier=0, keys=()):
    """Return an 8-byte boot-keyboard report for the given modifier and keys."""
    keys = list(keys)[:6]
    keys += [0] * (6 - len(keys))
    return bytes([modifier & 0xFF, 0] + [k & 0xFF for k in keys])


def decode_leds(byte):
    """Decode a keyboard LED output report byte into a dict of lock states."""
    return {
        "num_lock": bool(byte & LED_NUM_LOCK),
        "caps_lock": bool(byte & LED_CAPS_LOCK),
        "scroll_lock": bool(byte & LED_SCROLL_LOCK),
        "compose": bool(byte & LED_COMPOSE),
        "kana": bool(byte & LED_KANA),
    }


class HIDKeyboard:
    """Reads and writes keyboard reports on a HID gadget device (/dev/hidg0)."""

    def __init__(self, device="/dev/hidg0", press_delay=0.005):
        self.device = device
        self.press_delay = press_delay
        self._fd = None

    def __enter__(self):
        # Opened read/write so the host's LED reports can be read back. The fd
        # stays blocking - writes to a hidg device should block until the host
        # has taken the report - and reads are gated with select() instead.
        self._fd = os.open(self.device, os.O_RDWR)
        return self

    def __exit__(self, *exc):
        if self._fd is not None:
            try:
                os.write(self._fd, EMPTY_REPORT)  # never leave a key held
            except OSError:
                pass
            os.close(self._fd)
            self._fd = None

    def tap(self, modifier=0, keys=()):
        """Press the modifier + keys, then release everything."""
        os.write(self._fd, build_report(modifier, keys))
        time.sleep(self.press_delay)
        os.write(self._fd, EMPTY_REPORT)
        time.sleep(self.press_delay)

    def read_leds(self, timeout=0.0):
        """Return the newest LED report byte the host has sent, or None.

        Waits up to `timeout` seconds for a first report, then drains whatever
        else is already queued so the most recent state wins. None means the
        host sent nothing, so the lock states are simply unknown.
        """
        latest = None
        readable, _, _ = select.select([self._fd], [], [], timeout)
        while readable:
            try:
                data = os.read(self._fd, REPORT_LEN)
            except OSError:
                break
            if not data:
                break
            latest = data[0]
            readable, _, _ = select.select([self._fd], [], [], 0)
        return latest
