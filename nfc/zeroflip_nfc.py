#!/usr/bin/env python3
"""ZeroFlip NFC: read and inspect 13.56 MHz cards using the HW-147C (Si512).

    ./zeroflip_nfc.py info
    ./zeroflip_nfc.py scan
    ./zeroflip_nfc.py read --save transit
    ./zeroflip_nfc.py dump-mifare --save lab-card
    ./zeroflip_nfc.py read-ntag
    ./zeroflip_nfc.py emv                  # masked PAN/Track 2 by default
    ./zeroflip_nfc.py list
    ./zeroflip_nfc.py show lab-card

Supports the red HW-147C V0.0.1 (Si512) board often sold as a "PN532 NFC V3".
It sits at I2C address 0x28 (not 0x24) and requires ControlReg=0x10 (Initiator
mode) before transmitting. Built on the pure-Python `si512` driver vendored
from hw147c-si512-rpi.
"""

from __future__ import annotations

import argparse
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
    format_tlv,
)
from si512.cards import is_mifare_classic_trailer             # noqa: E402
from si512.registers import DEFAULT_MIFARE_KEY                # noqa: E402

CARDS_DIR = os.path.join(HERE, "cards")

GAIN_MAP = {
    33: RX_GAIN_33DB,
    38: RX_GAIN_38DB,
    43: RX_GAIN_43DB,
    48: RX_GAIN_48DB,
}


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
    try:
        with open_reader(args) as reader:
            print(
                "Hold a contactless EMV card flat on the red antenna... Ctrl-C to stop.\n"
                f"(PAN/Track 2 {'masked' if masked else 'UNMASKED — keep output private'})\n",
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
    emv.add_argument("--unmasked", action="store_true")
    emv.add_argument("--tlv", action="store_true")
    emv.set_defaults(func=cmd_emv)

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
