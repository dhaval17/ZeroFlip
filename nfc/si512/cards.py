"""Card representation and ISO 14443A card identification helpers."""

from __future__ import annotations

from dataclasses import dataclass

_SAK_TYPES: dict[int, str] = {
    0x00: "MIFARE Ultralight / NTAG21x",
    0x04: "UID incomplete (cascade)",
    0x08: "MIFARE Classic 1K",
    0x09: "MIFARE Mini",
    0x18: "MIFARE Classic 4K",
    0x20: "MIFARE DESFire / ISO 14443-4 (or Phone NFC)",
    0x28: "JCOP / SmartCard (ISO 14443-4)",
    0x38: "MIFARE Classic 4K (emulated)",
}


def identify_card(sak: int, uid_len: int) -> str:
    """Return a human-readable card type string from its SAK byte and UID length."""
    base = _SAK_TYPES.get(sak, f"ISO 14443A (SAK=0x{sak:02X})")
    return f"{base}, {uid_len}-byte UID"


def is_mifare_classic_trailer(block: int) -> bool:
    """Return True if *block* is a sector trailer on MIFARE Classic 1K (blocks 0..63)."""
    return 0 <= block < 64 and (block % 4) == 3


@dataclass(frozen=True)
class CardInfo:
    """Metadata returned when an ISO 14443A card/tag is detected."""

    uid_bytes: tuple[int, ...]
    atqa_bytes: tuple[int, int]
    sak_byte: int

    @property
    def uid(self) -> str:
        """Colon-separated uppercase hex UID (e.g. ``'AB:36:2D:63'``)."""
        return ":".join(f"{b:02X}" for b in self.uid_bytes)

    @property
    def uid_int(self) -> int:
        """Big-endian integer representation of the UID."""
        return int.from_bytes(bytes(self.uid_bytes), byteorder="big")

    @property
    def atqa(self) -> str:
        return f"{self.atqa_bytes[0]:02X} {self.atqa_bytes[1]:02X}"

    @property
    def sak(self) -> str:
        return f"0x{self.sak_byte:02X}"

    @property
    def card_type(self) -> str:
        return identify_card(self.sak_byte, len(self.uid_bytes))

    def to_dict(self) -> dict[str, object]:
        return {
            "uid": self.uid,
            "uid_bytes": list(self.uid_bytes),
            "uid_int": self.uid_int,
            "atqa": self.atqa,
            "sak": self.sak,
            "card_type": self.card_type,
        }
