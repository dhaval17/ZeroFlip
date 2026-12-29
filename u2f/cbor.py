"""Minimal canonical CBOR encoder and decoder for FIDO2 / CTAP2.

Pure standard library, supporting the subset required by CTAP2:
  * Major type 0: unsigned integers
  * Major type 1: negative integers
  * Major type 2: byte strings
  * Major type 3: UTF-8 text strings
  * Major type 4: arrays
  * Major type 5: maps (encoded canonically: shorter key bytes first, then lex)
  * Major type 7: booleans, null, undefined
"""

from __future__ import annotations

import struct
from typing import Any


class CBORError(ValueError):
    """Raised when CBOR bytes are malformed or use an unsupported type."""


def _encode_head(major: int, value: int) -> bytes:
    prefix = major << 5
    if value < 24:
        return bytes((prefix | value,))
    if value <= 0xFF:
        return struct.pack(">BB", prefix | 24, value)
    if value <= 0xFFFF:
        return struct.pack(">BH", prefix | 25, value)
    if value <= 0xFFFFFFFF:
        return struct.pack(">BI", prefix | 26, value)
    if value <= 0xFFFFFFFFFFFFFFFF:
        return struct.pack(">BQ", prefix | 27, value)
    raise CBORError(f"Integer out of CBOR range: {value}")


def encode(obj: Any) -> bytes:
    """Encode a Python value into CTAP2 canonical CBOR bytes."""
    if obj is None:
        return b"\xf6"
    if isinstance(obj, bool):
        return b"\xf5" if obj else b"\xf4"
    if isinstance(obj, int):
        if obj >= 0:
            return _encode_head(0, obj)
        return _encode_head(1, -1 - obj)
    if isinstance(obj, (bytes, bytearray, memoryview)):
        raw = bytes(obj)
        return _encode_head(2, len(raw)) + raw
    if isinstance(obj, str):
        raw = obj.encode("utf-8")
        return _encode_head(3, len(raw)) + raw
    if isinstance(obj, (list, tuple)):
        return _encode_head(4, len(obj)) + b"".join(encode(item) for item in obj)
    if isinstance(obj, dict):
        # CTAP2 canonical map ordering: key byte length, then lexicographical.
        pairs = [(encode(k), encode(v)) for k, v in obj.items()]
        pairs.sort(key=lambda pair: (len(pair[0]), pair[0]))
        return _encode_head(5, len(pairs)) + b"".join(k + v for k, v in pairs)
    raise CBORError(f"Unsupported type for CBOR encoding: {type(obj).__name__}")


def _read_arg(data: bytes, offset: int, ai: int) -> tuple[int, int]:
    if ai < 24:
        return ai, offset
    if ai == 24:
        if offset + 1 > len(data):
            raise CBORError("Truncated uint8")
        return data[offset], offset + 1
    if ai == 25:
        if offset + 2 > len(data):
            raise CBORError("Truncated uint16")
        return struct.unpack_from(">H", data, offset)[0], offset + 2
    if ai == 26:
        if offset + 4 > len(data):
            raise CBORError("Truncated uint32")
        return struct.unpack_from(">I", data, offset)[0], offset + 4
    if ai == 27:
        if offset + 8 > len(data):
            raise CBORError("Truncated uint64")
        return struct.unpack_from(">Q", data, offset)[0], offset + 8
    raise CBORError(f"Unsupported additional info: {ai}")


def _decode_item(data: bytes, offset: int) -> tuple[Any, int]:
    if offset >= len(data):
        raise CBORError("Unexpected end of CBOR data")
    initial = data[offset]
    major = initial >> 5
    ai = initial & 0x1F
    offset += 1

    if major == 0:
        return _read_arg(data, offset, ai)
    if major == 1:
        val, offset = _read_arg(data, offset, ai)
        return -1 - val, offset
    if major == 2:
        length, offset = _read_arg(data, offset, ai)
        if offset + length > len(data):
            raise CBORError("Truncated byte string")
        return bytes(data[offset:offset + length]), offset + length
    if major == 3:
        length, offset = _read_arg(data, offset, ai)
        if offset + length > len(data):
            raise CBORError("Truncated text string")
        try:
            text = data[offset:offset + length].decode("utf-8")
        except UnicodeDecodeError as exc:
            raise CBORError(f"Invalid UTF-8 text string: {exc}")
        return text, offset + length
    if major == 4:
        length, offset = _read_arg(data, offset, ai)
        items = []
        for _ in range(length):
            item, offset = _decode_item(data, offset)
            items.append(item)
        return items, offset
    if major == 5:
        length, offset = _read_arg(data, offset, ai)
        mapping: dict[Any, Any] = {}
        for _ in range(length):
            key, offset = _decode_item(data, offset)
            val, offset = _decode_item(data, offset)
            mapping[key] = val
        return mapping, offset
    if major == 7:
        if ai == 20:
            return False, offset
        if ai == 21:
            return True, offset
        if ai in (22, 23):
            return None, offset
        raise CBORError(f"Unsupported simple value: {ai}")
    raise CBORError(f"Unsupported CBOR major type: {major}")


def decode(data: bytes) -> Any:
    """Decode one complete CBOR value; raises `CBORError` on trailing bytes."""
    value, offset = _decode_item(data, 0)
    if offset != len(data):
        raise CBORError(f"Trailing CBOR bytes: {len(data) - offset}")
    return value
