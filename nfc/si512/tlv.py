"""Minimal recursive BER-TLV parser for ISO 7816-4 / EMV responses."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

# Common contactless EMV tag labels for readable diagnostic dumps.
EMV_TAG_NAMES: dict[int, str] = {
    0x4F: "Application Identifier (AID)",
    0x50: "Application Label",
    0x57: "Track 2 Equivalent Data",
    0x5A: "Application PAN",
    0x5F20: "Cardholder Name",
    0x5F24: "Application Expiration Date",
    0x5F25: "Application Effective Date",
    0x5F28: "Issuer Country Code",
    0x5F2A: "Transaction Currency Code",
    0x5F30: "Service Code",
    0x5F34: "PAN Sequence Number",
    0x61: "Application Template",
    0x6F: "FCI Template",
    0x70: "EMV Proprietary Template (Record)",
    0x77: "Response Message Template Format 2",
    0x80: "Response Message Template Format 1",
    0x82: "Application Interchange Profile (AIP)",
    0x84: "Dedicated File (DF) Name",
    0x87: "Application Priority Indicator",
    0x94: "Application File Locator (AFL)",
    0x9F07: "Application Usage Control (AUC)",
    0x9F10: "Issuer Application Data (IAD)",
    0x9F11: "Issuer Code Table Index",
    0x9F12: "Application Preferred Name",
    0x9F1A: "Terminal Country Code",
    0x9F26: "Application Cryptogram (AC)",
    0x9F27: "Cryptogram Information Data (CID)",
    0x9F36: "Application Transaction Counter (ATC)",
    0x9F37: "Unpredictable Number",
    0x9F38: "Processing Options Data Object List (PDOL)",
    0x9F66: "Terminal Transaction Qualifiers (TTQ)",
    0x9F6C: "Card Transaction Qualifiers (CTQ)",
    0x9F6E: "Form Factor Indicator (FFI)",
    0xA5: "FCI Proprietary Template",
    0xBF0C: "FCI Issuer Discretionary Data",
}


class TLVError(ValueError):
    """Raised when a BER-TLV buffer or DOL is malformed or truncated."""


def _read_tag(buf: bytes, idx: int) -> tuple[int, bool, int]:
    """Read one BER-TLV tag starting at *idx*.

    Returns ``(tag_int, is_constructed, next_idx)``.
    """
    first = buf[idx]
    is_constructed = bool(first & 0x20)
    tag = first
    idx += 1

    if (first & 0x1F) == 0x1F:
        # Multi-byte tag: bit 7 is set on every byte except the last.
        while True:
            if idx >= len(buf):
                raise TLVError(f"Truncated multi-byte TLV tag starting with 0x{first:02X}")
            b = buf[idx]
            tag = (tag << 8) | b
            idx += 1
            if (b & 0x80) == 0:
                break

    return tag, is_constructed, idx


def _read_length(buf: bytes, idx: int) -> tuple[int, int]:
    """Read one BER-TLV length starting at *idx*.

    Returns ``(length, next_idx)``.
    """
    if idx >= len(buf):
        raise TLVError("Truncated TLV: missing length byte")
    first = buf[idx]
    idx += 1

    if first < 0x80:
        return first, idx
    if first == 0x80:
        raise TLVError("Indefinite BER-TLV length (0x80) is not supported")

    num_bytes = first & 0x7F
    if idx + num_bytes > len(buf):
        raise TLVError(f"Truncated TLV length: need {num_bytes} byte(s) at offset {idx}")
    length = int.from_bytes(buf[idx : idx + num_bytes], byteorder="big")
    return length, idx + num_bytes


def format_tag_hex(tag: int) -> str:
    """Format an integer BER-TLV tag as uppercase even-length hex (e.g. ``'9F38'``)."""
    n_bytes = max(1, (tag.bit_length() + 7) // 8)
    return f"{tag:0{n_bytes * 2}X}"


@dataclass(frozen=True)
class TLVNode:
    """Decoded BER-TLV node (primitive or constructed)."""

    tag: int
    value: bytes
    is_constructed: bool
    children: tuple[TLVNode, ...] = ()

    @property
    def tag_hex(self) -> str:
        return format_tag_hex(self.tag)

    def find(self, tag: int) -> TLVNode | None:
        """Depth-first search returning the first matching node (including self)."""
        if self.tag == tag:
            return self
        for child in self.children:
            hit = child.find(tag)
            if hit is not None:
                return hit
        return None

    def find_all(self, tag: int) -> list[TLVNode]:
        """Depth-first search returning all matching nodes (including self)."""
        hits: list[TLVNode] = []
        if self.tag == tag:
            hits.append(self)
        for child in self.children:
            hits.extend(child.find_all(tag))
        return hits


def parse_tlv(data: bytes | bytearray | memoryview) -> list[TLVNode]:
    """Parse a BER-TLV byte sequence into a list of :class:`TLVNode` trees.

    Skips ``0x00`` and ``0xFF`` inter-object padding bytes per ISO/IEC 7816-4 / EMV.
    """
    buf = bytes(data)
    nodes: list[TLVNode] = []
    idx = 0

    while idx < len(buf):
        if buf[idx] in (0x00, 0xFF):
            idx += 1
            continue

        tag, is_constructed, idx = _read_tag(buf, idx)
        length, idx = _read_length(buf, idx)

        if idx + length > len(buf):
            raise TLVError(
                f"Truncated TLV value for tag 0x{format_tag_hex(tag)}: "
                f"declared {length} byte(s), only {len(buf) - idx} available"
            )

        value = buf[idx : idx + length]
        idx += length

        children: tuple[TLVNode, ...] = ()
        if is_constructed and value:
            children = tuple(parse_tlv(value))

        nodes.append(
            TLVNode(
                tag=tag,
                value=value,
                is_constructed=is_constructed,
                children=children,
            )
        )

    return nodes


def parse_dol(data: bytes | bytearray | memoryview) -> list[tuple[int, int]]:
    """Parse an EMV Data Object List (e.g. PDOL tag ``9F38``) into ``[(tag, length), ...]``."""
    buf = bytes(data)
    entries: list[tuple[int, int]] = []
    idx = 0

    while idx < len(buf):
        if buf[idx] in (0x00, 0xFF):
            idx += 1
            continue
        tag, _, idx = _read_tag(buf, idx)
        length, idx = _read_length(buf, idx)
        entries.append((tag, length))

    return entries


def find_tag(nodes: Iterable[TLVNode], tag: int) -> TLVNode | None:
    """Return the first node matching *tag* across *nodes*."""
    for node in nodes:
        hit = node.find(tag)
        if hit is not None:
            return hit
    return None


def find_all_tags(nodes: Iterable[TLVNode], tag: int) -> list[TLVNode]:
    """Return all nodes matching *tag* across *nodes*."""
    hits: list[TLVNode] = []
    for node in nodes:
        hits.extend(node.find_all(tag))
    return hits


def format_tlv(
    nodes: Iterable[TLVNode],
    *,
    names: dict[int, str] | None = EMV_TAG_NAMES,
    redact_tags: set[int] | None = None,
    indent: int = 0,
) -> str:
    """Render parsed TLV nodes as a readable indented tree string."""
    lines: list[str] = []
    pad = "  " * indent
    for node in nodes:
        label = f" ({names[node.tag]})" if names and node.tag in names else ""
        if node.children:
            lines.append(f"{pad}{node.tag_hex}{label}")
            lines.append(
                format_tlv(node.children, names=names, redact_tags=redact_tags, indent=indent + 1)
            )
        elif redact_tags and node.tag in redact_tags:
            lines.append(f"{pad}{node.tag_hex}{label}: <REDACTED {len(node.value)} bytes>")
        else:
            val_hex = node.value.hex(" ").upper()
            lines.append(f"{pad}{node.tag_hex}{label}: {val_hex}")
    return "\n".join(lines)
