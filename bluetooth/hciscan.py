"""Listen for Bluetooth LE advertisements straight from the controller.

A thin reader over a raw HCI socket, which the Python standard library can
open on its own: no bindings, no BlueZ, nothing to install. The controller is
told to scan, and every advertising report it hears comes back with the raw
advertising bytes, which `advertising.py` turns into something readable.

What this cannot do, and no amount of code will fix: the Pi's radio has no
monitor mode, so it hears **advertisements only**. Connections between other
devices are invisible to it. Advertising is the part that is broadcast to the
room, and that is the part this sees.

The byte-level parsing is kept apart from the socket work, so the awkward half
can be tested against captured events without a radio present.
"""

import os
import socket
import struct
import time

# --- HCI, from the Bluetooth Core spec, Host Controller Interface ----------
HCI_COMMAND_PKT = 0x01
HCI_EVENT_PKT = 0x04

SOL_HCI = 0
HCI_FILTER = 2

EVT_CMD_COMPLETE = 0x0E
EVT_CMD_STATUS = 0x0F
EVT_LE_META = 0x3E
SUBEVT_LE_ADVERTISING_REPORT = 0x02

OGF_INFO_PARAM = 0x04
OGF_LE_CTL = 0x08
OCF_SET_SCAN_PARAMETERS = 0x000B
OCF_SET_SCAN_ENABLE = 0x000C
OCF_READ_BD_ADDR = 0x0009

PASSIVE, ACTIVE = 0x00, 0x01

#: How the advertiser was transmitting, which says what it is willing to do.
EVENT_TYPES = {
    0x00: "connectable",
    0x01: "connectable (directed)",
    0x02: "scannable",
    0x03: "non-connectable",
    0x04: "scan response",
}

ADDRESS_TYPES = {0x00: "public", 0x01: "random",
                 0x02: "public (resolved)", 0x03: "random (resolved)"}


class ScanError(Exception):
    """A scan could not be started or did not finish.

    The base for both radios: the caller asked for a scan and did not get
    one, and which radio disappointed it is in the message.
    """


class HCIError(ScanError):
    """The controller refused, or the socket could not be opened."""


class Report:
    """One advertising report: who, how loud, and what they said."""

    __slots__ = ("address", "address_type", "event_type", "rssi", "data",
                 "channel")

    def __init__(self, address, address_type, event_type, rssi, data,
                 channel=None):
        self.address = address
        self.address_type = address_type
        self.event_type = event_type
        self.rssi = rssi
        self.data = data
        self.channel = channel

    @property
    def kind(self):
        return EVENT_TYPES.get(self.event_type, "0x%02x" % self.event_type)

    @property
    def addressing(self):
        return ADDRESS_TYPES.get(self.address_type,
                                 "0x%02x" % self.address_type)

    @property
    def is_scan_response(self):
        return self.event_type == 0x04

    def __repr__(self):
        return "Report(%s, %s, %ddBm, %d bytes)" % (
            self.address, self.kind, self.rssi, len(self.data))


def format_address(raw):
    """Six bytes, least significant first, as the usual colon-separated form."""
    return ":".join("%02X" % byte for byte in reversed(raw))


def opcode(ogf, ocf):
    return (ogf << 10) | ocf


def filter_bytes(events, packet_types=(HCI_EVENT_PKT,)):
    """Build the socket filter that says which events to let through.

    struct hci_filter is { u32 type_mask; u32 event_mask[2]; u16 opcode; },
    which pads to 16 bytes, and the kernel rejects anything shorter outright
    rather than filling in the rest - so the trailing padding is load-bearing
    and its absence costs an EINVAL with nothing to say why.

    Event bits are numbered across the two mask words, so event 0x3E lands in
    the second word at bit 30.
    """
    type_mask = 0
    for packet_type in packet_types:
        type_mask |= 1 << packet_type
    words = [0, 0]
    for event in events:
        bit = event & 63
        words[bit >> 5] |= 1 << (bit & 31)
    return struct.pack("<LLLH2x", type_mask, words[0], words[1], 0)


def parse_advertising_report(payload):
    """Decode an LE Advertising Report's payload into Reports.

    One event can carry several reports, so this returns a list. A truncated
    event yields what was complete rather than raising: the radio is a source
    of whatever happens to be in the air, and a scanner that fell over on a
    malformed packet would be stopped by the first misbehaving device nearby.
    """
    if not payload:
        return []
    reports = []
    count = payload[0]
    offset = 1
    for _ in range(count):
        if offset + 9 > len(payload):
            break
        event_type = payload[offset]
        address_type = payload[offset + 1]
        address = format_address(payload[offset + 2:offset + 8])
        data_length = payload[offset + 8]
        start = offset + 9
        if start + data_length + 1 > len(payload):
            break                     # +1 for the RSSI byte that follows
        data = bytes(payload[start:start + data_length])
        rssi = struct.unpack_from("b", payload, start + data_length)[0]
        reports.append(Report(address, address_type, event_type, rssi, data))
        offset = start + data_length + 1
    return reports


def parse_event(packet):
    """Pull (event code, parameters) out of an HCI event packet, or None."""
    if len(packet) < 3 or packet[0] != HCI_EVENT_PKT:
        return None
    code, length = packet[1], packet[2]
    return code, bytes(packet[3:3 + length])


def reports_from(packet):
    """Any advertising reports carried by one raw packet from the socket."""
    event = parse_event(packet)
    if event is None or event[0] != EVT_LE_META:
        return []
    params = event[1]
    if not params or params[0] != SUBEVT_LE_ADVERTISING_REPORT:
        return []
    return parse_advertising_report(params[1:])


def bd_addr_from_reply(packet):
    """The adapter's own address out of a Read BD_ADDR reply, or None.

    Command Complete carries the packet allowance and the opcode before the
    status, so the address starts at the fifth parameter byte.
    """
    event = parse_event(packet)
    if event is None or event[0] != EVT_CMD_COMPLETE:
        return None
    params = event[1]
    if len(params) < 10 or params[3] != 0x00:
        return None
    return format_address(params[4:10])


def command_status(packet):
    """The status byte of a Command Complete/Status event, or None.

    Worth checking rather than assuming: a refused scan command produces no
    advertisements at all, which looks exactly like an empty room.
    """
    event = parse_event(packet)
    if event is None:
        return None
    code, params = event
    if code == EVT_CMD_COMPLETE and len(params) >= 4:
        return params[3]
    if code == EVT_CMD_STATUS and len(params) >= 1:
        return params[0]
    return None


class Scanner:
    """A scan in progress on one adapter."""

    def __init__(self, device=0, active=False, interval=0x0010,
                 window=0x0010):
        self.device = device
        self.active = active
        self.interval = interval
        self.window = window
        self._socket = None

    # -- setup ---------------------------------------------------------------
    def __enter__(self):
        try:
            self._socket = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_RAW,
                                         socket.BTPROTO_HCI)
        except (AttributeError, OSError) as exc:
            raise HCIError("cannot open a raw HCI socket: %s" % exc)
        try:
            self._socket.bind((self.device,))
        except OSError as exc:
            self._socket.close()
            self._socket = None
            if getattr(exc, "errno", None) == 1:          # EPERM
                raise HCIError("a raw HCI socket needs root: run with sudo")
            raise HCIError("cannot bind hci%d: %s" % (self.device, exc))
        self._filter_events()
        self._set_scan_parameters()
        self._set_scan_enable(True)
        return self

    def __exit__(self, *exc):
        if self._socket is None:
            return
        try:
            self._set_scan_enable(False)
        except Exception:
            pass                       # going away anyway; do not mask the exit
        self._socket.close()
        self._socket = None

    def _filter_events(self):
        # Let through the events a scan produces, plus the replies to our own
        # commands so a refusal can be reported rather than looking like
        # silence.
        self._socket.setsockopt(SOL_HCI, HCI_FILTER, filter_bytes(
            (EVT_CMD_COMPLETE, EVT_CMD_STATUS, EVT_LE_META)))

    def _command(self, ocf, params, ogf=OGF_LE_CTL):
        code = opcode(ogf, ocf)
        packet = struct.pack("<BHB", HCI_COMMAND_PKT, code, len(params))
        self._socket.send(packet + params)
        # Wait briefly for the controller's answer; an unanswered command is
        # not fatal here, but a refused one is worth saying out loud.
        self._socket.settimeout(2.0)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            try:
                status = command_status(self._socket.recv(260))
            except socket.timeout:
                return
            if status is None:
                continue
            if status != 0:
                raise HCIError("the controller refused the scan command "
                               "(status 0x%02x); another scan may already be "
                               "running - try: sudo hciconfig hci0 noscan" % status)
            return

    def _set_scan_parameters(self):
        self._command(OCF_SET_SCAN_PARAMETERS, struct.pack(
            "<BHHBB", ACTIVE if self.active else PASSIVE,
            self.interval, self.window, 0x00, 0x00))

    def _set_scan_enable(self, enable, filter_duplicates=False):
        self._command(OCF_SET_SCAN_ENABLE,
                      struct.pack("<BB", 1 if enable else 0,
                                  1 if filter_duplicates else 0))

    # -- listening -----------------------------------------------------------
    def listen(self, seconds):
        """Yield Reports for this long. Stops cleanly when the time is up."""
        if self._socket is None:
            raise HCIError("the scanner is not open")
        end = time.monotonic() + seconds
        while True:
            remaining = end - time.monotonic()
            if remaining <= 0:
                return
            self._socket.settimeout(min(remaining, 1.0))
            try:
                packet = self._socket.recv(512)
            except socket.timeout:
                continue
            except OSError as exc:
                raise HCIError("the HCI socket failed: %s" % exc)
            for report in reports_from(packet):
                yield report


def read_bd_addr(device=0, timeout=2.0):
    """Ask the controller for its own address.

    sysfs does not expose it on every kernel - on this Pi there is no
    address file at all - so asking the controller is the way that does not
    depend on which files happen to exist.
    """
    try:
        sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_RAW,
                             socket.BTPROTO_HCI)
    except (AttributeError, OSError) as exc:
        raise HCIError("cannot open a raw HCI socket: %s" % exc)
    try:
        try:
            sock.bind((device,))
        except OSError as exc:
            if getattr(exc, "errno", None) == 1:
                raise HCIError("reading the adapter address needs root")
            raise HCIError("cannot bind hci%d: %s" % (device, exc))
        sock.setsockopt(SOL_HCI, HCI_FILTER, filter_bytes((EVT_CMD_COMPLETE,)))
        code = opcode(OGF_INFO_PARAM, OCF_READ_BD_ADDR)
        sock.send(struct.pack("<BHB", HCI_COMMAND_PKT, code, 0))
        sock.settimeout(timeout)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                address = bd_addr_from_reply(sock.recv(260))
            except socket.timeout:
                break
            if address:
                return address
        raise HCIError("the controller did not answer Read BD_ADDR")
    finally:
        sock.close()


def adapter_present(device=0):
    """True if the adapter exists at all, without opening a raw socket."""
    return os.path.isdir("/sys/class/bluetooth/hci%d" % device)
