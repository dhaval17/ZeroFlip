"""Build USB HID keyboard reports and send them to a Linux HID gadget device.

A boot-keyboard report is 8 bytes: [modifier, reserved, k1, k2, k3, k4, k5, k6].
A key is "tapped" by writing a report with the key held, then a report of zeros
to release it.
"""
import time

REPORT_LEN = 8
EMPTY_REPORT = bytes(REPORT_LEN)


def build_report(modifier=0, keys=()):
    """Return an 8-byte boot-keyboard report for the given modifier and keys."""
    keys = list(keys)[:6]
    keys += [0] * (6 - len(keys))
    return bytes([modifier & 0xFF, 0] + [k & 0xFF for k in keys])


class HIDKeyboard:
    """Writes keyboard reports to a HID gadget device (e.g. /dev/hidg0)."""

    def __init__(self, device="/dev/hidg0", press_delay=0.005):
        self.device = device
        self.press_delay = press_delay
        self._fh = None

    def __enter__(self):
        self._fh = open(self.device, "wb", buffering=0)
        return self

    def __exit__(self, *exc):
        if self._fh is not None:
            try:
                self._fh.write(EMPTY_REPORT)  # make sure nothing stays held
            except OSError:
                pass
            self._fh.close()
            self._fh = None

    def tap(self, modifier=0, keys=()):
        """Press the modifier + keys, then release everything."""
        self._fh.write(build_report(modifier, keys))
        time.sleep(self.press_delay)
        self._fh.write(EMPTY_REPORT)
        time.sleep(self.press_delay)
