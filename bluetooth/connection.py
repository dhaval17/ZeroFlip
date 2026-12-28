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

import advertising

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

#: Link-layer / HCI disconnect and terminate reasons.
ERROR_REASONS = {
    0x05: "authentication failure",
    0x08: "connection timeout",
    0x13: "remote user terminated",
    0x15: "remote low resources",
    0x16: "local host terminated",
    0x22: "LL response timeout",
    0x3D: "MIC failure",
    0x3E: "failed to establish",
}

#: ATT error codes (Bluetooth Core Spec, Vol 3 Part F §3.4.1.1).
ATT_ERRORS = {
    0x01: "invalid handle",
    0x02: "read not permitted",
    0x03: "write not permitted",
    0x04: "invalid PDU",
    0x05: "insufficient authentication",
    0x06: "request not supported",
    0x07: "invalid offset",
    0x08: "insufficient authorization",
    0x09: "prepare queue full",
    0x0A: "attribute not found",
    0x0B: "attribute not long",
    0x0E: "unlikely error",
    0x0F: "insufficient encryption",
    0x10: "unsupported group type",
    0x11: "insufficient resources",
}

#: BLE Link Layer version numbers (LL_VERSION_IND).
LL_VERSIONS = {
    0x06: "4.0",
    0x07: "4.1",
    0x08: "4.2",
    0x09: "5.0",
    0x0A: "5.1",
    0x0B: "5.2",
    0x0C: "5.3",
    0x0D: "5.4",
}

#: Common LE feature bits (byte 0..1 of LL_FEATURE_*).
LL_FEATURES = (
    (0, "enc"),
    (1, "conn-param"),
    (2, "ext-reject"),
    (3, "periph-feat"),
    (4, "ping"),
    (5, "dle"),
    (6, "privacy"),
    (7, "ext-scan"),
    (8, "2M"),
    (11, "coded"),
    (12, "ext-adv"),
    (14, "csa2"),
)

#: PHY bit values in LL_PHY_UPDATE_IND.
PHY_NAMES = {0x01: "1M", 0x02: "2M", 0x04: "Coded"}

#: SMP IO capabilities and pairing failure reasons.
SMP_IO_CAPS = {
    0x00: "DisplayOnly",
    0x01: "DisplayYesNo",
    0x02: "KeyboardOnly",
    0x03: "NoInputNoOutput",
    0x04: "KeyboardDisplay",
}

SMP_ERRORS = {
    0x01: "passkey entry failed",
    0x02: "OOB not available",
    0x03: "auth requirements",
    0x04: "confirm value failed",
    0x05: "pairing not supported",
    0x06: "encryption key size",
    0x07: "command not supported",
    0x08: "unspecified reason",
    0x09: "repeated attempts",
    0x0A: "invalid parameters",
    0x0B: "DHKey check failed",
    0x0C: "numeric comparison failed",
}

#: ATT opcodes carrying a value right after the 2-byte handle.
ATTRIBUTE_HANDLE_WITH_VALUE = (0x12, 0x1B, 0x1D, 0x52, 0xD2)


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


def _format_value(data, limit=16):
    """Compact hex (plus quoted ASCII when printable) for packet payloads."""
    if not data:
        return ""
    shown = data[:limit]
    text = shown.hex(" ")
    if len(data) > limit:
        text += " … (%dB)" % len(data)
    if len(data) >= 2 and all(0x20 <= b <= 0x7E for b in data):
        ascii_text = data[:limit].decode("ascii")
        if len(data) > limit:
            ascii_text += "…"
        text += ' "%s"' % ascii_text
    return text


def _format_uuid(raw):
    """Format a little-endian 16-bit or 128-bit UUID, naming known services."""
    if len(raw) == 2:
        code = raw[0] | (raw[1] << 8)
        name = advertising.SERVICES.get(code)
        return "0x%04x (%s)" % (code, name) if name else "0x%04x" % code
    if len(raw) == 16:
        b = bytes(reversed(raw)).hex()
        return "%s-%s-%s-%s-%s" % (b[:8], b[8:12], b[12:16], b[16:20], b[20:])
    return raw.hex()


def _describe_control(payload):
    opcode = payload[0]
    name = CONTROL_NAMES.get(opcode, "control opcode %#04x" % opcode)
    if opcode == 0x02 and len(payload) >= 2:
        reason = payload[1]
        label = ERROR_REASONS.get(reason)
        return ("%s: %s (0x%02x)" % (name, label, reason) if label
                else "%s: 0x%02x" % (name, reason))
    if opcode == 0x0C and len(payload) >= 6:
        ver = LL_VERSIONS.get(payload[1], "0x%02x" % payload[1])
        comp = payload[2] | (payload[3] << 8)
        sub = payload[4] | (payload[5] << 8)
        return "%s: %s, %s, sub 0x%04x" % (
            name, ver, advertising.company(comp), sub)
    if opcode in (0x08, 0x09, 0x0E) and len(payload) >= 9:
        bits = int.from_bytes(payload[1:9], "little")
        flags = [label for bit, label in LL_FEATURES if bits & (1 << bit)]
        if flags:
            return "%s: %s" % (name, ", ".join(flags))
        return "%s: none" % name
    if opcode in (0x14, 0x15) and len(payload) >= 9:
        rx_oct = payload[1] | (payload[2] << 8)
        tx_oct = payload[5] | (payload[6] << 8)
        return "%s: rx %dB, tx %dB" % (name, rx_oct, tx_oct)
    if opcode == 0x18 and len(payload) >= 3:
        c_to_p = PHY_NAMES.get(payload[1], "0x%02x" % payload[1])
        p_to_c = PHY_NAMES.get(payload[2], "0x%02x" % payload[2])
        return "%s: c->p %s, p->c %s" % (name, c_to_p, p_to_c)
    return name


def _describe_attribute(payload):
    opcode = payload[0]
    name = ATTRIBUTE_NAMES.get(opcode, "attribute opcode %#04x" % opcode)
    if opcode == 0x01 and len(payload) >= 5:
        req_op = payload[1]
        handle = payload[2] | (payload[3] << 8)
        code = payload[4]
        req_name = ATTRIBUTE_NAMES.get(req_op, "0x%02x" % req_op)
        reason = ATT_ERRORS.get(code)
        detail = ("%s (0x%02x)" % (reason, code)) if reason else "0x%02x" % code
        return "%s: %s, handle 0x%04x -> %s" % (name, req_name, handle, detail)
    if opcode in (0x02, 0x03) and len(payload) >= 3:
        mtu = payload[1] | (payload[2] << 8)
        return "%s: %d" % (name, mtu)
    if opcode in (0x08, 0x10) and len(payload) >= 7:
        start = payload[1] | (payload[2] << 8)
        end = payload[3] | (payload[4] << 8)
        return "%s: 0x%04x..0x%04x, %s" % (
            name, start, end, _format_uuid(payload[5:]))
    if opcode == 0x11 and len(payload) >= 2:
        step = payload[1]
        if step >= 6 and len(payload) >= 2 + step:
            entries = []
            for off in range(2, len(payload) - step + 1, step):
                start = payload[off] | (payload[off + 1] << 8)
                end = payload[off + 2] | (payload[off + 3] << 8)
                uuid = _format_uuid(payload[off + 4:off + step])
                entries.append("0x%04x..0x%04x %s" % (start, end, uuid))
            if len(entries) > 2:
                return "%s: %s, +%d more" % (
                    name, ", ".join(entries[:2]), len(entries) - 2)
            return "%s: %s" % (name, ", ".join(entries))
        return name
    if opcode == 0x09 and len(payload) >= 2:
        step = payload[1]
        if step >= 3 and len(payload) >= 2 + step:
            entries = []
            for off in range(2, len(payload) - step + 1, step):
                handle = payload[off] | (payload[off + 1] << 8)
                val = payload[off + 2:off + step]
                entries.append("0x%04x=%s" % (handle, val.hex()))
            if len(entries) > 2:
                return "%s: %s, +%d more" % (
                    name, ", ".join(entries[:2]), len(entries) - 2)
            return "%s: %s" % (name, ", ".join(entries))
        return name
    if opcode == 0x0C and len(payload) >= 5:
        handle = payload[1] | (payload[2] << 8)
        offset = payload[3] | (payload[4] << 8)
        return "%s, handle 0x%04x, offset %d" % (name, handle, offset)
    if opcode in (0x0B, 0x0D) and len(payload) >= 2:
        return "%s: %s" % (name, _format_value(payload[1:]))
    handle = attribute_handle(payload)
    if handle is not None:
        text = "%s, handle %#06x" % (name, handle)
        if opcode in ATTRIBUTE_HANDLE_WITH_VALUE and len(payload) > 3:
            text += ": %s" % _format_value(payload[3:])
        return text
    return name


def _describe_pairing(payload):
    opcode = payload[0]
    name = PAIRING_NAMES.get(opcode, "pairing opcode %#04x" % opcode)
    if opcode in (0x01, 0x02) and len(payload) >= 5:
        io_cap = SMP_IO_CAPS.get(payload[1], "0x%02x" % payload[1])
        auth = payload[3]
        flags = []
        if auth & 0x03:
            flags.append("bond")
        if auth & 0x04:
            flags.append("mitm")
        if auth & 0x08:
            flags.append("lesc")
        if auth & 0x10:
            flags.append("keypress")
        auth_text = ",".join(flags) or "none"
        return "%s: io=%s, auth=%s, key=%dB" % (
            name, io_cap, auth_text, payload[4])
    if opcode == 0x05 and len(payload) >= 2:
        reason = payload[1]
        label = SMP_ERRORS.get(reason)
        return ("%s: %s (0x%02x)" % (name, label, reason) if label
                else "%s: 0x%02x" % (name, reason))
    return name


def _describe_signalling(payload):
    opcode = payload[0]
    name = SIGNALLING_NAMES.get(opcode, "signalling code %#04x" % opcode)
    if opcode == 0x12 and len(payload) >= 12:
        min_i = (payload[4] | (payload[5] << 8)) * 1.25
        max_i = (payload[6] | (payload[7] << 8)) * 1.25
        lat = payload[8] | (payload[9] << 8)
        timeout = (payload[10] | (payload[11] << 8)) * 10
        return "%s: %.2f-%.2f ms, latency %d, timeout %d ms" % (
            name, min_i, max_i, lat, timeout)
    if opcode == 0x13 and len(payload) >= 6:
        result = payload[4] | (payload[5] << 8)
        return "%s: %s" % (name, "accepted" if result == 0 else "rejected")
    return name


def describe_message(cid, payload):
    """What an L2CAP message is, from its channel and payload."""
    if not payload:
        return "%s, empty" % CHANNEL_NAMES.get(cid, "channel %#06x" % cid)
    if cid == CID_ATTRIBUTE:
        return _describe_attribute(payload)
    if cid == CID_PAIRING:
        return _describe_pairing(payload)
    if cid == CID_SIGNALLING:
        return _describe_signalling(payload)
    return "channel %#06x, opcode %#04x" % (cid, payload[0])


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
        return _describe_control(pdu.payload)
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
