"""Name what goes past inside a Bluetooth LE connection.

Once two devices connect they stop advertising and start exchanging packets
on a hopping sequence only they know. A sniffer that followed them into the
connection hands over those packets; this file says what each one is.

Pure tables and arithmetic - no radio, no board, nothing to mock. The layers,
outermost first:

  * **Link layer.** Every packet has a two-bit LLID saying whether it is a
    control packet, the start of a message, or the rest of one.
  * **L2CAP.** A message's first four bytes are its length and the channel it
    belongs to: attributes, signalling or pairing.
  * **ATT, SMP, signalling.** The first byte of the message says what it is -
    a read, a write, a notification, a pairing step.

**Encryption stops all of this.** Once a connection switches on encryption,
everything above the link layer is ciphertext, and the only honest reading of
a packet is its size and direction. `describe` says so rather than guessing,
because a plausible-looking name read out of encrypted bytes would be a lie.
"""

#: Two bits at the bottom of a data packet's first header byte.
LLID_RESERVED = 0b00
LLID_CONTINUATION = 0b01      # more of a message, or an empty keep-alive
LLID_START = 0b10             # the start of an L2CAP message
LLID_CONTROL = 0b11           # the link layer talking to itself

#: L2CAP channels that turn up on a LE connection.
CID_SIGNALLING = 0x0005
CID_ATTRIBUTE = 0x0004
CID_PAIRING = 0x0006

CHANNEL_NAMES = {
    CID_ATTRIBUTE: "attributes",
    CID_SIGNALLING: "signalling",
    CID_PAIRING: "pairing",
}

#: Link-layer control packets. The encryption ones matter most here: they are
#: the last thing readable before a connection goes dark.
CONTROL_NAMES = {
    0x00: "connection update",
    0x01: "channel map update",
    0x02: "terminate",
    0x03: "encryption request",
    0x04: "encryption response",
    0x05: "start encryption request",
    0x06: "start encryption response",
    0x07: "unknown response",
    0x08: "feature request",
    0x09: "feature response",
    0x0A: "pause encryption request",
    0x0B: "pause encryption response",
    0x0C: "version",
    0x0D: "reject",
    0x0E: "peripheral feature request",
    0x0F: "connection parameter request",
    0x10: "connection parameter response",
    0x11: "reject",
    0x12: "ping request",
    0x13: "ping response",
    0x14: "length request",
    0x15: "length response",
    0x16: "PHY request",
    0x17: "PHY response",
    0x18: "PHY update",
    0x19: "minimum used channels",
}

#: The control packets that mean the rest of the connection is encrypted.
ENCRYPTION_STARTS = (0x05, 0x06)

#: Attribute protocol: the reads, writes and notifications that carry the
#: actual data a device offers.
ATTRIBUTE_NAMES = {
    0x01: "error",
    0x02: "MTU request",
    0x03: "MTU response",
    0x04: "find information request",
    0x05: "find information response",
    0x06: "find by type request",
    0x07: "find by type response",
    0x08: "read by type request",
    0x09: "read by type response",
    0x0A: "read request",
    0x0B: "read response",
    0x0C: "read blob request",
    0x0D: "read blob response",
    0x0E: "read multiple request",
    0x0F: "read multiple response",
    0x10: "read by group request",
    0x11: "read by group response",
    0x12: "write request",
    0x13: "write response",
    0x16: "prepare write request",
    0x17: "prepare write response",
    0x18: "execute write request",
    0x19: "execute write response",
    0x1B: "notification",
    0x1D: "indication",
    0x1E: "confirmation",
    0x52: "write command",
    0xD2: "signed write command",
}

#: Attribute packets whose next two bytes are the handle being acted on.
#: Requests name a handle; the responses to them do not - a read response is
#: the value and nothing else, so reading two bytes of it as a handle prints
#: a plausible number that means nothing. Caught against real traffic.
ATTRIBUTE_WITH_HANDLE = (0x0A, 0x0C, 0x12, 0x16, 0x1B, 0x1D, 0x52, 0xD2)

#: Pairing. Visible in the clear, because it happens before encryption.
PAIRING_NAMES = {
    0x01: "pairing request",
    0x02: "pairing response",
    0x03: "pairing confirm",
    0x04: "pairing random",
    0x05: "pairing failed",
    0x06: "encryption information",
    0x07: "central identification",
    0x08: "identity information",
    0x09: "identity address",
    0x0A: "signing information",
    0x0B: "security request",
    0x0C: "public key",
    0x0D: "DHKey check",
    0x0E: "keypress",
}

SIGNALLING_NAMES = {
    0x12: "connection parameter update request",
    0x13: "connection parameter update response",
}


class PDU:
    """One packet inside a connection, as the link layer sees it."""

    __slots__ = ("llid", "next_expected", "sequence", "more_data", "payload")

    def __init__(self, llid, next_expected, sequence, more_data, payload):
        self.llid = llid
        self.next_expected = next_expected
        self.sequence = sequence
        self.more_data = more_data
        self.payload = payload

    @property
    def is_empty(self):
        """A packet with nothing in it, sent to keep the connection alive.

        Most of what a quiet connection carries. Counting them separately is
        what stops them drowning everything interesting.
        """
        return self.llid == LLID_CONTINUATION and not self.payload

    @property
    def is_control(self):
        return self.llid == LLID_CONTROL

    def __repr__(self):
        return "PDU(llid=%d, %d bytes)" % (self.llid, len(self.payload))


def parse_header(first, length, payload):
    """A data packet's two header bytes and body into a `PDU`, or None."""
    if len(payload) != length:
        return None
    return PDU(first & 0x03, bool(first & 0x04), bool(first & 0x08),
               bool(first & 0x10), bytes(payload))


def attribute_handle(payload):
    """The handle an attribute packet acts on, where it has one."""
    if len(payload) >= 3 and payload[0] in ATTRIBUTE_WITH_HANDLE:
        return payload[1] | (payload[2] << 8)
    return None


def describe_message(cid, payload):
    """What an L2CAP message is, from its channel and first byte."""
    if not payload:
        return "%s, empty" % CHANNEL_NAMES.get(cid, "channel %#06x" % cid)
    opcode = payload[0]
    if cid == CID_ATTRIBUTE:
        name = ATTRIBUTE_NAMES.get(opcode, "attribute opcode %#04x" % opcode)
        handle = attribute_handle(payload)
        if handle is not None:
            return "%s, handle %#06x" % (name, handle)
        return name
    if cid == CID_PAIRING:
        return PAIRING_NAMES.get(opcode, "pairing opcode %#04x" % opcode)
    if cid == CID_SIGNALLING:
        return SIGNALLING_NAMES.get(opcode, "signalling code %#04x" % opcode)
    return "channel %#06x, opcode %#04x" % (cid, opcode)


def describe(pdu, encrypted=False):
    """One line saying what this packet is.

    When `encrypted`, nothing above the link layer is readable, so this
    reports the shape of the packet and stops. Guessing at ciphertext would
    produce confident nonsense.
    """
    if pdu.llid == LLID_CONTROL:
        if encrypted:
            return "control, encrypted (%d bytes)" % len(pdu.payload)
        if not pdu.payload:
            return "control, empty"
        opcode = pdu.payload[0]
        return CONTROL_NAMES.get(opcode, "control opcode %#04x" % opcode)
    if pdu.is_empty:
        return "empty"
    if encrypted:
        return "encrypted (%d bytes)" % len(pdu.payload)
    if pdu.llid == LLID_CONTINUATION:
        return "continued (%d bytes)" % len(pdu.payload)
    if pdu.llid == LLID_RESERVED:
        return "reserved LLID (%d bytes)" % len(pdu.payload)
    # LLID_START: an L2CAP message begins here.
    if len(pdu.payload) < 4:
        return "truncated message (%d bytes)" % len(pdu.payload)
    length = pdu.payload[0] | (pdu.payload[1] << 8)
    cid = pdu.payload[2] | (pdu.payload[3] << 8)
    body = pdu.payload[4:]
    text = describe_message(cid, body)
    if len(body) < length:
        text += ", continues"
    return text


def starts_encryption(pdu):
    """True if this packet is the point after which everything goes dark."""
    return (pdu.llid == LLID_CONTROL and pdu.payload
            and pdu.payload[0] in ENCRYPTION_STARTS)
