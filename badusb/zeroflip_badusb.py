#!/usr/bin/env python3
"""ZeroFlip BadUSB: play a DuckyScript payload over a USB HID keyboard gadget.

This turns the Raspberry Pi's USB data port into a keyboard and types the
keystrokes from a payload file into whatever host the Pi is plugged into. It is
for automating, and for testing, machines you own or are explicitly authorized
to test.

Set up the gadget once with badusb/setup_gadget.sh, then:

    sudo ./zeroflip_badusb.py payloads/any/demo_hello.txt
    ./zeroflip_badusb.py -n payloads/any/demo_hello.txt       # no device needed

Payloads that use the portable commands (MOD / TERMINAL / LAUNCHER) need a
target OS, so that they expand to the right keys for that machine:

    sudo ./zeroflip_badusb.py -t macos payloads/any/demo_terminal_hello.txt
    ./zeroflip_badusb.py --list-targets
"""
import argparse
import importlib
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from duckyscript import compile_script, DuckyError  # noqa: E402
from hid import HIDKeyboard  # noqa: E402


HERE = os.path.dirname(os.path.abspath(__file__))


def load_keymap(name):
    try:
        return importlib.import_module("keymaps.%s" % name)
    except ImportError:
        raise SystemExit("unknown keymap %r (see badusb/keymaps/)" % name)


def list_targets():
    """Names of the available target OS profiles."""
    names = []
    for fn in sorted(os.listdir(os.path.join(HERE, "targets"))):
        if fn.endswith(".py") and fn != "__init__.py":
            names.append(fn[:-3])
    return names


def load_target(name):
    try:
        return importlib.import_module("targets.%s" % name)
    except ImportError:
        raise SystemExit(
            "unknown target %r (available: %s)" % (name, ", ".join(list_targets()))
        )


def _reverse_keys(keymap):
    """Map a usage ID back to a readable label, for --dry-run output."""
    names = {}
    for name, usage in keymap.NAMED.items():
        names.setdefault(usage, name)
    for ch, (mod, usage) in keymap.CHARS.items():
        if mod == 0 and not ch.isspace():
            names.setdefault(usage, repr(ch))
    return names


def _mod_names(keymap, mod):
    out = []
    for name in ("CTRL", "SHIFT", "ALT", "GUI"):
        if keymap.MODIFIERS[name] & mod:
            out.append(name)
    return out


def describe(events, keymap, out=sys.stdout):
    rev = _reverse_keys(keymap)
    for ev in events:
        if ev[0] == "delay":
            out.write("DELAY %d ms\n" % ev[1])
        else:
            mod, keys = ev[1], ev[2]
            parts = _mod_names(keymap, mod) + [rev.get(k, "0x%02x" % k) for k in keys]
            out.write("TAP " + (" + ".join(parts) if parts else "(none)") + "\n")


def main(argv=None):
    p = argparse.ArgumentParser(
        description="Play a DuckyScript payload over a USB HID keyboard gadget."
    )
    p.add_argument("payload", nargs="?", help="path to the DuckyScript payload file")
    p.add_argument("-d", "--device", default="/dev/hidg0",
                   help="HID gadget device (default: /dev/hidg0)")
    p.add_argument("-l", "--layout", default="us",
                   help="keyboard layout / keymap (default: us)")
    p.add_argument("-t", "--target", default=None,
                   help="target OS profile for portable payload commands "
                        "(MOD / TERMINAL / LAUNCHER); one of: %s"
                        % ", ".join(list_targets()))
    p.add_argument("--list-targets", action="store_true",
                   help="list the available target OS profiles and exit")
    p.add_argument("--start-delay", type=float, default=1.0,
                   help="seconds to wait before typing (default: 1.0)")
    p.add_argument("-n", "--dry-run", action="store_true",
                   help="print what would be typed, without using the device")
    args = p.parse_args(argv)

    if args.list_targets:
        for name in list_targets():
            prof = load_target(name)
            print("%-8s %s" % (name, getattr(prof, "DESCRIPTION", "")))
        return 0

    if not args.payload:
        p.error("a payload is required (or use --list-targets)")

    keymap = load_keymap(args.layout)
    target = load_target(args.target) if args.target else None

    with open(args.payload, "r", encoding="utf-8") as f:
        text = f.read()

    try:
        events = compile_script(text, keymap, target)
    except DuckyError as e:
        raise SystemExit("payload error: %s" % e)

    if args.dry_run:
        describe(events, keymap)
        return 0

    if not os.path.exists(args.device):
        raise SystemExit(
            "HID device %s not found. Run badusb/setup_gadget.sh first, and plug "
            "the Pi's USB data port into the target." % args.device
        )

    time.sleep(args.start_delay)
    with HIDKeyboard(args.device) as kbd:
        for ev in events:
            if ev[0] == "delay":
                time.sleep(ev[1] / 1000.0)
            else:
                kbd.tap(ev[1], ev[2])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
