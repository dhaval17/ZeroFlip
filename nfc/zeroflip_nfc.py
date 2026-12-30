#!/usr/bin/env python3
"""ZeroFlip NFC: read and inspect 13.56 MHz cards using the HW-147C (Si512).

    ./zeroflip_nfc.py info
    ./zeroflip_nfc.py scan
    ./zeroflip_nfc.py read --save transit
    ./zeroflip_nfc.py dump-mifare --save lab-card
    ./zeroflip_nfc.py read-ntag
    ./zeroflip_nfc.py emv                  # masked PAN/Track 2 by default
    ./zeroflip_nfc.py pos --amount 1.00 --currency USD  # offline POS test
    ./zeroflip_nfc.py probe                # ISO-DEP / PPSE / NDEF / DESFire
    ./zeroflip_nfc.py list
    ./zeroflip_nfc.py show lab-card

Supports the red HW-147C V0.0.1 (Si512) board often sold as a "PN532 NFC V3".
It sits at I2C address 0x28 (not 0x24) and requires ControlReg=0x10 (Initiator
mode) before transmitting. Built on the pure-Python `si512` driver vendored
from hw147c-si512-rpi.
"""

from __future__ import annotations

import argparse
from decimal import Decimal, InvalidOperation
import math
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import nfcfile                                                # noqa: E402
from si512 import (                                           # noqa: E402
    DEFAULT_I2C_ADDRESS,
    EMVReader,
    IsoDep,
    IsoDepError,
    RX_GAIN_33DB,
    RX_GAIN_38DB,
    RX_GAIN_43DB,
    RX_GAIN_48DB,
    SENSITIVE_EMV_TAGS,
    Si512,
    find_all_tags,
    find_tag,
    format_tlv,
    parse_tlv,
)
from si512.tlv import TLVError                                # noqa: E402
from si512.emv import SELECT_PPSE_APDU                        # noqa: E402
from si512.cards import is_mifare_classic_trailer             # noqa: E402
from si512.registers import DEFAULT_MIFARE_KEY                # noqa: E402

CARDS_DIR = os.path.join(HERE, "cards")

GAIN_MAP = {
    33: RX_GAIN_33DB,
    38: RX_GAIN_38DB,
    43: RX_GAIN_43DB,
    48: RX_GAIN_48DB,
}

POS_CURRENCIES: dict[str, tuple[int, int]] = {
    "USD": (0x0840, 0x0840),
    "INR": (0x0356, 0x0356),
    "EUR": (0x0978, 0x0276),
    "GBP": (0x0826, 0x0826),
}

CID_TYPES: dict[int, str] = {
    0x00: "AAC (Transaction Declined)",
    0x40: "TC (Offline Approved)",
    0x80: "ARQC (Online Authorization Requested)",
    0xC0: "RFU",
}

SELECT_NDEF_APDU = bytes.fromhex("00A4040007D276000085010100")
DESFIRE_GET_VERSION_APDU = bytes.fromhex("9060000000")
DESFIRE_GET_APPS_APDU = bytes.fromhex("906A000000")
DESFIRE_NEXT_FRAME_APDU = bytes.fromhex("90AF000000")


def card_path(name: str, directory: str = CARDS_DIR) -> str:
    stem = name[:-4] if name.endswith(".nfc") else name
    return os.path.join(directory, stem + ".nfc")


def _parse_key(hex_str: str) -> bytes:
    cleaned = hex_str.replace(":", "").replace(" ", "")
    try:
        raw = bytes.fromhex(cleaned)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Invalid hex key: {exc}")
    if len(raw) != 6:
        raise argparse.ArgumentTypeError("MIFARE Classic key must be 6 bytes (12 hex digits)")
    return raw


def _fmt_ascii(data: bytes) -> str:
    return "".join(chr(b) if 32 <= b < 127 else "." for b in data)


def open_reader(args: argparse.Namespace) -> Si512:
    rx_gain = GAIN_MAP[args.gain]
    try:
        if args.mode == "spi":
            bus = 0 if args.bus is None else args.bus
            return Si512.from_spi(
                bus=bus, device=args.device, max_speed_hz=args.speed, rx_gain=rx_gain
            )
        bus = 1 if args.bus is None else args.bus
        return Si512.from_i2c(bus=bus, address=args.address, rx_gain=rx_gain)
    except ImportError as exc:
        pkg = "python3-spidev" if args.mode == "spi" else "python3-smbus2"
        raise RuntimeError(f"Missing dependency ({exc}). Install with: sudo apt install {pkg}")
    except OSError as exc:
        raise RuntimeError(
            f"Cannot open NFC reader ({args.mode}, bus={args.bus}): {exc}\n"
            "Check that I2C is enabled (NFC -> Enable I2C), SW1 is set to 1=ON 2=OFF, "
            "and `i2cdetect -y 1` shows 0x28."
        )


def _save_device(device: nfcfile.NFCDevice, name: str, force: bool, directory: str = CARDS_DIR) -> int:
    os.makedirs(directory, exist_ok=True)
    target = card_path(name, directory)
    try:
        nfcfile.save(device, target, overwrite=force)
    except FileExistsError:
        print(f"{target} already exists; pass --force to replace it.", file=sys.stderr)
        return 1
    print(f"Saved {target}")
    return 0


def cmd_info(args: argparse.Namespace) -> int:
    try:
        with open_reader(args) as reader:
            info = reader.self_test()
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 1
    for key, value in info.items():
        print(f"  {key:16s}: {value}")
    ok = bool(info["initiator_mode"] and info["antenna_on"] and info["crc_ok"])
    if not ok:
        print("\nSelf-test FAILED — check wiring, 3.3V power, and SW1 DIP switch.", file=sys.stderr)
        return 1
    print("\nSelf-test PASSED.")
    return 0


def cmd_scan(args: argparse.Namespace) -> int:
    try:
        with open_reader(args) as reader:
            info = reader.self_test()
            print(
                f"Si512 ready | {info['transport']} | Version={info['version']} "
                f"| CRC_OK={info['crc_ok']}"
            )
            print("Hold an NFC card, fob, or tag flat on the red antenna... Ctrl-C to stop.\n",
                  flush=True)
            last_uid = None
            last_seen = 0.0
            deadline = time.monotonic() + args.seconds if args.seconds > 0 else None
            try:
                while deadline is None or time.monotonic() < deadline:
                    card = reader.read_card(wake_all=args.wake_all)
                    now = time.monotonic()
                    if card is not None:
                        if card.uid != last_uid or (now - last_seen) > 1.5:
                            print(f"  UID : {card.uid}  (int: {card.uid_int})")
                            print(f"  Type: {card.card_type} | ATQA: {card.atqa} | SAK: {card.sak}\n",
                                  flush=True)
                        last_uid = card.uid
                        last_seen = now
                        reader.halt()
                    elif last_uid is not None and (now - last_seen) > 0.8:
                        last_uid = None
                    time.sleep(args.interval)
            except KeyboardInterrupt:
                print("\nStopped.")
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


def cmd_read(args: argparse.Namespace) -> int:
    try:
        with open_reader(args) as reader:
            print(f"Waiting up to {args.seconds}s for an NFC card... Ctrl-C to stop.", flush=True)
            deadline = time.monotonic() + args.seconds
            card = None
            try:
                while time.monotonic() < deadline:
                    card = reader.read_card(wake_all=args.wake_all)
                    if card is not None:
                        reader.halt()
                        break
                    time.sleep(args.interval)
            except KeyboardInterrupt:
                print("\nStopped.")
                return 1
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 1

    if card is None:
        print("No NFC card detected before timeout.", file=sys.stderr)
        return 1

    print(f"\n  UID : {card.uid}  (int: {card.uid_int})")
    print(f"  Type: {card.card_type} | ATQA: {card.atqa} | SAK: {card.sak}")
    if args.save:
        return _save_device(nfcfile.NFCDevice.from_card(card), args.save, args.force)
    return 0


def _dump_mifare_blocks(reader: Si512, card, key: bytes, use_key_b: bool) -> dict[int, bytes | None]:
    blocks: dict[int, bytes | None] = {}
    sectors_ok = 0
    blocks_ok = 0
    print(f"\n[CARD] UID: {card.uid} ({card.uid_int}) | {card.card_type}\n")

    for sector in range(16):
        first = sector * 4
        if not reader.auth_key(first, key, card.uid_bytes, use_key_b=use_key_b):
            print(f"  Sector {sector:2d}: AUTH FAILED")
            for b in range(first, first + 4):
                blocks[b] = None
            reader.stop_crypto()
            reselect = reader.read_card(wake_all=True)
            if reselect is None or reselect.uid != card.uid:
                print("  Card moved during dump; remaining sectors marked unreadable.")
                for rem in range(first + 4, 64):
                    blocks[rem] = None
                break
            continue

        sectors_ok += 1
        print(f"  --- Sector {sector:2d} ---")
        for b in range(first, first + 4):
            data = reader.read_block(b)
            blocks[b] = data
            if data is None:
                print(f"    Block {b:2d}: <read failed>")
            else:
                blocks_ok += 1
                tag = " [TRAILER]" if is_mifare_classic_trailer(b) else (" [UID]" if b == 0 else "")
                print(f"    Block {b:2d}: {data.hex(' ').upper()}  |{_fmt_ascii(data)}|{tag}")

    print(f"\nSummary: {sectors_ok}/16 sectors authenticated, {blocks_ok}/64 blocks read.")
    return blocks


def cmd_dump_mifare(args: argparse.Namespace) -> int:
    try:
        with open_reader(args) as reader:
            print("Tap a MIFARE Classic 1K card flat on the red antenna... Ctrl-C to stop.", flush=True)
            deadline = time.monotonic() + args.seconds
            try:
                while time.monotonic() < deadline:
                    card = reader.read_card(wake_all=True)
                    if card is None:
                        time.sleep(args.interval)
                        continue
                    if card.sak_byte != 0x08:
                        print(f"  [SKIP] UID={card.uid} | SAK={card.sak} ({card.card_type})")
                        reader.halt()
                        time.sleep(0.5)
                        continue
                    blocks = _dump_mifare_blocks(reader, card, args.key, args.key_b)
                    reader.stop_crypto()
                    reader.halt()
                    if args.save:
                        return _save_device(
                            nfcfile.NFCDevice.from_card(card, blocks),
                            args.save,
                            args.force,
                        )
                    return 0
            except KeyboardInterrupt:
                print("\nStopped.")
                return 1
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 1

    print("No MIFARE Classic 1K card detected before timeout.", file=sys.stderr)
    return 1


def cmd_read_ntag(args: argparse.Namespace) -> int:
    try:
        with open_reader(args) as reader:
            print("Tap an NTAG21x / MIFARE Ultralight tag on the antenna... Ctrl-C to stop.", flush=True)
            deadline = time.monotonic() + args.seconds
            try:
                while time.monotonic() < deadline:
                    card = reader.read_card(wake_all=args.wake_all)
                    if card is None:
                        time.sleep(args.interval)
                        continue
                    print(f"\n  Tag: {card.uid} | {card.card_type}")
                    for start_page in (4, 8, 12):
                        chunk = reader.read_page(start_page)
                        if chunk is None:
                            print(f"  Pages {start_page:2d}-{start_page + 3:2d}: <read failed>")
                            break
                        for offset in range(4):
                            page = chunk[offset * 4:(offset + 1) * 4]
                            print(
                                f"  Page {start_page + offset:2d}: "
                                f"{page.hex(' ').upper()}  |{_fmt_ascii(page)}|"
                            )
                    reader.halt()
                    if args.save:
                        return _save_device(nfcfile.NFCDevice.from_card(card), args.save, args.force)
                    return 0
            except KeyboardInterrupt:
                print("\nStopped.")
                return 1
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 1

    print("No NTAG / Ultralight tag detected before timeout.", file=sys.stderr)
    return 1


def cmd_emv(args: argparse.Namespace) -> int:
    masked = not args.unmasked
    continuous = args.continuous
    pause_s = args.pause
    try:
        with open_reader(args) as reader:
            mode_note = (
                f"Continuous mode ({pause_s:g}s pause between reads) — Ctrl-C to stop.\n"
                if continuous
                else "Hold a contactless EMV card flat on the red antenna... Ctrl-C to stop.\n"
            )
            print(
                f"{mode_note}"
                f"(PAN/Track 2 {'masked' if masked else 'UNMASKED — keep output private'})\n",
                flush=True,
            )
            deadline = None if continuous else time.monotonic() + args.seconds
            try:
                while deadline is None or time.monotonic() < deadline:
                    card = reader.read_card(wake_all=True)
                    if card is None:
                        time.sleep(args.interval)
                        continue
                    if card.sak_byte != 0x20:
                        print(f"  [SKIP] UID={card.uid} | SAK={card.sak} ({card.card_type})", flush=True)
                        reader.halt()
                        time.sleep(0.5)
                        continue
                    print(f"  [CARD] UID={card.uid} | SAK={card.sak} | {card.card_type}")
                    iso = IsoDep(reader)
                    try:
                        ats = iso.activate()
                        print(f"  ATS          : {ats.raw.hex(' ').upper()} (FSC={ats.fsc}B, FWI={ats.fwi})")
                        emv = EMVReader(iso).read_card()
                        print(f"  Selected AID : {emv.selected_aid or 'n/a'}")
                        print(f"  Label        : {emv.preferred_name or emv.app_label or 'n/a'}")
                        print(f"  PAN          : {(emv.masked_pan if masked else emv.pan) or 'n/a'}")
                        print(f"  Expiry       : {emv.expiry_formatted or 'n/a'}")
                        if emv.effective_formatted:
                            print(f"  Effective    : {emv.effective_formatted}")
                        if emv.cardholder_name:
                            print(f"  Name         : {emv.cardholder_name}")
                        if emv.issuer_country_code:
                            print(f"  Country Code : {emv.issuer_country_code}")
                        if emv.pan_sequence:
                            print(f"  PAN Seq      : {emv.pan_sequence}")
                        if emv.aip:
                            print(f"  AIP          : {emv.aip.hex(' ').upper()}")
                        if emv.afl:
                            afl = ", ".join(
                                f"SFI {e.sfi} rec {e.first_record}-{e.last_record}" for e in emv.afl
                            )
                            print(f"  AFL          : {afl}")
                        if args.tlv and emv.tlv_nodes:
                            redact = set(SENSITIVE_EMV_TAGS) if masked else None
                            print("\nTLV Dump:")
                            print(format_tlv(emv.tlv_nodes, redact_tags=redact))
                        if not continuous:
                            return 0
                        print("\n" + "-" * 52 + "\n", flush=True)
                    except IsoDepError as exc:
                        print(f"  [RETRY] {exc} — hold card flat and steady...", flush=True)
                        reader.halt()
                        time.sleep(0.25)
                        continue
                    finally:
                        iso.deselect()
                    if pause_s > 0:
                        time.sleep(pause_s)
            except KeyboardInterrupt:
                print("\nStopped.")
                return 1
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 1

    print("No EMV card detected before timeout.", file=sys.stderr)
    return 1


def _parse_pause(text: str) -> float:
    try:
        val = float(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Invalid pause {text!r}: {exc}")
    if not math.isfinite(val) or val < 0:
        raise argparse.ArgumentTypeError("Pause must be a finite number >= 0 seconds.")
    return val


def _parse_amount(text: str) -> Decimal:
    try:
        amount = Decimal(text)
    except InvalidOperation as exc:
        raise argparse.ArgumentTypeError(f"Invalid amount {text!r}: {exc}")
    if amount < 0:
        raise argparse.ArgumentTypeError("Amount cannot be negative.")
    cents = amount * 100
    if cents != cents.to_integral_value():
        raise argparse.ArgumentTypeError("Amount supports at most 2 decimal places.")
    if int(cents) > 999_999_999_999:
        raise argparse.ArgumentTypeError("Amount exceeds 12-digit BCD limit.")
    return amount


def cmd_pos(args: argparse.Namespace) -> int:
    masked = not args.unmasked
    amount_cents = int((args.amount * 100).to_integral_exact())
    currency_code, country_code = POS_CURRENCIES[args.currency]
    print("=" * 60)
    print("  SIMULATED OFFLINE POS TEST  (NO REAL PAYMENT / NO CHARGE)")
    print(
        f"  Requested Amount : {args.amount:.2f} {args.currency} "
        f"(9F02={amount_cents:012d}, 5F2A={currency_code:04X})"
    )
    print("=" * 60)
    print(
        "Tap your contactless card flat on the red antenna... Ctrl-C to stop.\n"
        f"(PAN/Track 2 {'masked' if masked else 'UNMASKED — keep output private'})\n"
        "Note: non-zero GPO typically increments the card's ATC (9F36) by 1.\n",
        flush=True,
    )
    try:
        with open_reader(args) as reader:
            deadline = time.monotonic() + args.seconds
            try:
                while time.monotonic() < deadline:
                    card = reader.read_card(wake_all=True)
                    if card is None:
                        time.sleep(args.interval)
                        continue
                    if card.sak_byte != 0x20:
                        print(f"  [SKIP] UID={card.uid} | SAK={card.sak} ({card.card_type})")
                        reader.halt()
                        time.sleep(0.5)
                        continue
                    iso = IsoDep(reader)
                    try:
                        ats = iso.activate()
                        emv = EMVReader(
                            iso,
                            amount_cents=amount_cents,
                            country_code=country_code,
                            currency_code=currency_code,
                        ).read_card()
                        pan_out = emv.masked_pan if masked else emv.pan
                        print("\n[SIMULATED TERMINAL RECEIPT — OFFLINE ONLY]")
                        print(f"  Card UID    : {card.uid}")
                        print(f"  ATS         : {ats.raw.hex(' ').upper()} (FSC={ats.fsc}B, FWI={ats.fwi})")
                        print(f"  Application : {emv.preferred_name or emv.app_label or 'n/a'} ({emv.selected_aid or 'n/a'})")
                        print(f"  PAN         : {pan_out or 'n/a'}")
                        print(f"  Expiry      : {emv.expiry_formatted or 'n/a'}")
                        print(f"  Amount      : {args.amount:.2f} {args.currency}")

                        nodes = emv.tlv_nodes or []
                        cid_node = find_tag(nodes, 0x9F27)
                        ac_node = find_tag(nodes, 0x9F26)
                        atc_node = find_tag(nodes, 0x9F36)
                        iad_node = find_tag(nodes, 0x9F10)
                        ctq_node = find_tag(nodes, 0x9F6C)

                        print("\n[CARD CRYPTOGRAM RESPONSE]")
                        if cid_node and cid_node.value:
                            cid_val = cid_node.value[0]
                            cid_desc = CID_TYPES.get(cid_val & 0xC0, "Unknown")
                            print(f"  CID (9F27)  : 0x{cid_val:02X} — {cid_desc}")
                        else:
                            print("  CID (9F27)  : not returned in GPO (common if card requires GENERATE AC)")
                        if ac_node:
                            print(f"  AC  (9F26)  : {ac_node.value.hex(' ').upper()}")
                        if atc_node:
                            atc_int = int.from_bytes(atc_node.value, "big")
                            print(f"  ATC (9F36)  : {atc_node.value.hex(' ').upper()} (tx #{atc_int})")
                        if iad_node:
                            print(f"  IAD (9F10)  : {iad_node.value.hex(' ').upper()}")
                        if ctq_node:
                            print(f"  CTQ (9F6C)  : {ctq_node.value.hex(' ').upper()}")

                        print("\n  Status: STOPPED OFFLINE (no bank/acquirer contacted).")
                        if args.tlv and nodes:
                            redact = set(SENSITIVE_EMV_TAGS) if masked else None
                            print("\nTLV Dump:")
                            print(format_tlv(nodes, redact_tags=redact))
                        return 0
                    except IsoDepError as exc:
                        print(f"  [RETRY] {exc} — hold card flat and steady...")
                        reader.halt()
                        time.sleep(0.25)
                    finally:
                        iso.deselect()
            except KeyboardInterrupt:
                print("\nStopped.")
                return 1
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 1

    print("No EMV card detected before timeout.", file=sys.stderr)
    return 1


def _desfire_transceive(iso: IsoDep, apdu: bytes, max_frames: int = 8) -> tuple[list[bytes], int, int]:
    """Send a wrapped DESFire native command and collect any 0x91AF continuation frames."""
    frames: list[bytes] = []
    data, sw1, sw2 = iso.transceive_apdu(apdu)
    if data:
        frames.append(data)
    count = 1
    while (sw1, sw2) == (0x91, 0xAF) and count < max_frames:
        data, sw1, sw2 = iso.transceive_apdu(DESFIRE_NEXT_FRAME_APDU)
        if data:
            frames.append(data)
        count += 1
    return frames, sw1, sw2


def _desfire_storage_label(size_byte: int) -> str:
    n = size_byte >> 1
    exact = (size_byte & 1) == 0
    if 10 <= n <= 20:
        kb = 1 << (n - 10)
        return f"{kb} KB" if exact else f"{kb}–{kb * 2} KB"
    return f"0x{size_byte:02X}"


def _describe_sw(sw1: int, sw2: int) -> str:
    return {
        (0x90, 0x00): "OK",
        (0x91, 0x00): "OK",
        (0x91, 0xAE): "authentication required",
        (0x91, 0xAF): "more frames",
        (0x69, 0x82): "security status not satisfied",
        (0x69, 0x85): "conditions not satisfied",
        (0x6A, 0x82): "file / app not found",
        (0x6D, 0x00): "command not supported",
        (0x6E, 0x00): "class not supported",
    }.get((sw1, sw2), "")


def decode_desfire_version(frames: list[bytes]) -> dict[str, str] | None:
    """Decode NXP MIFARE DESFire GetVersion frames (HW 7B, SW 7B, UID/Batch 14B)."""
    if not frames or len(frames[0]) < 7:
        return None
    hw = frames[0]
    vendor = "NXP Semiconductors" if hw[0] == 0x04 else f"0x{hw[0]:02X}"
    if hw[1] == 0x01:
        gen = {0: "DESFire", 1: "DESFire EV1", 2: "DESFire EV2", 3: "DESFire EV3"}.get(
            hw[3], f"DESFire (major {hw[3]})"
        )
        chip = f"MIFARE {gen} (subtype 0x{hw[2]:02X})"
    else:
        chip = f"type 0x{hw[1]:02X}, subtype 0x{hw[2]:02X}"
    proto = "ISO/IEC 14443-4" if hw[6] == 0x05 else f"0x{hw[6]:02X}"
    out: dict[str, str] = {
        "Vendor": f"{vendor} (0x{hw[0]:02X})",
        "Chip": chip,
        "HW": f"v{hw[3]}.{hw[4]}",
        "Storage": _desfire_storage_label(hw[5]),
        "Protocol": proto,
    }
    if len(frames) >= 2 and len(frames[1]) >= 7:
        sw = frames[1]
        out["SW"] = f"v{sw[3]}.{sw[4]}"
        if sw[5] != hw[5]:
            out["SW Storage"] = _desfire_storage_label(sw[5])
    if len(frames) >= 3 and len(frames[2]) >= 14:
        prod = frames[2]
        out["UID"] = ":".join(f"{b:02X}" for b in prod[0:7])
        out["Batch"] = prod[7:12].hex(" ").upper()
        wk = f"{prod[12]:02X}"
        yr = f"{prod[13]:02X}"
        if wk.isdigit() and yr.isdigit():
            out["Produced"] = f"Week {wk}, 20{yr}"
    return out


def cmd_probe(args: argparse.Namespace) -> int:
    try:
        with open_reader(args) as reader:
            print(
                "Tap an ISO 14443-4 card (DESFire / bank card / phone)... Ctrl-C to stop.\n"
                "(Read-only discovery: ATS, PPSE, NDEF, DESFire GetVersion/GetApplicationIDs)\n",
                flush=True,
            )
            deadline = time.monotonic() + args.seconds
            try:
                while time.monotonic() < deadline:
                    card = reader.read_card(wake_all=True)
                    if card is None:
                        time.sleep(args.interval)
                        continue
                    if card.sak_byte != 0x20:
                        print(f"  [SKIP] UID={card.uid} | SAK={card.sak} ({card.card_type})")
                        reader.halt()
                        time.sleep(0.5)
                        continue
                    print(f"  [CARD] UID={card.uid} | ATQA={card.atqa} | SAK={card.sak} | {card.card_type}")
                    iso = IsoDep(reader)
                    try:
                        ats = iso.activate()
                        print(f"  [ATS]  raw={ats.raw.hex(' ').upper()}")
                        print(
                            f"         FSCI={ats.fsci} (FSC={ats.fsc}B) | FWI={ats.fwi} "
                            f"(FWT={ats.fwt_ms:.1f}ms) | SFGI={ats.sfgi} | CID={ats.supports_cid}"
                        )
                        if ats.historical_bytes:
                            hb = ats.historical_bytes
                            print(f"         historical={hb.hex(' ').upper()}  |{_fmt_ascii(hb)}|")

                        # 1. EMV PPSE directory
                        ppse_data, sw1, sw2 = iso.transceive_apdu(SELECT_PPSE_APDU)
                        note = _describe_sw(sw1, sw2)
                        print(f"  [PPSE] SW={sw1:02X}{sw2:02X}{f' ({note})' if note else ''} | len={len(ppse_data)} bytes")
                        if (sw1, sw2) == (0x90, 0x00) and ppse_data:
                            try:
                                nodes = parse_tlv(ppse_data)
                                for app in find_all_tags(nodes, 0x61):
                                    aid = find_tag([app], 0x4F)
                                    lbl = find_tag([app], 0x50)
                                    aid_s = aid.value.hex().upper() if aid else "?"
                                    lbl_s = lbl.value.decode("ascii", "replace").strip() if lbl else ""
                                    print(f"         EMV AID: {aid_s}{f' ({lbl_s})' if lbl_s else ''}")
                            except TLVError:
                                print(f"         hex={ppse_data.hex(' ').upper()}")

                        # 2. NFC Forum Type 4 NDEF AID
                        ndef_data, sw1, sw2 = iso.transceive_apdu(SELECT_NDEF_APDU)
                        note = _describe_sw(sw1, sw2)
                        print(f"  [NDEF] SW={sw1:02X}{sw2:02X}{f' ({note})' if note else ''} | len={len(ndef_data)} bytes")
                        if ndef_data:
                            print(f"         hex={ndef_data.hex(' ').upper()}")

                        # 3. MIFARE DESFire GetVersion (wrapped ISO 7816-4)
                        ver_frames, sw1, sw2 = _desfire_transceive(iso, DESFIRE_GET_VERSION_APDU, max_frames=3)
                        note = _describe_sw(sw1, sw2)
                        print(
                            f"  [DESFire GetVersion] SW={sw1:02X}{sw2:02X}"
                            f"{f' ({note})' if note else ''} | frames={len(ver_frames)}"
                        )
                        labels = ("HW", "SW", "UID/Batch")
                        for idx, frame in enumerate(ver_frames):
                            lbl = labels[idx] if idx < len(labels) else f"F{idx + 1}"
                            print(f"         {lbl:9s}: {frame.hex(' ').upper()}")
                        decoded = decode_desfire_version(ver_frames) if (sw1, sw2) == (0x91, 0x00) else None
                        if decoded:
                            print("         Decoded:")
                            for key, val in decoded.items():
                                print(f"           {key:10s}: {val}")

                        # 4. MIFARE DESFire GetApplicationIDs (wrapped ISO 7816-4)
                        app_frames, sw1, sw2 = _desfire_transceive(iso, DESFIRE_GET_APPS_APDU, max_frames=8)
                        raw_aids = b"".join(app_frames)
                        note = _describe_sw(sw1, sw2)
                        if (sw1, sw2) == (0x91, 0xAE):
                            print(f"  [DESFire GetAppIDs]  SW={sw1:02X}{sw2:02X} ({note})")
                        else:
                            print(
                                f"  [DESFire GetAppIDs]  SW={sw1:02X}{sw2:02X}"
                                f"{f' ({note})' if note else ''} | len={len(raw_aids)} bytes"
                            )
                            if (sw1, sw2) == (0x91, 0x00) and raw_aids and len(raw_aids) % 3 == 0:
                                aids = [raw_aids[i:i + 3].hex().upper() for i in range(0, len(raw_aids), 3)]
                                print(f"         AIDs (wire order): {', '.join(aids)}")
                            elif raw_aids:
                                print(f"         hex={raw_aids.hex(' ').upper()}")
                        return 0
                    except IsoDepError as exc:
                        print(f"  [RETRY] {exc} — hold card flat and steady...", flush=True)
                        reader.halt()
                        time.sleep(0.25)
                    finally:
                        iso.deselect()
            except KeyboardInterrupt:
                print("\nStopped.")
                return 1
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 1

    print("No ISO 14443-4 card detected before timeout.", file=sys.stderr)
    return 1


def cmd_list(args: argparse.Namespace) -> int:
    directory = args.dir
    if not os.path.isdir(directory):
        print("No saved NFC cards yet.")
        return 0
    files = sorted(f for f in os.listdir(directory) if f.endswith(".nfc"))
    if not files:
        print("No saved NFC cards yet.")
        return 0
    for filename in files:
        path = os.path.join(directory, filename)
        stem = filename[:-4]
        try:
            dev = nfcfile.load(path)
        except nfcfile.NFCFileError as exc:
            print(f"  {stem:20s}  (unreadable: {exc})")
            continue
        extra = ""
        if dev.blocks:
            readable = sum(1 for v in dev.blocks.values() if v is not None)
            extra = f"  ({readable}/{len(dev.blocks)} blocks)"
        print(f"  {stem:20s}  {dev.resolved_device_type:16s}  {dev.uid}{extra}")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    path = args.name if os.path.exists(args.name) else card_path(args.name, args.dir)
    if not os.path.exists(path):
        print(f"No saved card named {args.name!r}.", file=sys.stderr)
        return 1
    try:
        dev = nfcfile.load(path)
    except nfcfile.NFCFileError as exc:
        print(f"{path}: {exc}", file=sys.stderr)
        return 1
    print(f"  File  : {path}")
    print(f"  Type  : {dev.resolved_device_type}")
    print(f"  UID   : {dev.uid}")
    print(f"  ATQA  : {dev.atqa_wire[0]:02X} {dev.atqa_wire[1]:02X} (wire)")
    print(f"  SAK   : 0x{dev.sak_byte:02X}")
    if dev.blocks:
        readable = sum(1 for v in dev.blocks.values() if v is not None)
        print(f"  Blocks: {readable}/{len(dev.blocks)} readable")
        for idx in sorted(dev.blocks):
            data = dev.blocks[idx]
            if data is None:
                print(f"    Block {idx:2d}: <unreadable / auth failed>")
            else:
                print(f"    Block {idx:2d}: {data.hex(' ').upper()}  |{_fmt_ascii(data)}|")
    return 0


def _add_conn_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--mode", choices=("i2c", "spi"), default="i2c")
    parser.add_argument("--bus", type=int, default=None)
    parser.add_argument("--address", type=lambda s: int(s, 0), default=DEFAULT_I2C_ADDRESS)
    parser.add_argument("--device", type=int, default=0)
    parser.add_argument("--speed", type=int, default=1_000_000)
    parser.add_argument("--gain", type=int, choices=sorted(GAIN_MAP), default=43)
    parser.add_argument("--interval", type=float, default=0.08)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Read and inspect 13.56 MHz NFC cards with the HW-147C (Si512)."
    )
    subs = parser.add_subparsers(dest="command")

    info = subs.add_parser("info", help="run hardware self-test")
    _add_conn_args(info)
    info.set_defaults(func=cmd_info)

    scan = subs.add_parser("scan", help="scan NFC cards continuously")
    _add_conn_args(scan)
    scan.add_argument("-s", "--seconds", type=int, default=0)
    scan.add_argument("--wake-all", action="store_true")
    scan.set_defaults(func=cmd_scan)

    read = subs.add_parser("read", help="read one card and optionally save as .nfc")
    _add_conn_args(read)
    read.add_argument("-s", "--seconds", type=int, default=30)
    read.add_argument("--wake-all", action="store_true")
    read.add_argument("--save", default=None)
    read.add_argument("--force", action="store_true")
    read.set_defaults(func=cmd_read)

    dump = subs.add_parser("dump-mifare", help="dump a MIFARE Classic 1K card")
    _add_conn_args(dump)
    dump.add_argument("-s", "--seconds", type=int, default=30)
    dump.add_argument("--key", type=_parse_key, default=DEFAULT_MIFARE_KEY)
    dump.add_argument("--key-b", action="store_true")
    dump.add_argument("--save", default=None)
    dump.add_argument("--force", action="store_true")
    dump.set_defaults(func=cmd_dump_mifare)

    ntag = subs.add_parser("read-ntag", help="read NTAG21x / Ultralight pages 4..15")
    _add_conn_args(ntag)
    ntag.add_argument("-s", "--seconds", type=int, default=30)
    ntag.add_argument("--wake-all", action="store_true")
    ntag.add_argument("--save", default=None)
    ntag.add_argument("--force", action="store_true")
    ntag.set_defaults(func=cmd_read_ntag)

    emv = subs.add_parser("emv", help="read contactless EMV card (masked by default)")
    _add_conn_args(emv)
    emv.add_argument("-s", "--seconds", type=int, default=30)
    emv.add_argument("--continuous", action="store_true",
                     help="keep reading cards until Ctrl-C (no timeout)")
    emv.add_argument("--pause", type=_parse_pause, default=1.0,
                     help="seconds to pause between reads in --continuous mode (min 0, default 1.0)")
    emv.add_argument("--unmasked", action="store_true")
    emv.add_argument("--tlv", action="store_true")
    emv.set_defaults(func=cmd_emv)

    pos = subs.add_parser("pos", help="simulated offline EMV POS test (NO real charge)")
    _add_conn_args(pos)
    pos.add_argument("--amount", type=_parse_amount, default=Decimal("1.00"))
    pos.add_argument("--currency", type=str.upper, choices=sorted(POS_CURRENCIES), default="USD")
    pos.add_argument("-s", "--seconds", type=int, default=30)
    pos.add_argument("--unmasked", action="store_true")
    pos.add_argument("--tlv", action="store_true")
    pos.set_defaults(func=cmd_pos)

    probe = subs.add_parser("probe", help="probe ISO 14443-4 card (ATS, PPSE, NDEF, DESFire)")
    _add_conn_args(probe)
    probe.add_argument("-s", "--seconds", type=int, default=30)
    probe.set_defaults(func=cmd_probe)

    listing = subs.add_parser("list", help="list saved .nfc cards")
    listing.add_argument("--dir", default=CARDS_DIR)
    listing.set_defaults(func=cmd_list)

    show = subs.add_parser("show", help="display a saved .nfc card")
    show.add_argument("name")
    show.add_argument("--dir", default=CARDS_DIR)
    show.set_defaults(func=cmd_show)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 2
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
