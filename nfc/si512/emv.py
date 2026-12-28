"""Contactless EMV card reader built on top of IsoDep and BER-TLV."""

from __future__ import annotations

import datetime
import os
from dataclasses import dataclass

from .isodep import IsoDep, IsoDepError
from .tlv import TLVError, TLVNode, find_all_tags, find_tag, parse_dol, parse_tlv

SELECT_PPSE_APDU = bytes.fromhex("00A404000E325041592E5359532E444446303100")

# Sensitive EMV tags redacted by default when formatting raw TLV output.
SENSITIVE_EMV_TAGS: frozenset[int] = frozenset({0x57, 0x5A})


def mask_pan(pan: str) -> str:
    """Mask a PAN keeping the first 6 (BIN) and last 4 digits, grouped by 4."""
    digits = "".join(ch for ch in pan if ch.isdigit())
    if len(digits) <= 10:
        return "*" * max(0, len(digits) - 4) + digits[-4:]
    masked = digits[:6] + ("*" * (len(digits) - 10)) + digits[-4:]
    return " ".join(masked[i : i + 4] for i in range(0, len(masked), 4))


def format_expiry(yymm: str | None) -> str | None:
    """Convert EMV ``YYMM`` expiry string into ``MM/YY``."""
    if not yymm or len(yymm) < 4:
        return None
    return f"{yymm[2:4]}/{yymm[:2]}"


def _bcd_date_yymmdd(date: datetime.date | None = None) -> bytes:
    d = date or datetime.date.today()
    return bytes.fromhex(d.strftime("%y%m%d"))


def _fit_bytes(raw: bytes, length: int) -> bytes:
    if len(raw) == length:
        return raw
    if len(raw) > length:
        return raw[:length]
    return raw.rjust(length, b"\x00")


def _bcd_amount(amount_cents: int) -> bytes:
    if amount_cents < 0 or amount_cents > 999_999_999_999:
        raise ValueError(f"amount_cents out of 12-digit BCD range: {amount_cents}")
    return bytes.fromhex(f"{amount_cents:012d}")


def build_pdol_data(
    pdol_raw: bytes,
    *,
    amount_cents: int = 0,
    country_code: int = 0x0356,
    currency_code: int = 0x0356,
    ttq: bytes = b"\x36\x00\x40\x00",
    unpredictable_number: bytes | None = None,
    date: datetime.date | None = None,
) -> bytes:
    """Build a PDOL payload matching tag ``9F38`` entries (default amount = 0)."""
    un = os.urandom(4) if unpredictable_number is None else unpredictable_number
    defaults: dict[int, bytes] = {
        0x9F66: ttq,
        0x9F02: _bcd_amount(amount_cents),
        0x9F03: b"\x00" * 6,  # Amount, Other = 0
        0x9F1A: country_code.to_bytes(2, "big"),
        0x5F2A: currency_code.to_bytes(2, "big"),
        0x95: b"\x00" * 5,    # Terminal Verification Results
        0x9A: _bcd_date_yymmdd(date),
        0x9C: b"\x00",        # Transaction Type
        0x9F37: un,           # Unpredictable Number
        0x9F35: b"\x22",      # Terminal Type
        0x9F45: b"\x00\x00",
        0x9F34: b"\x00\x00\x00",
    }
    out = bytearray()
    for tag, length in parse_dol(pdol_raw):
        val = defaults.get(tag, b"\x00" * length)
        out.extend(_fit_bytes(val, length))
    return bytes(out)


def parse_afl(afl_bytes: bytes) -> list[AFLEntry]:
    """Parse Application File Locator (tag ``94``) into 4-byte :class:`AFLEntry` items."""
    entries: list[AFLEntry] = []
    for i in range(0, len(afl_bytes) - (len(afl_bytes) % 4), 4):
        sfi = (afl_bytes[i] >> 3) & 0x1F
        first_rec = afl_bytes[i + 1]
        last_rec = afl_bytes[i + 2]
        oda_count = afl_bytes[i + 3]
        if sfi > 0 and 0 < first_rec <= last_rec:
            entries.append(
                AFLEntry(
                    sfi=sfi,
                    first_record=first_rec,
                    last_record=last_rec,
                    offline_auth_records=oda_count,
                )
            )
    return entries


def parse_track2(raw: bytes) -> tuple[str | None, str | None]:
    """Extract ``(pan, expiry_yymm)`` from EMV Track 2 Equivalent Data (tag ``57``)."""
    text = raw.hex().upper().rstrip("F")
    if "D" not in text:
        return None, None
    pan, rest = text.split("D", 1)
    expiry = rest[:4] if len(rest) >= 4 and rest[:4].isdigit() else None
    return (pan if pan.isdigit() else None), expiry


def _decode_ascii_label(raw: bytes | None) -> str | None:
    if not raw:
        return None
    text = raw.decode("ascii", errors="replace").strip()
    return text or None


@dataclass(frozen=True)
class EMVApplication:
    """One payment application discovered in the card's PPSE directory."""

    aid: bytes
    label: str | None = None
    priority: int | None = None

    @property
    def aid_hex(self) -> str:
        return self.aid.hex().upper()


@dataclass(frozen=True)
class AFLEntry:
    """One 4-byte Application File Locator entry pointing to readable EMV records."""

    sfi: int
    first_record: int
    last_record: int
    offline_auth_records: int


@dataclass
class EMVCardData:
    """Public metadata extracted from a contactless EMV payment card."""

    applications: list[EMVApplication]
    selected_aid: str | None = None
    app_label: str | None = None
    preferred_name: str | None = None
    pan: str | None = None
    expiry_yymm: str | None = None
    effective_yymm: str | None = None
    cardholder_name: str | None = None
    issuer_country_code: str | None = None
    pan_sequence: str | None = None
    aip: bytes | None = None
    afl: list[AFLEntry] | None = None
    tlv_nodes: list[TLVNode] | None = None

    @property
    def masked_pan(self) -> str | None:
        return mask_pan(self.pan) if self.pan else None

    @property
    def expiry_formatted(self) -> str | None:
        return format_expiry(self.expiry_yymm)

    @property
    def effective_formatted(self) -> str | None:
        return format_expiry(self.effective_yymm)


def _extract_fields_from_tlv(nodes: list[TLVNode], result: EMVCardData) -> None:
    if result.app_label is None:
        n = find_tag(nodes, 0x50)
        if n:
            result.app_label = _decode_ascii_label(n.value)

    if result.preferred_name is None:
        n = find_tag(nodes, 0x9F12)
        if n:
            result.preferred_name = _decode_ascii_label(n.value)

    if result.pan is None:
        n = find_tag(nodes, 0x5A)
        if n:
            pan = n.value.hex().upper().rstrip("F")
            if pan.isdigit():
                result.pan = pan

    if result.expiry_yymm is None:
        n = find_tag(nodes, 0x5F24)
        if n:
            exp = n.value.hex().upper()[:4]
            if len(exp) == 4 and exp.isdigit():
                result.expiry_yymm = exp

    if result.effective_yymm is None:
        n = find_tag(nodes, 0x5F25)
        if n:
            eff = n.value.hex().upper()[:4]
            if len(eff) == 4 and eff.isdigit():
                result.effective_yymm = eff

    if result.cardholder_name is None:
        n = find_tag(nodes, 0x5F20)
        if n:
            name = _decode_ascii_label(n.value)
            if name and name != "/":
                result.cardholder_name = name

    if result.issuer_country_code is None:
        n = find_tag(nodes, 0x5F28)
        if n:
            result.issuer_country_code = n.value.hex().upper()

    if result.pan_sequence is None:
        n = find_tag(nodes, 0x5F34)
        if n:
            result.pan_sequence = n.value.hex().upper()

    t2 = find_tag(nodes, 0x57)
    if t2:
        t2_pan, t2_exp = parse_track2(t2.value)
        if result.pan is None and t2_pan:
            result.pan = t2_pan
        if result.expiry_yymm is None and t2_exp:
            result.expiry_yymm = t2_exp


class EMVReader:
    """High-level contactless EMV reader using an active :class:`IsoDep` session."""

    def __init__(
        self,
        isodep: IsoDep,
        *,
        amount_cents: int = 0,
        country_code: int = 0x0356,
        currency_code: int = 0x0356,
    ):
        self.isodep = isodep
        self.amount_cents = amount_cents
        self.country_code = country_code
        self.currency_code = currency_code

    def select_ppse(self) -> tuple[list[EMVApplication], list[TLVNode]]:
        """Send ``SELECT PPSE`` (``2PAY.SYS.DDF01``) and parse listed applications."""
        data, sw1, sw2 = self.isodep.transceive_apdu(SELECT_PPSE_APDU)
        if (sw1, sw2) != (0x90, 0x00) or not data:
            return [], []

        nodes = parse_tlv(data)
        apps: list[EMVApplication] = []
        for tmpl in find_all_tags(nodes, 0x61):
            aid_node = find_tag([tmpl], 0x4F)
            if aid_node is None or not aid_node.value:
                continue
            lbl_node = find_tag([tmpl], 0x50)
            prio_node = find_tag([tmpl], 0x87)
            apps.append(
                EMVApplication(
                    aid=aid_node.value,
                    label=_decode_ascii_label(lbl_node.value) if lbl_node else None,
                    priority=prio_node.value[0] if prio_node and prio_node.value else None,
                )
            )
        apps.sort(key=lambda a: (a.priority if a.priority is not None else 99))
        return apps, nodes

    def select_aid(self, aid: bytes) -> tuple[list[TLVNode], int, int]:
        """Select a payment application by AID and parse its FCI response."""
        apdu = bytes([0x00, 0xA4, 0x04, 0x00, len(aid)]) + aid + b"\x00"
        data, sw1, sw2 = self.isodep.transceive_apdu(apdu)
        if (sw1, sw2) != (0x90, 0x00) or not data:
            return [], sw1, sw2
        return parse_tlv(data), sw1, sw2

    def get_processing_options(self, pdol_raw: bytes | None = None) -> tuple[bytes | None, list[AFLEntry], list[TLVNode]]:
        """Send ``GPO`` (``80 A8``) using PDOL values and parse AIP/AFL."""
        pdol_data = (
            build_pdol_data(
                pdol_raw,
                amount_cents=self.amount_cents,
                country_code=self.country_code,
                currency_code=self.currency_code,
            )
            if pdol_raw
            else b""
        )
        cmd_data = bytes([0x83, len(pdol_data)]) + pdol_data
        apdu = bytes([0x80, 0xA8, 0x00, 0x00, len(cmd_data)]) + cmd_data + b"\x00"
        data, sw1, sw2 = self.isodep.transceive_apdu(apdu)
        if (sw1, sw2) != (0x90, 0x00) or not data:
            return None, [], []

        nodes = parse_tlv(data)
        fmt1 = find_tag(nodes, 0x80)
        if fmt1 and len(fmt1.value) >= 2:
            aip = fmt1.value[:2]
            afl = parse_afl(fmt1.value[2:])
            return aip, afl, nodes

        aip_node = find_tag(nodes, 0x82)
        afl_node = find_tag(nodes, 0x94)
        aip = aip_node.value if aip_node else None
        afl = parse_afl(afl_node.value) if afl_node else []
        return aip, afl, nodes

    def read_record(self, sfi: int, record: int) -> list[TLVNode]:
        """Read one EMV record via ``READ RECORD`` (``00 B2``) and parse its BER-TLV."""
        p2 = ((sfi & 0x1F) << 3) | 0x04
        apdu = bytes([0x00, 0xB2, record & 0xFF, p2, 0x00])
        data, sw1, sw2 = self.isodep.transceive_apdu(apdu)
        if (sw1, sw2) != (0x90, 0x00) or not data:
            return []
        try:
            return parse_tlv(data)
        except TLVError:
            return []

    def read_card(self, *, aid: bytes | None = None) -> EMVCardData:
        """Run the full contactless EMV read sequence: PPSE → SELECT AID → GPO → READ RECORD."""
        apps, ppse_nodes = self.select_ppse()
        all_nodes: list[TLVNode] = list(ppse_nodes)
        result = EMVCardData(applications=apps, tlv_nodes=all_nodes)

        target_aid = aid
        if target_aid is None and apps:
            target_aid = apps[0].aid
            result.app_label = apps[0].label

        if target_aid is None:
            return result

        result.selected_aid = target_aid.hex().upper()
        fci_nodes, _, _ = self.select_aid(target_aid)
        all_nodes.extend(fci_nodes)
        _extract_fields_from_tlv(fci_nodes, result)

        pdol_node = find_tag(fci_nodes, 0x9F38)
        aip, afl, gpo_nodes = self.get_processing_options(pdol_node.value if pdol_node else None)
        result.aip = aip
        result.afl = afl
        all_nodes.extend(gpo_nodes)
        _extract_fields_from_tlv(gpo_nodes, result)

        for entry in afl:
            for rec_num in range(entry.first_record, entry.last_record + 1):
                try:
                    rec_nodes = self.read_record(entry.sfi, rec_num)
                except IsoDepError:
                    break
                all_nodes.extend(rec_nodes)
                _extract_fields_from_tlv(rec_nodes, result)

        return result
