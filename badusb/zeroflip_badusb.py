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

Before typing it waits for the host to actually configure the keyboard, and
checks the Caps Lock state the host reports - with Caps Lock on, every letter
would otherwise come out inverted. If a target drops keystrokes, slow the
typing down with --key-delay.

Every live run is recorded in a send log (which payload, when, and how it
ended - never the keystrokes). Read it back with --show-log.
"""
import argparse
import importlib
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import blehid  # noqa: E402
import presets  # noqa: E402
import sendlog  # noqa: E402
from duckyscript import compile_script, DuckyError  # noqa: E402
import transport  # noqa: E402
from hid import decode_leds  # noqa: E402
from meta import read_metadata  # noqa: E402


HERE = os.path.dirname(os.path.abspath(__file__))
UDC_DIR = "/sys/class/udc"


def udc_states():
    """Map each USB device controller to the state the kernel reports."""
    states = {}
    try:
        names = os.listdir(UDC_DIR)
    except OSError:
        return states
    for name in names:
        try:
            with open(os.path.join(UDC_DIR, name, "state")) as f:
                states[name] = f.read().strip()
        except OSError:
            pass
    return states


def wait_for_host(timeout):
    """Wait for a host to configure the gadget.

    Returns (ok, detail). ok is True once a controller reports "configured",
    i.e. a host has actually enumerated the keyboard, so we are not typing into
    a cable that is not plugged in. If no controller exists at all we cannot
    tell, and say so rather than refusing to run.
    """
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        states = udc_states()
        if not states:
            return True, "no USB controller found, cannot check"
        if "configured" in states.values():
            return True, "configured"
        if time.monotonic() >= deadline:
            return False, ", ".join("%s: %s" % kv for kv in sorted(states.items()))
        time.sleep(0.25)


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
    p.add_argument("--transport", choices=transport.CHOICES,
                   default=transport.USB,
                   help="how the keystrokes reach the target: usb types over the "
                        "Pi's own USB keyboard gadget; ble sends them to a "
                        "Bluetooth keyboard bridge board (default: usb)")
    p.add_argument("--bridge", default=None, metavar="PORT",
                   help="serial port of the Bluetooth bridge board, with "
                        "--transport ble (default: /dev/ttyACM1)")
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
    p.add_argument("--describe-payloads", nargs="+", metavar="FILE",
                   help="print 'path<TAB>name<TAB>description' for each payload "
                        "and exit; used by the ZeroFlip menu to label the picker")
    p.add_argument("--preset", metavar="NAME",
                   help="play a saved preset: its target, payload and timing, so "
                        "no options are needed (see --list-presets)")
    p.add_argument("--list-presets", action="store_true",
                   help="print the saved presets and exit")
    p.add_argument("--presets", default=presets.DEFAULT_PATH, metavar="PATH",
                   help="preset file to read (default: %s)" % presets.DEFAULT_PATH)
    p.add_argument("--show-log", nargs="?", type=int, const=20, metavar="N",
                   help="print the last N send-log entries (default 20) and exit")
    p.add_argument("--log", default=sendlog.DEFAULT_PATH, metavar="PATH",
                   help="send log to append to (default: %s)" % sendlog.DEFAULT_PATH)
    p.add_argument("--no-log", action="store_true",
                   help="do not record this run in the send log")
    p.add_argument("--start-delay", type=float, default=1.0,
                   help="seconds to wait before typing (default: 1.0)")
    p.add_argument("--key-delay", type=int, default=0, metavar="MS",
                   help="milliseconds between typed characters; raise this for "
                        "targets that drop fast keystrokes, such as VMs, remote "
                        "desktops and BIOS screens (default: 0)")
    p.add_argument("--report-gap", type=float, default=None, metavar="MS",
                   help="Bluetooth only: hold this long between reports so "
                        "the host gets each in its own connection event; the "
                        "default measures the link and uses %gx the connection "
                        "interval, and 0 turns pacing off"
                        % blehid.GAP_SAFETY)
    p.add_argument("--wait", type=float, default=10.0, metavar="SECONDS",
                   help="how long to wait for the host to configure the keyboard "
                        "before giving up (default: 10; 0 to skip the check)")
    p.add_argument("--caps-lock", choices=("auto", "ignore"), default="auto",
                   help="auto: if the host reports Caps Lock on, turn it off so "
                        "letters type correctly, and restore it afterwards. "
                        "ignore: leave it alone (default: auto)")
    p.add_argument("-v", "--verbose", action="store_true",
                   help="report things that are normal but worth knowing, such as "
                        "the host not having told us the Caps Lock state")
    p.add_argument("-n", "--dry-run", action="store_true",
                   help="print what would be typed, without using the device")
    args = p.parse_args(argv)

    if args.list_targets:
        for name in list_targets():
            prof = load_target(name)
            print("%-8s %s" % (name, getattr(prof, "DESCRIPTION", "")))
        return 0

    if args.describe_payloads:
        for path in args.describe_payloads:
            try:
                with open(path, "r", encoding="utf-8") as f:
                    info = read_metadata(f.read())
            except OSError:
                info = {}
            print("%s\t%s\t%s" % (path, info.get("name", ""),
                                  info.get("description", "")))
        return 0

    if args.list_presets:
        saved = presets.load(args.presets)
        if not saved:
            print("no presets yet; add one from BadUSB > Presets")
        for preset in saved:
            print(presets.describe(preset))
        return 0

    if args.show_log is not None:
        entries = sendlog.read_entries(args.log, args.show_log)
        if not entries:
            print("no entries in %s" % args.log)
        for entry in entries:
            print(sendlog.describe_entry(entry))
        return 0

    # A preset supplies the payload and target, so nothing else need be given.
    if args.preset:
        preset = presets.find(presets.load(args.presets), args.preset)
        if preset is None:
            raise SystemExit(
                "no preset called %r (see --list-presets)" % args.preset)
        if presets.is_missing(preset):
            raise SystemExit(
                "preset %r points at %s, which no longer exists"
                % (preset["name"], preset.get("payload", "")))
        args.payload = presets.payload_path(preset)
        args.target = preset.get("target") or args.target
        if preset.get("key_delay"):
            args.key_delay = preset["key_delay"]
        if preset.get("start_delay") is not None:
            args.start_delay = preset["start_delay"]

    if not args.payload:
        p.error("a payload is required (or use --preset / --list-targets / --show-log)")

    keymap = load_keymap(args.layout)
    target = load_target(args.target) if args.target else None

    with open(args.payload, "r", encoding="utf-8") as f:
        text = f.read()

    try:
        events = compile_script(text, keymap, target, string_delay=args.key_delay)
    except DuckyError as e:
        raise SystemExit("payload error: %s" % e)

    if args.dry_run:
        describe(events, keymap)
        return 0

    try:
        keyboard = transport.open_keyboard(
            args.transport, device=args.device, bridge=args.bridge,
            wait=args.wait,
            report_gap=(None if args.report_gap is None
                        else args.report_gap / 1000.0))
    except transport.TransportError as exc:
        raise SystemExit(str(exc))

    # Make sure something is actually listening before typing, so a payload
    # never goes into a cable that is not plugged in or a radio with nothing
    # paired. Over USB that means a host has enumerated the gadget; over
    # Bluetooth the bridge reports the link itself, as it connects, so the
    # check lives in BLEKeyboard.__enter__ rather than here.
    if args.transport == transport.USB and args.wait > 0:
        ok, detail = wait_for_host(args.wait)
        if not ok:
            raise SystemExit(
                "the host has not configured the keyboard (%s).\n"
                "Check the USB data cable and that it is in the Pi's data port, "
                "not the power-only one." % detail
            )

    time.sleep(args.start_delay)
    with keyboard as kbd:
        restore_caps = False
        if args.caps_lock == "auto":
            leds = kbd.read_leds(timeout=0.5)
            if leds is None:
                # Normal: many hosts only send an LED report when a lock changes.
                # Only worth saying when something looks wrong, so keep it quiet.
                if args.verbose:
                    print("note: Caps Lock state unknown (the host sent no LED "
                          "report)")
            elif decode_leds(leds)["caps_lock"]:
                print("Caps Lock is on at the target; turning it off so letters "
                      "type correctly")
                kbd.tap(0, [keymap.NAMED["CAPSLOCK"]])
                time.sleep(0.2)
                restore_caps = True

        status = "completed"
        try:
            for ev in events:
                if ev[0] == "delay":
                    time.sleep(ev[1] / 1000.0)
                else:
                    kbd.tap(ev[1], ev[2])
        except KeyboardInterrupt:
            status = "cancelled"
            raise
        except Exception:
            status = "failed"
            raise
        finally:
            if restore_caps:
                kbd.tap(0, [keymap.NAMED["CAPSLOCK"]])  # leave it as we found it
            if not args.no_log:
                entry = sendlog.make_entry(
                    payload=args.payload, text=text, status=status,
                    target=args.target, layout=args.layout, events=len(events),
                    device=transport.describe(args.transport, args.device,
                                              args.bridge),
                    user=os.environ.get("SUDO_USER") or os.environ.get("USER", ""),
                )
                if not sendlog.append(entry, args.log):
                    print("note: could not write the send log at %s" % args.log,
                          file=sys.stderr)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except transport.TransportError as exc:
        raise SystemExit(str(exc))
