"""Scan with an nRF52840 board running Nordic's nRF Sniffer firmware.

This is the third radio. The Pi's own and the nice!nano bridge both ask a
Bluetooth stack "what did you see?"; this one is a bare receiver sitting on
the advertising channels, handing over every packet it demodulates. It gives
back the same `Report` objects as the other two, so one decoder serves all
three and a scan looks the same whichever did the listening.

What it can do that the others cannot:

  * Hear all three advertising channels, and say which one a packet arrived
    on, rather than reporting one merged stream.
  * Show the scan requests and replies other devices exchange. A name that
    only ever appears in a scan response can turn up without this Pi
    transmitting anything.
  * Report packets that failed their checksum, instead of dropping them
    silently. A high failure rate is a weak or crowded channel, and worth
    knowing when a device seems to come and go.

What it cannot do: transmit. There is no stack on the board, so it cannot
scan actively, connect, or be a keyboard. Flashing this firmware replaces
CircuitPython, so the same board cannot be BadBLE's bridge until it is
flashed back.

The link is a serial port carrying SLIP-framed packets, and the two
directions do not use the same header. What the board sends is:

    AB <payload length, 2 bytes LE> <protocol version> <counter, 2 bytes LE>
       <packet id> <payload...> BC

What the host sends keeps the older shape, a header length where the board
puts the low half of its payload length:

    AB <6> <payload length, 1 byte> <1> <counter, 2 bytes LE>
       <packet id> <payload...> BC

Both have the packet id at offset 5, which is the trap: send the board's
header back at it and simple commands still work, while anything carrying a
payload is read with a length of zero and quietly does nothing useful. In
both directions AB, BC and CD are escaped as CD AC, CD BD and CD CE. An advertising event
(packet id 0x02) carries ten bytes of metadata - its own length, flags,
channel, signal strength, an event counter and a timestamp - and then the
link-layer packet itself.

The layout of that packet was confirmed against a board running firmware
that reports protocol version 3: access address, the two-byte PDU header,
one byte this firmware leaves before the PDU's payload, the payload, and a
three-byte checksum. Of 402 advertising packets received, every one parsed
exactly with that byte and none without it. Nordic's published description
does not mention it, so `tests/test_snifferscan.py` pins the shape down with
frames built by hand - captures of the air belong to whoever was in it.
"""

import time

import connection
from hciscan import Report, ScanError, format_address

#: The board presents one serial port. CircuitPython offers two, which is why
#: the bridge board is at ttyACM1 and this one is not.
DEFAULT_PORT = "/dev/ttyACM0"

#: Nominal only - the link is USB, which carries bytes at its own speed.
BAUDRATE = 1000000

#: How long to wait after opening the serial port so USB CDC settles before
#: a command that matters (especially REQ_FOLLOW) is written.
OPEN_SETTLE_SECONDS = 1.5

#: How long to discard frames right after sending REQ_FOLLOW. The dongle
#: streams scan packets continuously and reset_input_buffer() only clears
#: what the host has already read, leaving stale frames in the USB TX pipe.
FOLLOW_DRAIN_SECONDS = 1.0

# SLIP framing.
SLIP_START, SLIP_END, SLIP_ESC = 0xAB, 0xBC, 0xCD

# Packet ids, from Nordic's UART protocol.
REQ_FOLLOW = 0x00
EVENT_ADVERTISING = 0x02
EVENT_CONNECT = 0x05
EVENT_DATA = 0x06
REQ_SCAN_CONT = 0x07
EVENT_DISCONNECT = 0x09
PING_REQ = 0x0D
PING_RESP = 0x0E
GO_IDLE = 0xFE

#: The version the board reports in what it sends.
PROTOCOL_VERSION = 3

#: The version a command carries, which is not the same thing: the host side
#: of this protocol never moved past version 1.
COMMAND_VERSION = 1

#: Length of payload (2) + version (1) + counter (2) + packet id (1).
HEADER_LENGTH = 6

#: Smallest metadata block an advertising event can carry.
METADATA_LENGTH = 10

#: Bit 0 of the flags byte: the packet's checksum was right.
FLAG_CRC_OK = 0x01

#: The rest of the flags, on a packet from inside a connection.
FLAG_FROM_CENTRAL = 0x02      # clear: peripheral -> central
FLAG_ENCRYPTED = 0x04
FLAG_MIC_OK = 0x08

#: Where a PDU's payload starts inside the link-layer packet: four bytes of
#: access address, two of header, and the byte this firmware leaves spare.
PAYLOAD_OFFSET = 7

#: REQ_SCAN_CONT carries one flags byte: look for scan responses, for
#: auxiliary pointers, and listen on the coded PHY. All off is the plain
#: scan, and the one this module wants.
SCAN_FIND_SCAN_RESPONSES = 0x01
SCAN_FIND_AUXILIARY = 0x02
SCAN_CODED_PHY = 0x04
SCAN_PAYLOAD = b"\x00"

#: REQ_FOLLOW takes eight bytes: the address **as it is written**, most
#: significant byte first - the opposite of the order it travels in over the
#: air - then whether that address is random, then flags. Leave the address
#: type out and the board accepts the command, filters after a fashion, and
#: never follows anything into a connection.
FOLLOW_ADVERTISEMENTS_ONLY = 0x01
FOLLOW_ONLY_LEGACY = 0x02
FOLLOW_CODED_PHY = 0x04
FOLLOW_INTO_CONNECTIONS = 0x00

#: Bit 6 of the first PDU header byte: TxAdd (advertiser or initiator address
#: is random). Bit 7 is RxAdd (target/advertiser address in SCAN_REQ/CONNECT_IND).
PDU_RANDOM_ADDRESS = 0x40
PDU_RANDOM_RX_ADDRESS = 0x80

PUBLIC, RANDOM = 0x00, 0x01

#: Advertising PDUs handled specifically while following a device.
PDU_SCAN_REQ = 0x03
PDU_CONNECT_IND = 0x05

#: Link-layer PDU type -> the event type `hciscan.Report` names.
#: The ones left out carry no advertising data of their own: SCAN_REQ (0x03)
#: and CONNECT_IND (0x05) name two devices instead of describing one, and
#: ADV_EXT_IND (0x07) puts its payload somewhere else entirely.
PDU_EVENT_TYPES = {
    0x00: 0x00,          # ADV_IND          -> connectable undirected
    0x01: 0x01,          # ADV_DIRECT_IND   -> connectable directed
    0x02: 0x03,          # ADV_NONCONN_IND  -> non-connectable
    0x04: 0x04,          # SCAN_RSP         -> scan response
    0x06: 0x02,          # ADV_SCAN_IND     -> scannable undirected
}

#: Where the advertising channels are, so a report can say 37, 38 or 39.
ADVERTISING_CHANNELS = (37, 38, 39)


class SnifferError(ScanError):
    """The board is missing, or did not send anything we could read."""


def slip_encode(data):
    """Wrap bytes in a SLIP frame, escaping the three reserved bytes."""
    out = bytearray([SLIP_START])
    for byte in data:
        if byte in (SLIP_START, SLIP_END, SLIP_ESC):
            out += bytes((SLIP_ESC, byte + 1))
        else:
            out.append(byte)
    out.append(SLIP_END)
    return bytes(out)


def command(packet_id, payload=b"", counter=0):
    """One command, framed and ready to write.

    Note the header: a fixed 6 for its own length, then a single byte of
    payload length, then version 1. This is not the header the board sends
    back, and getting it wrong costs a payload rather than an error.
    """
    payload = bytes(payload)
    if len(payload) > 0xFF:
        raise ValueError("a command carries at most 255 bytes")
    head = (bytes((HEADER_LENGTH, len(payload), COMMAND_VERSION))
            + (counter & 0xFFFF).to_bytes(2, "little")
            + bytes((packet_id,)))
    return slip_encode(head + payload)


class FrameReader:
    """Bytes in, whole frames out.

    The serial link hands over whatever has arrived, which splits and joins
    frames arbitrarily, so the de-framing is kept here where it can be tested
    a byte at a time without a board.
    """

    def __init__(self):
        self._buffer = bytearray()
        self._escaped = False
        self._started = False

    def feed(self, chunk):
        """Yield each complete frame in `chunk`, de-escaped."""
        for byte in chunk:
            if self._escaped:
                self._buffer.append((byte - 1) & 0xFF)
                self._escaped = False
            elif byte == SLIP_START:
                self._buffer = bytearray()
                self._started = True
            elif not self._started:
                continue                      # noise before the first frame
            elif byte == SLIP_END:
                self._started = False
                yield bytes(self._buffer)
                self._buffer = bytearray()
            elif byte == SLIP_ESC:
                self._escaped = True
            else:
                self._buffer.append(byte)

    def reset(self):
        self._buffer = bytearray()
        self._escaped = False
        self._started = False


class Frame:
    """One UART packet from the board."""

    __slots__ = ("packet_id", "version", "counter", "payload")

    def __init__(self, packet_id, version, counter, payload):
        self.packet_id = packet_id
        self.version = version
        self.counter = counter
        self.payload = payload

    def __repr__(self):
        return "Frame(id=%#04x, v%d, #%d, %d bytes)" % (
            self.packet_id, self.version, self.counter, len(self.payload))


def parse_frame(frame):
    """A de-escaped frame into a `Frame`, or None if it does not add up.

    The length field is checked against what actually arrived, so a frame cut
    short by a lost byte is dropped rather than decoded into nonsense.
    """
    if len(frame) < HEADER_LENGTH:
        return None
    declared = int.from_bytes(frame[:2], "little")
    payload = frame[HEADER_LENGTH:]
    if declared != len(payload):
        return None
    return Frame(frame[5], frame[2],
                 int.from_bytes(frame[3:5], "little"), payload)


def parse_command(frame):
    """A de-escaped command frame into a `Frame`, or None.

    The mirror of `parse_frame` for the host's own header. Nothing in the
    running module needs it - the board never sends this shape - but it lets
    a command be checked byte for byte without a board attached, which is
    the only way the two headers stay told apart.
    """
    if len(frame) < HEADER_LENGTH or frame[0] != HEADER_LENGTH:
        return None
    payload = frame[HEADER_LENGTH:]
    if frame[1] != len(payload):
        return None
    return Frame(frame[5], frame[2],
                 int.from_bytes(frame[3:5], "little"), payload)


class Event:
    """An advertising event: the radio's view, and the packet it carried."""

    __slots__ = ("flags", "channel", "rssi", "packet")

    def __init__(self, flags, channel, rssi, packet):
        self.flags = flags
        self.channel = channel
        self.rssi = rssi
        self.packet = packet

    @property
    def crc_ok(self):
        return bool(self.flags & FLAG_CRC_OK)

    # The flags below mean nothing on an advertising event, where those bits
    # carry the PHY and the kind of auxiliary packet instead.

    @property
    def from_central(self):
        """What the published description says about this packet's direction.

        **Not to be believed on its own.** Nordic's description puts the
        direction in bit 1, but in every connection captured here that bit
        was set on every packet - on empty keep-alives, which both ends
        send, as much as on anything else. So it does not distinguish the
        two directions on this firmware, and nothing in ZeroFlip reports a
        direction. Kept, documented, and unused, because the alternative is
        printing an arrow that is wrong half the time.
        """
        return bool(self.flags & FLAG_FROM_CENTRAL)

    @property
    def encrypted(self):
        return bool(self.flags & FLAG_ENCRYPTED)

    @property
    def mic_ok(self):
        return bool(self.flags & FLAG_MIC_OK)


def parse_event(payload):
    """The payload of an advertising event, or None if it is unusable.

    The metadata block gives its own length, so a longer one in a later
    firmware shifts the packet rather than corrupting it.
    """
    if len(payload) < METADATA_LENGTH:
        return None
    length = payload[0]
    if length < METADATA_LENGTH or len(payload) <= length:
        return None
    return Event(payload[1], payload[2], -payload[3], payload[length:])


def address_bytes(address):
    """"AA:BB:CC:DD:EE:FF" into the six bytes REQ_FOLLOW wants.

    Written order, which is what the board expects and what a person types,
    so nothing is reversed on the way.
    """
    cleaned = address.replace(":", "").replace("-", "").strip()
    if len(cleaned) != 12:
        raise ValueError("not a Bluetooth address: %r" % address)
    return bytes.fromhex(cleaned)


def follow_command(address, random_address=False, only_advertisements=False,
                   counter=0):
    """The command that puts the board on one device.

    `random_address` has to match how the device advertises. Get it wrong and
    there is no complaint, just a board that never finds anything.
    """
    flag = (FOLLOW_ADVERTISEMENTS_ONLY if only_advertisements
            else FOLLOW_INTO_CONNECTIONS)
    return command(REQ_FOLLOW,
                   address_bytes(address)
                   + bytes((RANDOM if random_address else PUBLIC, flag)),
                   counter)


def pdu_from_packet(packet):
    """A connection packet into a `connection.PDU`, or None.

    Same shape as an advertising packet - access address, two header bytes,
    the firmware's spare byte, then the payload - but the header means
    something else entirely.
    """
    if len(packet) < PAYLOAD_OFFSET:
        return None
    length = packet[5]
    return connection.parse_header(packet[4], length,
                                   packet[PAYLOAD_OFFSET:PAYLOAD_OFFSET + length])


def report_from_packet(packet, rssi, channel=None):
    """A link-layer advertising packet into a `Report`, or None.

    None covers the packets a listing cannot use: one that is too short, a
    PDU type that describes two devices rather than one, and a length field
    that does not match the bytes behind it.
    """
    if len(packet) < 7:
        return None
    header = packet[4]
    length = packet[5]
    event_type = PDU_EVENT_TYPES.get(header & 0x0F)
    if event_type is None or length < 6:
        return None
    body = packet[7:7 + length]
    if len(body) != length:
        return None
    return Report(format_address(body[:6]),
                  RANDOM if header & PDU_RANDOM_ADDRESS else PUBLIC,
                  event_type, rssi, bytes(body[6:]), channel=channel)


class ConnectInd:
    """Decoded link-layer CONNECT_IND parameters for a new LE connection."""

    __slots__ = (
        "initiator", "initiator_random", "advertiser", "advertiser_random",
        "access_address", "crc_init", "win_size_ms", "win_offset_ms",
        "interval_ms", "latency", "timeout_ms", "channel_map",
        "active_channels", "hop", "sca",
    )

    def __init__(self, initiator, initiator_random, advertiser,
                 advertiser_random, access_address, crc_init, win_size_ms,
                 win_offset_ms, interval_ms, latency, timeout_ms, channel_map,
                 active_channels, hop, sca):
        self.initiator = initiator
        self.initiator_random = initiator_random
        self.advertiser = advertiser
        self.advertiser_random = advertiser_random
        self.access_address = access_address
        self.crc_init = crc_init
        self.win_size_ms = win_size_ms
        self.win_offset_ms = win_offset_ms
        self.interval_ms = interval_ms
        self.latency = latency
        self.timeout_ms = timeout_ms
        self.channel_map = channel_map
        self.active_channels = active_channels
        self.hop = hop
        self.sca = sca


def parse_connect_ind(packet):
    """Parse a CONNECT_IND link-layer packet, or return None if unusable.

    Layout inside the sniffer's packet (with the spare byte at offset 6):
    AA(4), header(2), spare(1), InitA(6), AdvA(6), LLData(22).
    """
    if len(packet) < PAYLOAD_OFFSET + 34:
        return None
    header = packet[4]
    if (header & 0x0F) != PDU_CONNECT_IND or packet[5] < 34:
        return None
    base = PAYLOAD_OFFSET
    init_a = format_address(packet[base:base + 6])
    adv_a = format_address(packet[base + 6:base + 12])
    access_address = int.from_bytes(packet[base + 12:base + 16], "little")
    crc_init = int.from_bytes(packet[base + 16:base + 19], "little")
    win_size = packet[base + 19] * 1.25
    win_offset = int.from_bytes(packet[base + 20:base + 22], "little") * 1.25
    interval = int.from_bytes(packet[base + 22:base + 24], "little") * 1.25
    latency = int.from_bytes(packet[base + 24:base + 26], "little")
    timeout = int.from_bytes(packet[base + 26:base + 28], "little") * 10
    chm = bytes(packet[base + 28:base + 33])
    active_ch = bin(int.from_bytes(chm, "little") & ((1 << 37) - 1)).count("1")
    hop_sca = packet[base + 33]
    return ConnectInd(
        initiator=init_a,
        initiator_random=bool(header & PDU_RANDOM_ADDRESS),
        advertiser=adv_a,
        advertiser_random=bool(header & PDU_RANDOM_RX_ADDRESS),
        access_address=access_address,
        crc_init=crc_init,
        win_size_ms=win_size,
        win_offset_ms=win_offset,
        interval_ms=interval,
        latency=latency,
        timeout_ms=timeout,
        channel_map=chm,
        active_channels=active_ch,
        hop=hop_sca & 0x1F,
        sca=(hop_sca >> 5) & 0x07,
    )


def parse_scan_request(packet):
    """Return (scanner_addr, target_addr) for a SCAN_REQ packet, or None."""
    if len(packet) < PAYLOAD_OFFSET + 12:
        return None
    if (packet[4] & 0x0F) != PDU_SCAN_REQ or packet[5] < 12:
        return None
    return (format_address(packet[PAYLOAD_OFFSET:PAYLOAD_OFFSET + 6]),
            format_address(packet[PAYLOAD_OFFSET + 6:PAYLOAD_OFFSET + 12]))


class Advert:
    """The followed device advertising, before or between connections."""
    __slots__ = ("report", "event")

    def __init__(self, report, event=None):
        self.report = report
        self.event = event


class ScanRequest:
    """Another radio sent a SCAN_REQ to the followed device."""
    __slots__ = ("event", "scanner", "target")

    def __init__(self, event, scanner, target):
        self.event = event
        self.scanner = scanner
        self.target = target


class Connected:
    """Someone connected to the device being followed."""
    __slots__ = ("raw", "event", "info")

    def __init__(self, raw, event=None, info=None):
        self.raw = raw
        self.event = event
        self.info = info


class Traffic:
    """One packet from inside the connection."""
    __slots__ = ("event", "pdu")

    def __init__(self, event, pdu):
        self.event = event
        self.pdu = pdu


class Disconnected:
    """The connection ended."""
    __slots__ = ("raw",)

    def __init__(self, raw):
        self.raw = raw


class SnifferScanner:
    """A scan running on the sniffer board, read over its serial link."""

    def __init__(self, port=DEFAULT_PORT, active=False, baudrate=BAUDRATE,
                 settle=OPEN_SETTLE_SECONDS, follow_drain=FOLLOW_DRAIN_SECONDS):
        self.port = port
        #: Accepted so every radio takes the same arguments, and ignored:
        #: this board cannot transmit. `cannot_transmit` says so out loud.
        self.active = active
        self.baudrate = baudrate
        self.settle = settle
        self.follow_drain = follow_drain
        self.heard = None            # advertising packets with a good checksum
        self.lost = 0                # ... and those that failed it
        self.strays = 0              # reported while following, but not the target
        self.channels = {}           # how many arrived on each channel
        self.adv_channels = {}       # advertising channels (37-39) while following
        self.data_channels = {}      # hopped data channels (0-36) while following
        self.scanners = {}           # SCAN_REQ sender -> {channel: count}
        self._serial = None
        self._counter = 0
        self._frames = FrameReader()

    cannot_transmit = True

    def __enter__(self):
        if not self.port:
            # pyserial takes None as "decide later" and hands back a port
            # that is not open, so the complaint surfaces much later and
            # somewhere misleading. Refuse it here instead.
            raise SnifferError("no serial port given for the sniffer board")
        try:
            import serial
        except ImportError:
            raise SnifferError("pyserial is needed to talk to the board "
                               "(sudo apt install python3-serial)")
        try:
            # Exclusive: two readers on one serial port silently steal
            # bytes from each other, so both captures come out corrupt with
            # nothing to say why. Better that the second one cannot open it.
            self._serial = serial.Serial(self.port, self.baudrate, timeout=0.2,
                                         exclusive=True)
        except Exception as exc:
            raise SnifferError(
                "cannot open the sniffer at %s: %s\n"
                "Is the board plugged in, and the Pi's USB port in host "
                "mode? A board running the bridge firmware appears at "
                "%s instead." % (self.port, exc, "/dev/ttyACM1"))
        self._prime()
        if self.settle > 0:
            time.sleep(self.settle)
        return self

    def _prime(self):
        """Spend the write that the board is going to miss.

        The first command written after the port opens does not take effect:
        a follow sent as the opening move leaves the board reporting
        everything, as though the address had been ignored. Waiting about
        two seconds instead of writing works equally well, which points at
        the USB interface still settling rather than at the firmware.

        The throwaway is the scan command rather than a ping: if it is lost
        nothing is worse off, and if it does get through it leaves the board
        scanning, which is the state everything else starts from. A board
        left following one device from a previous run is the case that
        matters - a scan would otherwise open a working board and hear one
        device, or nothing.
        """
        try:
            self._send(REQ_SCAN_CONT, SCAN_PAYLOAD)
        except Exception:
            pass        # a port that cannot take this will say so properly

    def __exit__(self, *exc):
        if self._serial is not None:
            try:
                # Leave the board scanning. Told to follow one device it
                # stays on it, so without this the next scan would open a
                # working board and hear an empty room.
                self.resume_scanning()
            except Exception:
                pass
            self._serial.close()
            self._serial = None

    def resume_scanning(self):
        """Put the board back on everything, whatever it was doing."""
        if self._serial is not None:
            self._send(REQ_SCAN_CONT, SCAN_PAYLOAD)

    def _send(self, packet_id, payload=b""):
        self._counter = (self._counter + 1) & 0xFFFF
        self._serial.write(command(packet_id, payload, self._counter))
        self._serial.flush()

    def listen(self, seconds):
        """Ask the board to scan, yielding Reports as packets arrive.

        The firmware scans by itself from the moment it starts, so the
        request below is what brings it back after an idle command rather
        than what sets it going.
        """
        if self._serial is None:
            raise SnifferError("the scanner is not open")
        self._serial.reset_input_buffer()
        self._frames.reset()
        self.heard, self.lost, self.channels = 0, 0, {}
        self.scanners = {}
        self._send(REQ_SCAN_CONT, SCAN_PAYLOAD)

        anything = False
        for frame in self._incoming(seconds):
            anything = True
            if frame.packet_id != EVENT_ADVERTISING:
                continue
            event = parse_event(frame.payload)
            if event is None:
                continue
            if not event.crc_ok:
                self.lost += 1
                continue
            self.heard += 1
            self.channels[event.channel] = \
                self.channels.get(event.channel, 0) + 1
            req = parse_scan_request(event.packet)
            if req is not None:
                scanner_addr, _ = req
                by_ch = self.scanners.setdefault(scanner_addr, {})
                by_ch[event.channel] = by_ch.get(event.channel, 0) + 1
                continue
            report = report_from_packet(event.packet, event.rssi,
                                        channel=event.channel)
            if report is not None:
                yield report
        if not anything:
            raise SnifferError(
                "nothing arrived from the board at %s.\n"
                "It should send packets without being asked; if it is "
                "silent, unplug it and plug it back in." % self.port)


    def _incoming(self, seconds):
        """Every frame that parses, for this long.

        A board that is unplugged mid-scan, or a second program opening the
        same port, surfaces from pyserial as its own exception; it becomes a
        ScanError here so callers have one kind of failure to catch and the
        person reading gets a sentence instead of a traceback.
        """
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            try:
                waiting = getattr(self._serial, "in_waiting", 0)
                chunk = self._serial.read(waiting or 1)
            except Exception as exc:
                raise SnifferError(
                    "lost the sniffer board at %s: %s\n"
                    "Unplugged mid-scan, or another program has the port "
                    "open: only one can read it." % (self.port, exc))
            if not chunk:
                continue
            for raw in self._frames.feed(chunk):
                frame = parse_frame(raw)
                if frame is not None:
                    yield frame

    def follow(self, address, seconds, only_advertisements=False,
               random_address=False):
        """Put the board on one device and report what happens to it.

        Yields `Advert` while it is advertising, then `Connected`, a
        `Traffic` for each packet inside the connection, and `Disconnected`.

        The board reports only this device, so a quiet result means the
        address is not on the air rather than that the room is empty.
        """
        if self._serial is None:
            raise SnifferError("the scanner is not open")
        address_bytes(address)                     # fail early on a typo
        wanted = address.upper()
        self._serial.reset_input_buffer()
        self._frames.reset()
        self.heard, self.lost, self.channels = 0, 0, {}
        self.adv_channels, self.data_channels = {}, {}
        self.strays = 0
        self._counter = (self._counter + 1) & 0xFFFF
        self._serial.write(follow_command(address, random_address,
                                          only_advertisements,
                                          self._counter))
        self._serial.flush()

        # Drain stale scan-mode frames still in flight from the dongle's USB
        # buffer; otherwise hundreds to thousands of old advertisements and
        # CRC failures pour into the start of the follow run.
        if self.follow_drain > 0:
            for _ in self._incoming(self.follow_drain):
                pass

        for frame in self._incoming(seconds):
            if frame.packet_id == EVENT_CONNECT:
                yield Connected(frame.payload)
                continue
            if frame.packet_id == EVENT_DISCONNECT:
                yield Disconnected(frame.payload)
                continue
            if frame.packet_id not in (EVENT_ADVERTISING, EVENT_DATA):
                continue
            event = parse_event(frame.payload)
            if event is None:
                continue
            if not event.crc_ok:
                self.lost += 1
                continue
            self.heard += 1
            self.channels[event.channel] = self.channels.get(event.channel, 0) + 1
            if frame.packet_id == EVENT_ADVERTISING:
                self.adv_channels[event.channel] = \
                    self.adv_channels.get(event.channel, 0) + 1
                pdu_type = event.packet[4] & 0x0F if len(event.packet) > 4 else -1
                if pdu_type == PDU_CONNECT_IND:
                    # This firmware does not send the connect event the
                    # protocol describes; the packet itself is the notice.
                    info = parse_connect_ind(event.packet)
                    if info is not None and wanted not in (
                            info.initiator.upper(), info.advertiser.upper()):
                        self.strays += 1
                        continue
                    yield Connected(event.packet, event=event, info=info)
                    continue
                if pdu_type == PDU_SCAN_REQ:
                    req = parse_scan_request(event.packet)
                    if req is None:
                        continue
                    scanner_addr, target_addr = req
                    if target_addr.upper() != wanted:
                        self.strays += 1
                        continue
                    yield ScanRequest(event, scanner_addr, target_addr)
                    continue
                report = report_from_packet(event.packet, event.rssi,
                                            channel=event.channel)
                if report is None:
                    continue
                if report.address.upper() != wanted:
                    # The board's filter is strict once the stale USB queue
                    # clears, but matching here guarantees stray frames
                    # (e.g. right at a transition) never pollute the output.
                    self.strays += 1
                    continue
                yield Advert(report, event=event)
            else:
                self.data_channels[event.channel] = \
                    self.data_channels.get(event.channel, 0) + 1
                pdu = pdu_from_packet(event.packet)
                if pdu is not None:
                    yield Traffic(event, pdu)


def available(port=DEFAULT_PORT):
    """True if the sniffer's serial port exists at all."""
    import os
    return os.path.exists(port)
