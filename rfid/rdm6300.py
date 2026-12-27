"""The RDM6300 on a serial port.

The module only ever talks: 9600 baud, 8N1, one wire from its TX to the Pi's
GPIO15. Nothing is sent to it, so its RX is left unconnected. What the bytes
mean is em4100.py's business; this file only fetches them.
"""

import errno

import em4100

DEFAULT_PORT = "/dev/serial0"
BAUD = 9600

#: How long one poll waits for bytes. A message takes 15 ms at 9600 baud.
POLL_SECONDS = 0.1


class ReaderError(Exception):
    """The reader's serial port could not be used."""


def open_port(port):
    """The serial port, or a ReaderError saying what to do about it."""
    try:
        import serial
    except ImportError:
        raise ReaderError("pyserial is needed to talk to the RFID reader "
                          "(apt install python3-serial)")
    try:
        # Exclusive, because two readers would each get part of a message.
        return serial.Serial(port, BAUD, timeout=POLL_SECONDS, exclusive=True)
    except OSError as exc:              # pyserial's own errors are OSErrors
        if exc.errno == errno.ENOENT:
            raise ReaderError(
                "%s not found. Enable the reader first (ZeroFlip menu: RFID > "
                "Enable the reader), then reboot." % port)
        raise ReaderError("could not open %s: %s" % (port, exc))


class Reader:
    """An open RDM6300. Use it in a `with` block, and call poll() in a loop."""

    def __init__(self, port=DEFAULT_PORT, opener=open_port):
        self.port = port
        self.received = 0               # bytes, valid or not
        self.decoder = em4100.Decoder()
        self._opener = opener
        self._serial = None

    def __enter__(self):
        self._serial = self._opener(self.port)
        # Anything already buffered is from a card shown before we were asked.
        self._serial.reset_input_buffer()
        return self

    def __exit__(self, *exc_info):
        self._serial.close()
        self._serial = None

    def poll(self):
        """The cards heard since the last call. Waits POLL_SECONDS at most."""
        try:
            data = self._serial.read(max(1, self._serial.in_waiting))
        except OSError as exc:          # pyserial's own errors are OSErrors
            raise ReaderError("lost the serial port %s: %s" % (self.port, exc))
        self.received += len(data)
        return self.decoder.feed(data)
