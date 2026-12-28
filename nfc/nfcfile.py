"""Read and write Flipper Zero `.nfc` device files (Version 4).

Mirrors `rfid/rfidfile.py` for 13.56 MHz ISO 14443A cards read with the
HW-147C (Si512) reader:

    Filetype: Flipper NFC device
    Version: 4
    Device type: Mifare Classic
    UID: AB 36 2D 63
    ATQA: 00 04
    SAK: 08
    Mifare Classic type: 1K
    Data format version: 2
    Block 0: ...

ATQA note: Flipper stores ATQA byte-swapped relative to the raw wire order
(`04 00` on air becomes `00 04` in `.nfc`). Unreadable MIFARE Classic blocks
are written with `??` per Flipper's format.
"""

from __future__ import annotations

from dataclasses import dataclass, field

FILETYPE = "Flipper NFC device"
VERSION = 4
SUPPORTED_VERSIONS = (2, 3, 4)

UNKNOWN_BLOCK = " ".join(["??"] * 16)


class NFCFileError(Exception):
    """Raised when a `.nfc` file cannot be parsed."""


def device_type_for_sak(sak: int) -> str:
    """Map an ISO 14443A SAK byte to Flipper's `Device type` string."""
    if sak == 0x00:
        return "NTAG/Ultralight"
    if sak in (0x08, 0x09, 0x18, 0x38):
        return "Mifare Classic"
    if sak == 0x20:
        return "ISO14443-4A"
    return "ISO14443-3A"


def mifare_classic_type_for_sak(sak: int) -> str | None:
    """Map a MIFARE Classic SAK byte to Flipper's `Mifare Classic type`."""
    return {0x08: "1K", 0x09: "Mini", 0x18: "4K", 0x38: "4K"}.get(sak)


@dataclass
class NFCDevice:
    """One NFC card or tag as stored in a Flipper `.nfc` file."""

    uid_bytes: bytes
    atqa_wire: tuple[int, int]
    sak_byte: int
    device_type: str | None = None
    mifare_type: str | None = None
    blocks: dict[int, bytes | None] = field(default_factory=dict)

    @property
    def uid(self) -> str:
        return ":".join(f"{b:02X}" for b in self.uid_bytes)

    @property
    def resolved_device_type(self) -> str:
        return self.device_type or device_type_for_sak(self.sak_byte)

    @property
    def resolved_mifare_type(self) -> str | None:
        if self.mifare_type is not None:
            return self.mifare_type
        return mifare_classic_type_for_sak(self.sak_byte)

    @classmethod
    def from_card(cls, card, blocks: dict[int, bytes | None] | None = None) -> NFCDevice:
        return cls(
            uid_bytes=bytes(card.uid_bytes),
            atqa_wire=(int(card.atqa_bytes[0]), int(card.atqa_bytes[1])),
            sak_byte=int(card.sak_byte),
            blocks=dict(blocks) if blocks else {},
        )


def _parse_hex_bytes(token_str: str, field_name: str) -> bytes:
    try:
        return bytes(int(tok, 16) for tok in token_str.split())
    except ValueError:
        raise NFCFileError(f"bad {field_name} bytes {token_str!r}")


def _parse_block(token_str: str, block_num: int) -> bytes | None:
    tokens = token_str.split()
    if len(tokens) != 16:
        raise NFCFileError(f"block {block_num} must have 16 bytes, got {len(tokens)}")
    if all(tok == "??" for tok in tokens):
        return None
    if any("?" in tok for tok in tokens):
        return None
    try:
        return bytes(int(tok, 16) for tok in tokens)
    except ValueError:
        raise NFCFileError(f"bad block {block_num} data {token_str!r}")


def parse(text: str) -> NFCDevice:
    """Parse the text of a Flipper `.nfc` file into an `NFCDevice`."""
    fields: dict[str, str] = {}
    blocks: dict[int, bytes | None] = {}

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        name, sep, value = line.partition(":")
        if not sep:
            continue
        key = name.strip()
        val = value.strip()
        if key.startswith("Block "):
            try:
                block_num = int(key.split()[1])
            except (IndexError, ValueError):
                raise NFCFileError(f"bad block label {key!r}")
            blocks[block_num] = _parse_block(val, block_num)
        else:
            fields.setdefault(key, val)

    if fields.get("Filetype") != FILETYPE:
        raise NFCFileError("not a Flipper NFC device file")
    version_text = fields.get("Version", "")
    try:
        version = int(version_text)
    except ValueError:
        raise NFCFileError(f"unsupported version {version_text!r}")
    if version not in SUPPORTED_VERSIONS:
        raise NFCFileError(f"unsupported version {version_text!r}")

    for required in ("Device type", "UID"):
        if not fields.get(required):
            raise NFCFileError(f"missing {required!r}")

    uid_bytes = _parse_hex_bytes(fields["UID"], "UID")
    if len(uid_bytes) not in (4, 7, 10):
        raise NFCFileError(f"unexpected UID length {len(uid_bytes)}")

    atqa_wire = (0, 0)
    if fields.get("ATQA"):
        raw_atqa = _parse_hex_bytes(fields["ATQA"], "ATQA")
        if len(raw_atqa) != 2:
            raise NFCFileError(f"ATQA must be 2 bytes, got {len(raw_atqa)}")
        # Reverse back from Flipper file order to wire order.
        atqa_wire = (raw_atqa[1], raw_atqa[0])

    sak_byte = 0
    if fields.get("SAK"):
        raw_sak = _parse_hex_bytes(fields["SAK"], "SAK")
        if len(raw_sak) != 1:
            raise NFCFileError(f"SAK must be 1 byte, got {len(raw_sak)}")
        sak_byte = raw_sak[0]

    return NFCDevice(
        uid_bytes=uid_bytes,
        atqa_wire=atqa_wire,
        sak_byte=sak_byte,
        device_type=fields["Device type"],
        mifare_type=fields.get("Mifare Classic type"),
        blocks=blocks,
    )


def format_device(device: NFCDevice) -> str:
    """Format an `NFCDevice` as Flipper Zero `.nfc` Version 4 text."""
    lines = [
        f"Filetype: {FILETYPE}",
        f"Version: {VERSION}",
        f"Device type: {device.resolved_device_type}",
        "UID: " + " ".join(f"{b:02X}" for b in device.uid_bytes),
        f"ATQA: {device.atqa_wire[1]:02X} {device.atqa_wire[0]:02X}",
        f"SAK: {device.sak_byte:02X}",
    ]
    if device.resolved_device_type == "Mifare Classic" and device.blocks:
        mtype = device.resolved_mifare_type or "1K"
        lines.append(f"Mifare Classic type: {mtype}")
        lines.append("Data format version: 2")
        for idx in sorted(device.blocks):
            data = device.blocks[idx]
            if data is None:
                lines.append(f"Block {idx}: {UNKNOWN_BLOCK}")
            else:
                lines.append(f"Block {idx}: " + " ".join(f"{b:02X}" for b in data))
    return "\n".join(lines) + "\n"


def load(path: str) -> NFCDevice:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return parse(fh.read())
    except UnicodeDecodeError:
        raise NFCFileError("not a text file")


def save(device: NFCDevice, path: str, overwrite: bool = False) -> None:
    """Write the `.nfc` file. Raises FileExistsError unless overwrite=True."""
    with open(path, "w" if overwrite else "x", encoding="utf-8") as fh:
        fh.write(format_device(device))
