"""Scan using the nice!nano bridge board instead of the Pi's own radio.

The board is BadBLE's keyboard bridge, and it has a radio and an aerial of its
own. The Pi shares one chip and one antenna between Wi-Fi and Bluetooth, so
scanning there slows anything running over Wi-Fi - an SSH session into the Pi
included. Scanning on the board does not touch Wi-Fi at all.

It gives back the same `Report` objects the Pi's radio does, carrying the raw
advertising bytes, so a scan from either radio is decoded by exactly the same
code and shows the same thing.

What it costs: the board cannot be a keyboard at the same time. One radio
cannot give a keyboard link its timing and chase advertisements at once, so
the firmware refuses to scan while a host is connected.
"""

import time

from hciscan import Report, ScanError

#: The bridge's data serial. The first CDC interface is the CircuitPython
#: console, and opening that stops the firmware; the second is this one.
DEFAULT_PORT = "/dev/ttyACM1"
BAUDRATE = 115200

#: The board's address types are _bleio's, which are finer-grained than the
#: two the HCI layer reports. Public stays public and everything else is
#: random, which is the distinction a listing actually shows.
PUBLIC, RANDOM = 0x00, 0x01


class NanoError(ScanError):
    """The board is missing, busy being a keyboard, or did not answer."""


def parse_line(line):
    """Decode one line from the bridge into (kind, value).

    kind is "advert", "done", "error", or None for anything else - the board
    shares this serial with its own status lines and CircuitPython's output,
    so unrecognised lines are ignored rather than treated as failures.
    """
    line = (line or "").strip()
    if not line:
        return None, None
    head, _, rest = line.partition(" ")
    if head == "ADV":
        return "advert", _advert(rest)
    if head == "SCANNED":
        try:
            return "done", int(rest.strip())
        except ValueError:
            return "done", 0
    if head == "ERR":
        return "error", rest.strip()
    return None, None


def _advert(rest):
    """`<address> <type> <rssi> <scan response> <hex>` into a Report."""
    parts = rest.split()
    if len(parts) < 5:
        return None
    address, kind, rssi, scan_response, data = parts[:5]
    try:
        address_type = PUBLIC if int(kind) == 0 else RANDOM
        rssi = int(rssi)
        raw = bytes.fromhex(data)
    except ValueError:
        return None
    event_type = 0x04 if scan_response == "1" else 0x00
    return Report(address.upper(), address_type, event_type, rssi, raw)


class NanoScanner:
    """A scan running on the bridge board, driven over its serial link."""

    def __init__(self, port=DEFAULT_PORT, active=False, baudrate=BAUDRATE):
        self.port = port
        self.active = active
        self.baudrate = baudrate
        self.heard = None          # what the board said it saw, once finished
        self._serial = None

    def __enter__(self):
        try:
            import serial
        except ImportError:
            raise NanoError("pyserial is needed to talk to the board "
                            "(sudo apt install python3-serial)")
        try:
            self._serial = serial.Serial(self.port, self.baudrate, timeout=1.0)
        except Exception as exc:
            raise NanoError("cannot open the bridge at %s: %s\n"
                            "Is the board plugged in, and the Pi's USB port "
                            "in host mode? See BadBLE > Bridge status."
                            % (self.port, exc))
        return self

    def __exit__(self, *exc):
        if self._serial is not None:
            self._serial.close()
            self._serial = None

    def listen(self, seconds):
        """Ask the board to scan, yielding Reports as they arrive.

        The board scans for the time asked and then says how many it heard,
        which is the only way to notice lines lost on the way back: its
        writes are non-blocking and it drops output when the buffer fills.
        """
        if self._serial is None:
            raise NanoError("the scanner is not open")
        self._serial.reset_input_buffer()
        self._serial.write(b"C %d %d\n" % (int(seconds),
                                           1 if self.active else 0))
        self._serial.flush()

        # Generous: the board answers when its own scan finishes, and a
        # late answer is not the same as no answer.
        deadline = time.monotonic() + seconds + 15
        sent = 0
        while time.monotonic() < deadline:
            raw = self._serial.readline()
            if not raw:
                continue
            kind, value = parse_line(raw.decode("utf-8", "replace"))
            if kind == "advert" and value is not None:
                sent += 1
                yield value
            elif kind == "error":
                raise NanoError("the board refused: %s" % value)
            elif kind == "done":
                self.heard = value
                self.lost = max(0, value - sent)
                return
        raise NanoError("the board did not finish the scan in time")


def available(port=DEFAULT_PORT):
    """True if the bridge's data serial exists at all."""
    import os
    return os.path.exists(port)
