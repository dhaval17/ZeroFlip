"""Send HID keyboard reports over Bluetooth, through a bridge board.

The USB gadget in `hid.py` types into whatever the Pi is cabled to. This does
the same job without the cable: an nRF52840 board on the end of a serial link
advertises itself as a Bluetooth keyboard, and relays the reports we hand it to
whichever machine it is paired with.

Nothing above the transport changes. `duckyscript.py` already compiles a
payload into `("tap", modifier, [usage, ...])` events that say nothing about
*how* they travel, and `hid.build_report()` already turns those into the 8-byte
boot-keyboard report the USB gadget writes. The same bytes go over the wire
here, so every payload, keymap, target profile and preset works unchanged.

`BLEKeyboard` deliberately mirrors `hid.HIDKeyboard` — same constructor shape,
same context manager, same `tap()` and `read_leds()` — so the player picks a
transport and is otherwise none the wiser.

Wire protocol, host -> bridge, one line each:

    R <16 hex chars>    send this 8-byte HID report
    P                   ping; the bridge answers READY or LINK down

and bridge -> host:

    READY               bridge is up and a host is paired and connected
    LINK up|down        the Bluetooth link came up or went away
    LED <2 hex>         the paired host changed the keyboard LEDs
    ERR <text>          something went wrong with the last line

The framing is text so a session can be watched with a terminal, and so the
encoding is testable without a board attached.
"""
import re
import time

from hid import REPORT_LEN, build_report
from transport import TransportError

#: The bridge speaks at this rate over USB CDC.
BAUDRATE = 115200

#: Serial port the bridge presents. CircuitPython exposes a second CDC
#: interface for data when boot.py enables it; the first stays the REPL.
DEFAULT_PORT = "/dev/ttyACM1"

#: How often to re-ask the bridge whether a host is connected, while waiting.
PING_INTERVAL = 1.0

#: How long the bridge may take to confirm a key press before it is given up on.
SYNC_TIMEOUT = 3.0

#: Seconds to hold between one report reaching the radio and the next.
#:
#: Windows discarded reports that arrived inside the same connection event. A
#: press and its release 5 ms apart, on a link negotiated to 30 ms, rode in one
#: event, and whole runs of characters went missing - 15 of 450 across five
#: runs, in bursts averaging two characters, capitals worst of all. One arrived
#: with the shift lost and the letter kept ("Pi" as "pi"), which is a report
#: read for its key but not its modifier. Linux took the same traffic over the
#: same firmware without losing a character, so this is the host, not the radio.
#:
#: Fallback only, for when the interval cannot be measured. The gap is
#: normally worked out from `bridgectl.py interval`, because a fixed figure is
#: not safe: the same Windows laptop measured 9-10 ms between connection
#: events one hour and 28 ms the next, so any constant is comfortable at some
#: times and too short at others.
DEFAULT_REPORT_GAP = 0.035

#: How much of the measured interval to leave between reports. Two, so a
#: report still has an event to itself if the interval drifts up a little
#: before the next measurement.
GAP_SAFETY = 2.0

#: Never go below this, however fast the link measures.
MIN_REPORT_GAP = 0.015

#: Re-measure the link after this many reports, when the gap came from a
#: measurement. The interval drifts while a payload is playing - it was seen
#: to go from 9 ms to 58 ms over one session - so a long payload can start on
#: a gap that is no longer long enough by the time it finishes. Set high
#: enough that an ordinary payload measures once and pays nothing extra.
REMEASURE_AFTER = 400

#: How long to wait for the bridge's PACE line. The burst is 60 reports, so on
#: a slow link it is not quick.
PACE_TIMEOUT = 25.0


class BLEError(TransportError):
    """The bridge is missing, silent, or not paired with anything."""


# --- wire format (pure, so it tests without a board) -----------------------

def encode_report(report):
    """Frame an 8-byte HID report as a line for the bridge."""
    if len(report) != REPORT_LEN:
        raise ValueError("a HID report is %d bytes, got %d"
                         % (REPORT_LEN, len(report)))
    return "R " + report.hex().upper() + "\n"


def parse_pace(line):
    """Pull the numbers out of a PACE line, or None if there was no link.

    `wait_ms` is the connection interval: the time a report waits when the
    radio's queue is full. `median_ms` is what a report costs when it is not,
    which is far smaller and must not be mistaken for the interval.
    """
    found = dict(re.findall(r"(\w+)_us=(\d+)", line or ""))
    if "wait" not in found:
        return None
    return {"wait_ms": int(found["wait"]) / 1000.0,
            "median_ms": int(found.get("med", 0)) / 1000.0}


def parse_status(line):
    """Decode one bridge -> host line into (kind, value).

    kind is "ready", "link", "led", "err" or None for anything unrecognised,
    which is ignored rather than treated as an error: the bridge also prints
    CircuitPython tracebacks and boot banners down the same pipe.
    """
    line = (line or "").strip()
    if not line:
        return None, None
    head, _, rest = line.partition(" ")
    head = head.upper()
    if head == "READY":
        return "ready", None
    if head == "LINK":
        return "link", rest.strip().lower() == "up"
    if head == "LED":
        try:
            return "led", int(rest.strip(), 16) & 0xFF
        except ValueError:
            return None, None
    if head == "ERR":
        return "err", rest.strip()
    return None, None


# --- the transport ---------------------------------------------------------

class BLEKeyboard:
    """A Bluetooth keyboard, driven through a serial bridge board.

    Mirrors `hid.HIDKeyboard`. `press_delay` plays the same role: how long a
    key is held, and how long to wait after releasing it.
    """

    def __init__(self, port=DEFAULT_PORT, baudrate=BAUDRATE, press_delay=0.005,
                 connect_timeout=10.0, report_gap=None):
        self.port = port
        self.baudrate = baudrate
        self.press_delay = press_delay
        self.report_gap = report_gap
        self.measured_interval_ms = None
        self._measured_the_gap = False
        self._since_measured = 0
        self._last_report = 0.0
        self.connect_timeout = connect_timeout
        self._serial = None
        self._leds = None
        self._error = None
        self.linked = False

    # -- lifecycle --
    def __enter__(self):
        try:
            import serial  # pyserial; also used by the planned RFID reader
        except ImportError:
            raise BLEError(
                "pyserial is needed to talk to the Bluetooth bridge "
                "(sudo apt install python3-serial)")
        try:
            self._serial = serial.Serial(self.port, self.baudrate, timeout=0.2)
        except Exception as exc:
            raise BLEError("cannot open the bridge at %s: %s" % (self.port, exc))
        self._wait_for_link()
        if self.report_gap is None:
            self.report_gap = self._gap_from_the_link()
            self._measured_the_gap = True
        return self

    def __exit__(self, *exc):
        if self._serial is not None:
            try:
                self._serial.write(encode_report(build_report()).encode())
                self._serial.flush()
            except Exception:
                pass
            self._serial.close()
            self._serial = None

    def _wait_for_link(self):
        """Block until the bridge says a host is paired and connected.

        Asks repeatedly rather than once. A single ping is not enough: its
        reply can be missed while the board is busy, and the bridge only
        announces LINK up on the *transition*, so a host that was already
        connected before we opened the port would never announce itself and
        the wait would time out against a perfectly working link.
        """
        deadline = time.monotonic() + self.connect_timeout
        next_ping = 0.0
        last_error = None
        while time.monotonic() < deadline:
            now = time.monotonic()
            if now >= next_ping:
                try:
                    self._serial.write(b"P\n")
                    self._serial.flush()
                except Exception as exc:
                    raise BLEError("cannot talk to the bridge: %s" % exc)
                next_ping = now + PING_INTERVAL
            kind, value = parse_status(
                self._serial.readline().decode("utf-8", "replace"))
            if kind == "ready" or (kind == "link" and value):
                self.linked = True
                return
            if kind == "err":
                # Not fatal on its own: the bridge reports a failed advertise
                # or a glitch in its loop down this same pipe, and neither
                # means a host will not turn up. Keep the last one for the
                # timeout message, where it is the useful clue.
                last_error = value
        detail = ""
        if last_error:
            detail = " The bridge last reported: %s." % last_error
        raise BLEError(
            "the bridge did not report a Bluetooth connection within %gs.%s\n"
            "Pair the target with the ZeroFlip keyboard first. If it is already "
            "paired, the board may have stopped running its firmware - use "
            "BadBLE > Restart the bridge." % (self.connect_timeout, detail))

    # -- the same surface as hid.HIDKeyboard --
    def tap(self, modifier=0, keys=()):
        """Press the modifier + keys, then release everything.

        A modifier goes out in a report of its own first, which is what a
        keyboard under a human hand does: nobody presses shift and a letter in
        the same instant, so a host always sees the modifier settle before the
        key arrives. Sending both at once is legal and the cable transport has
        always done it, but over Bluetooth a host was seen to take the key from
        such a report and not the modifier, typing "This" as "this". Measured
        at one capital in 135, about one payload in fifteen.
        """
        if modifier and keys:
            self._send(build_report(modifier))
        self._send(build_report(modifier, keys))
        time.sleep(self.press_delay)
        self._send(build_report())
        self._sync()
        time.sleep(self.press_delay)

    def read_leds(self, timeout=0.0):
        """Newest keyboard LED byte the paired host has sent, or None.

        Over Bluetooth the host reports lock state through the HID output
        report exactly as it does over USB; the bridge forwards it as a LED
        line. None means it has not told us, so Caps Lock state is unknown —
        the same answer `hid.HIDKeyboard` gives in that case.
        """
        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            self._drain()
            if self._leds is not None or time.monotonic() >= deadline:
                break
            time.sleep(0.01)
        leds, self._leds = self._leds, None
        return leds

    # -- plumbing --
    def _gap_from_the_link(self):
        """Work the report gap out from the live connection interval.

        A fixed gap cannot be right: this laptop measured 9-10 ms between
        connection events one hour and 28 ms the next, so a constant is
        comfortable at some times and too short at others, and too short is
        what loses characters. Asking the bridge costs one burst of all-zero
        reports and types nothing.

        Falls back to DEFAULT_REPORT_GAP rather than failing: a payload typed
        with a guessed gap beats no payload at all.
        """
        self._serial.write(b"I\n")
        self._serial.flush()
        deadline = time.monotonic() + PACE_TIMEOUT
        while time.monotonic() < deadline:
            raw = self._serial.readline()
            if not raw:
                continue
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("PACE"):
                self._take(raw)             # LINK or LED lines still count
                continue
            measured = parse_pace(line)
            if measured is None:            # "PACE not connected"
                break
            self.measured_interval_ms = measured["wait_ms"]
            return max(measured["wait_ms"] / 1000.0 * GAP_SAFETY,
                       MIN_REPORT_GAP)
        return DEFAULT_REPORT_GAP

    def _remeasure_if_due(self):
        """Take the interval again part-way through a long payload.

        Only when the gap came from a measurement: a gap the caller chose is
        theirs to keep.
        """
        if not self._measured_the_gap:
            return
        self._since_measured += 1
        if self._since_measured < REMEASURE_AFTER:
            return
        self._since_measured = 0
        self.report_gap = self._gap_from_the_link()

    def _pace(self):
        """Hold off until this report can have a connection event to itself.

        See DEFAULT_REPORT_GAP: reports crowded into one event were dropped by
        the host, silently and in runs.
        """
        if not self.report_gap:
            return
        due = self._last_report + self.report_gap
        remaining = due - time.monotonic()
        if remaining > 0:
            time.sleep(remaining)

    def _send(self, report):
        if self._serial is None:
            raise BLEError("the bridge is not open")
        self._remeasure_if_due()
        self._pace()
        self._last_report = time.monotonic()
        self._serial.write(encode_report(report).encode())
        self._serial.flush()
        self._drain()
        self._raise_error()

    def _raise_error(self):
        # A report the bridge could not deliver must not pass for a keystroke.
        # Without this the player typed a whole payload into a bridge that was
        # rejecting every single report, and still reported "completed": the
        # ERR lines came back down this pipe and were quietly discarded.
        if self._error is not None:
            error, self._error = self._error, None
            raise BLEError("the bridge rejected a report: %s" % error)

    def _sync(self):
        """Wait until the bridge has dealt with everything sent so far.

        It takes commands in order, so its answer to a ping means the reports
        before it are done. Without this the port was closed on a queue the
        radio had not caught up with, and the end of the payload was lost.
        """
        self._serial.write(b"P\n")
        self._serial.flush()
        deadline = time.monotonic() + SYNC_TIMEOUT
        kind = None
        while kind != "ready":
            if time.monotonic() >= deadline:
                raise BLEError("the bridge stopped answering part-way through")
            kind = self._take(self._serial.readline())
            if kind == "link" and not self.linked:
                raise BLEError("the target disconnected part-way through")
        self._raise_error()

    def _take(self, raw):
        """Act on one line from the bridge, and return its kind."""
        kind, value = parse_status(raw.decode("utf-8", "replace"))
        if kind == "led":
            self._leds = value
        elif kind == "link":
            self.linked = value
        elif kind == "err":
            self._error = value
        return kind

    def _drain(self):
        """Read whatever the bridge has said, without blocking on it."""
        if self._serial is None:
            return
        while self._serial.in_waiting:
            self._take(self._serial.readline())
