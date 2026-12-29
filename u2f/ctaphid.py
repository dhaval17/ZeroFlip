"""CTAPHID (U2F HID) 64-byte packet framing and message assembly.

Pure protocol code with no USB/device dependency, following the FIDO Client to
Authenticator Protocol (CTAP) HID framing specification:

  * Initialization packet:  CID(4 BE) | CMD(1, bit7=1) | BCNT(2 BE) | DATA(<=57)
  * Continuation packet:    CID(4 BE) | SEQ(1, bit7=0) | DATA(<=59)

Every HID report in both directions is zero-padded to exactly 64 bytes.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

PACKET_SIZE = 64
INIT_DATA_SIZE = 57
CONT_DATA_SIZE = 59
MAX_PAYLOAD_SIZE = INIT_DATA_SIZE + 128 * CONT_DATA_SIZE  # 7609 bytes

CID_BROADCAST = 0xFFFFFFFF
TYPE_INIT = 0x80

# CTAPHID commands (including the TYPE_INIT bit).
CMD_PING = TYPE_INIT | 0x01
CMD_MSG = TYPE_INIT | 0x03
CMD_LOCK = TYPE_INIT | 0x04
CMD_INIT = TYPE_INIT | 0x06
CMD_WINK = TYPE_INIT | 0x08
CMD_CBOR = TYPE_INIT | 0x10
CMD_CANCEL = TYPE_INIT | 0x11
CMD_KEEPALIVE = TYPE_INIT | 0x3B
CMD_ERROR = TYPE_INIT | 0x3F

# CTAPHID_INIT capabilities (no CAPABILITY_CBOR -> browser uses CTAP1/U2F).
CAPABILITY_WINK = 0x01
CAPABILITY_CBOR = 0x04
CAPABILITY_NMSG = 0x08

# CTAPHID_KEEPALIVE status codes.
STATUS_PROCESSING = 0x01
STATUS_UPNEEDED = 0x02

# CTAPHID_ERROR codes.
ERR_INVALID_CMD = 0x01
ERR_INVALID_PAR = 0x02
ERR_INVALID_LEN = 0x03
ERR_INVALID_SEQ = 0x04
ERR_MSG_TIMEOUT = 0x05
ERR_CHANNEL_BUSY = 0x06
ERR_LOCK_REQUIRED = 0x0A
ERR_INVALID_CHANNEL = 0x0B
ERR_OTHER = 0x7F

CTAPHID_PROTOCOL_VERSION = 2


@dataclass(frozen=True)
class Message:
    """One complete reassembled CTAPHID message."""

    cid: int
    cmd: int
    payload: bytes


@dataclass(frozen=True)
class FrameError:
    """A framing error to report back as CTAPHID_ERROR."""

    cid: int
    code: int


def encode_message(cid: int, cmd: int, payload: bytes = b"") -> list[bytes]:
    """Split a CTAPHID message into 64-byte HID reports."""
    if not (cmd & TYPE_INIT):
        raise ValueError(f"CTAPHID command must have bit 7 set: 0x{cmd:02X}")
    if len(payload) > MAX_PAYLOAD_SIZE:
        raise ValueError(f"Payload too large: {len(payload)} > {MAX_PAYLOAD_SIZE}")

    packets: list[bytes] = []
    first = payload[:INIT_DATA_SIZE]
    header = struct.pack(">IBH", cid & 0xFFFFFFFF, cmd & 0xFF, len(payload))
    packets.append((header + first).ljust(PACKET_SIZE, b"\x00"))

    offset = INIT_DATA_SIZE
    seq = 0
    while offset < len(payload):
        chunk = payload[offset:offset + CONT_DATA_SIZE]
        packets.append((struct.pack(">IB", cid & 0xFFFFFFFF, seq) + chunk).ljust(PACKET_SIZE, b"\x00"))
        offset += CONT_DATA_SIZE
        seq += 1
    return packets


def encode_error(cid: int, code: int) -> list[bytes]:
    return encode_message(cid, CMD_ERROR, bytes((code & 0xFF,)))


def encode_keepalive(cid: int, status: int) -> list[bytes]:
    return encode_message(cid, CMD_KEEPALIVE, bytes((status & 0xFF,)))


def encode_init_response(
    nonce: bytes,
    new_cid: int,
    *,
    protocol_version: int = CTAPHID_PROTOCOL_VERSION,
    version_major: int = 1,
    version_minor: int = 0,
    version_build: int = 0,
    capabilities: int = CAPABILITY_WINK,
) -> list[bytes]:
    if len(nonce) != 8:
        raise ValueError(f"CTAPHID_INIT nonce must be 8 bytes, got {len(nonce)}")
    payload = nonce + struct.pack(
        ">IBBBB",
        new_cid & 0xFFFFFFFF,
        protocol_version & 0xFF,
        version_major & 0xFF,
        version_minor & 0xFF,
        version_build & 0xFF,
    ) + bytes((capabilities & 0xFF,))
    return encode_message(CID_BROADCAST, CMD_INIT, payload)


class Assembler:
    """Reassembles incoming 64-byte CTAPHID reports into complete messages.

    Handles one in-flight multi-packet transaction at a time per the CTAPHID
    spec, while allowing CTAPHID_INIT on the broadcast channel (or resync on
    an active channel) and CTAPHID_CANCEL without breaking framing.
    """

    def __init__(self, timeout_s: float = 1.0):
        self.timeout_s = timeout_s
        self._active_cid: int | None = None
        self._active_cmd: int = 0
        self._expected_len: int = 0
        self._next_seq: int = 0
        self._buf = bytearray()
        self._last_time: float = 0.0

    def reset(self) -> None:
        self._active_cid = None
        self._active_cmd = 0
        self._expected_len = 0
        self._next_seq = 0
        self._buf.clear()
        self._last_time = 0.0

    def check_timeout(self, now: float) -> FrameError | None:
        if self._active_cid is not None and (now - self._last_time) > self.timeout_s:
            cid = self._active_cid
            self.reset()
            return FrameError(cid, ERR_MSG_TIMEOUT)
        return None

    def feed(self, report: bytes, now: float = 0.0) -> Message | FrameError | None:
        """Feed one 64-byte HID OUT report.

        Returns a complete `Message`, a `FrameError` to send back, or `None`
        while waiting for more continuation packets.
        """
        if len(report) < 5:
            return None
        if len(report) < PACKET_SIZE:
            report = report.ljust(PACKET_SIZE, b"\x00")
        elif len(report) > PACKET_SIZE:
            report = report[:PACKET_SIZE]

        cid = struct.unpack_from(">I", report, 0)[0]
        cmd_or_seq = report[4]

        if cid == 0:
            return FrameError(cid, ERR_INVALID_CHANNEL)

        # Initialization packet.
        if cmd_or_seq & TYPE_INIT:
            if len(report) < 7:
                return FrameError(cid, ERR_INVALID_LEN)
            bcnt = struct.unpack_from(">H", report, 5)[0]

            # INIT on an existing channel cancels/resyncs; on broadcast it is
            # always allowed even when another channel is mid-transfer.
            # (Responses carry 17 bytes; callers validate request length 8.)
            if cmd_or_seq == CMD_INIT:
                if bcnt not in (8, 17):
                    return FrameError(cid, ERR_INVALID_LEN)
                if cid == self._active_cid:
                    self.reset()
                return Message(cid, CMD_INIT, bytes(report[7:7 + bcnt]))

            if cmd_or_seq == CMD_CANCEL:
                if cid == self._active_cid:
                    self.reset()
                return Message(cid, CMD_CANCEL, b"")

            if self._active_cid is not None and cid != self._active_cid:
                return FrameError(cid, ERR_CHANNEL_BUSY)

            if bcnt > MAX_PAYLOAD_SIZE:
                return FrameError(cid, ERR_INVALID_LEN)

            data = report[7:7 + min(bcnt, INIT_DATA_SIZE)]
            if len(data) == bcnt:
                if cid == self._active_cid:
                    self.reset()
                return Message(cid, cmd_or_seq, bytes(data))

            self._active_cid = cid
            self._active_cmd = cmd_or_seq
            self._expected_len = bcnt
            self._next_seq = 0
            self._buf = bytearray(data)
            self._last_time = now
            return None

        # Continuation packet.
        if self._active_cid is None:
            return None
        if cid != self._active_cid:
            return FrameError(cid, ERR_CHANNEL_BUSY)
        if cmd_or_seq != self._next_seq:
            self.reset()
            return FrameError(cid, ERR_INVALID_SEQ)

        remaining = self._expected_len - len(self._buf)
        self._buf.extend(report[5:5 + min(remaining, CONT_DATA_SIZE)])
        self._next_seq += 1
        self._last_time = now

        if len(self._buf) >= self._expected_len:
            msg = Message(self._active_cid, self._active_cmd, bytes(self._buf[:self._expected_len]))
            self.reset()
            return msg
        return None


class ChannelAllocator:
    """Allocates sequential non-zero, non-broadcast CTAPHID channel IDs."""

    def __init__(self) -> None:
        self._next = 1

    def allocate(self) -> int:
        cid = self._next
        self._next += 1
        if self._next >= CID_BROADCAST:
            self._next = 1
        return cid
