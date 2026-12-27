#!/usr/bin/env python3
"""ZeroFlip RFID: read 125 kHz EM4100 cards with an RDM6300.

    ./zeroflip_rfid.py read                  # wait for one card
    ./zeroflip_rfid.py read --save office    # and keep it as cards/office.rfid
    ./zeroflip_rfid.py watch                 # every card, as it is presented
    ./zeroflip_rfid.py list                  # saved cards
    ./zeroflip_rfid.py show office           # one saved card

Reading only: the RDM6300 has no way to write a card. It hears EM4100 cards
and nothing else - not HID or Indala at 125 kHz, and not NFC, which is a
different radio altogether. Listing and showing saved cards need no hardware.
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import em4100  # noqa: E402
import rdm6300  # noqa: E402
import rfidfile  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
CARDS_DIR = os.path.join(HERE, "cards")
SUFFIX = ".rfid"

#: After the first message, how long to keep listening for the rest of the
#: burst, so a second card held at the same time is noticed.
SETTLE_SECONDS = 0.5


def resolve_card(name, cards_dir=CARDS_DIR):
    """Where a saved card called `name` lives.

    A bare name goes in cards/. One that carries a directory is taken as
    given. Either way the file ends in .rfid: that is the pattern git ignores,
    and a card number saved under another suffix could end up in a commit.
    """
    name = (name or "").strip()
    if not name or not os.path.basename(name):
        raise ValueError("a card name is required")
    path = name if os.path.dirname(name) else os.path.join(cards_dir, name)
    if not path.lower().endswith(SUFFIX):
        path += SUFFIX
    return path


def describe(card):
    """A readable one-liner for a card."""
    return "EM4100  %s  printed as %s or %s" % (
        card.hex, card.printed, card.printed_pair)


def describe_key(key):
    if key.card is not None:
        return describe(key.card)
    return "%s  %s" % (key.key_type, key.data.hex(" ").upper())


def read_burst(reader, seconds, settle=SETTLE_SECONDS, clock=time.monotonic):
    """Wait for a card; every message heard from its first one to `settle` later.

    The burst is cut off rather than followed to its end, because a card left
    lying on the coil never stops sending.
    """
    heard = []
    end = clock() + seconds
    while clock() < end:
        cards = reader.poll()
        if cards and not heard:
            end = clock() + settle
        heard += cards
    return heard


def silence_reason(reader):
    """Why no card was read, as far as the bytes can tell."""
    if not reader.received:
        return ("Nothing arrived from the reader. Check that the card is a "
                "125 kHz EM4100\none, that the coil is plugged in, and the "
                "wire from TX to GPIO15.")
    return ("%d bytes arrived but no complete message. Hold the card still "
            "and flat on\nthe coil; if that does not help, suspect a loose "
            "wire on TX or GND." % reader.received)


def cmd_read(args):
    path = resolve_card(args.save) if args.save is not None else None
    if path and os.path.exists(path) and not args.force:
        # Before reading, so nobody presents a card only to be refused.
        print("%s already exists; use --force to replace it" % path,
              file=sys.stderr)
        return 1

    with rdm6300.Reader(args.port) as reader:
        print("Hold a card against the coil (waiting %g seconds)..."
              % args.seconds, flush=True)
        heard = read_burst(reader, args.seconds, settle=SETTLE_SECONDS)
    if not heard:
        print("\n%s" % silence_reason(reader), file=sys.stderr)
        return 1

    different = list(dict.fromkeys(heard))
    for card in different:
        print("  %s  (%d good message%s)"
              % (describe(card), heard.count(card),
                 "" if heard.count(card) == 1 else "s"))
    if len(different) > 1:
        print("\nMore than one card answered. Hold up one at a time.",
              file=sys.stderr)
        return 1

    if path:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        rfidfile.save(different[0], path, overwrite=args.force)
        print("saved to %s" % path)
    return 0


def watch(reader, seconds, on_card, gap=em4100.Presence.DEFAULT_GAP,
          clock=time.monotonic):
    """Call on_card once each time a card is presented. Returns how many."""
    presence = em4100.Presence(gap)
    count = 0
    end = None if seconds is None else clock() + seconds
    while end is None or clock() < end:
        for card in reader.poll():
            if presence.arrived(card, clock()):
                count += 1
                on_card(card)
    return count


def cmd_watch(args):
    count = [0]

    def show(card):
        count[0] += 1
        print("  %s  %s" % (time.strftime("%H:%M:%S"), describe(card)),
              flush=True)

    with rdm6300.Reader(args.port) as reader:
        print("Showing each card as it is presented. Nothing is saved. "
              "Ctrl-C to stop.\n", flush=True)
        try:
            watch(reader, args.seconds, show)
        except KeyboardInterrupt:
            print()
    if not count[0]:
        print("\n%s" % silence_reason(reader), file=sys.stderr)
        return 1
    print("\n%d card%s presented." % (count[0], "" if count[0] == 1 else "s"))
    return 0


def cmd_list(args):
    try:
        names = sorted(n for n in os.listdir(args.dir)
                       if n.lower().endswith(SUFFIX))
    except FileNotFoundError:
        names = []
    if not names:
        print("no saved cards in %s" % args.dir)
    for name in names:
        try:
            text = describe_key(rfidfile.load(os.path.join(args.dir, name)))
        except (rfidfile.RFIDFileError, OSError) as exc:
            text = "unreadable: %s" % exc       # and carry on with the rest
        print("  %-20s %s" % (name[:-len(SUFFIX)], text))
    return 0


def cmd_show(args):
    path = resolve_card(args.name)
    try:
        key = rfidfile.load(path)
    except FileNotFoundError:
        print("no saved card at %s" % path, file=sys.stderr)
        return 1
    print(describe_key(key))
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        description="Read 125 kHz EM4100 cards with an RDM6300.")
    subs = parser.add_subparsers(dest="command")

    def seconds(text):
        value = float(text)
        if not 0 < value < float("inf"):
            raise argparse.ArgumentTypeError("must be more than 0")
        return value

    read = subs.add_parser("read", help="wait for one card and show it")
    read.add_argument("-s", "--seconds", type=seconds, default=30)
    read.add_argument("--save", metavar="NAME",
                      help="keep the card as cards/NAME.rfid")
    read.add_argument("--force", action="store_true",
                      help="replace a saved card of that name")
    read.set_defaults(func=cmd_read)

    watching = subs.add_parser(
        "watch", help="show every card as it is presented")
    watching.add_argument("-s", "--seconds", type=seconds, default=None,
                          help="stop after this long (default: Ctrl-C)")
    watching.set_defaults(func=cmd_watch)

    for sub in (read, watching):
        sub.add_argument("--port", default=rdm6300.DEFAULT_PORT,
                         help="serial port (default: %(default)s)")

    listing = subs.add_parser("list", help="list saved cards")
    listing.add_argument("--dir", default=CARDS_DIR)
    listing.set_defaults(func=cmd_list)

    show = subs.add_parser("show", help="show one saved card")
    show.add_argument("name")
    show.set_defaults(func=cmd_show)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 2
    try:
        return args.func(args)
    except (rdm6300.ReaderError, rfidfile.RFIDFileError, OSError,
            ValueError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print()
        return 130


if __name__ == "__main__":
    sys.exit(main())
