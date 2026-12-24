#!/usr/bin/env python3
"""ZeroFlip infrared: list, inspect and send Flipper `.ir` signals.

The parsing and protocol work is pure Python and needs no hardware, so most of
this runs anywhere. Sending and learning drive the kernel's `ir-ctl` against a
`gpio-ir-tx` / `gpio-ir` device, so those need the overlays enabled and the LED
and receiver wired up.

    ./zeroflip_ir.py list    remotes/tv.ir           # what is in a file
    ./zeroflip_ir.py show    remotes/tv.ir Power      # one signal, decoded
    ./zeroflip_ir.py send    remotes/tv.ir Power      # transmit it (needs hardware)
    ./zeroflip_ir.py learn   remotes/tv.ir Power      # record one (needs hardware)
"""
import argparse
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import irfile  # noqa: E402
import irproto  # noqa: E402

TX_DEVICE = "/dev/lirc0"


def describe(signal):
    """A readable one-liner for a signal."""
    name = signal.get("name", "?")
    if signal.get("type") == "parsed":
        return "%-20s %-10s address=0x%X command=0x%X" % (
            name, signal["protocol"], signal["address"], signal["command"])
    data = signal.get("data", [])
    decoded = irproto.decode(data)
    tail = "  -> %s a=0x%X c=0x%X" % (
        decoded["protocol"], decoded["address"], decoded["command"]) if decoded else ""
    return "%-20s %-10s %d edges%s" % (name, "raw", len(data), tail)


def _find(signals, name):
    for signal in signals:
        if signal.get("name") == name:
            return signal
    return None


def signal_to_timings(signal):
    """Pulse/space microseconds for a signal, parsed or raw."""
    if signal.get("type") == "raw":
        return list(signal["data"])
    return irproto.encode(signal)


def _ir_ctl_text(timings):
    """An ir-ctl keymap-free send file: alternating pulse/space lines."""
    lines = []
    for i, duration in enumerate(timings):
        lines.append("%s %d" % ("pulse" if i % 2 == 0 else "space", duration))
    return "\n".join(lines) + "\n"


def cmd_list(args):
    signals = irfile.load(args.file)
    if not signals:
        print("no signals in %s" % args.file)
    for signal in signals:
        print(describe(signal))
    return 0


def cmd_show(args):
    signal = _find(irfile.load(args.file), args.name)
    if signal is None:
        raise SystemExit("no signal called %r in %s" % (args.name, args.file))
    print(describe(signal))
    timings = signal_to_timings(signal)
    print("timings (us): " + " ".join(str(t) for t in timings))
    return 0


def cmd_send(args):
    signal = _find(irfile.load(args.file), args.name)
    if signal is None:
        raise SystemExit("no signal called %r in %s" % (args.name, args.file))
    timings = signal_to_timings(signal)
    text = _ir_ctl_text(timings)

    if args.dry_run:
        print(text, end="")
        return 0
    if not os.path.exists(args.device):
        raise SystemExit(
            "%s not found. Enable IR first (ZeroFlip menu: Infrared > Enable IR), "
            "reboot, and wire up the IR LED." % args.device)

    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
        f.write(text)
        path = f.name
    try:
        subprocess.run(["ir-ctl", "-d", args.device, "--send", path], check=True)
    finally:
        os.unlink(path)
    print("sent %r" % args.name)
    return 0


def cmd_learn(args):
    if not os.path.exists(args.device):
        raise SystemExit(
            "%s not found. Enable IR first (ZeroFlip menu: Infrared > Enable IR), "
            "reboot, and wire up the receiver." % args.device)
    print("Point the remote at the receiver and press the button once...")
    result = subprocess.run(
        ["ir-ctl", "-d", args.device, "-r", "-1"],
        capture_output=True, text=True, timeout=args.timeout)
    timings = _parse_ir_ctl_capture(result.stdout)
    if not timings:
        raise SystemExit("nothing captured; check the wiring and try again")

    decoded = irproto.decode(timings)
    if decoded:
        signal = dict(name=args.name, type="parsed", **decoded)
        print("decoded as %s (address=0x%X command=0x%X)"
              % (decoded["protocol"], decoded["address"], decoded["command"]))
    else:
        signal = dict(name=args.name, type="raw", frequency=irfile.DEFAULT_FREQUENCY,
                      duty_cycle=irfile.DEFAULT_DUTY_CYCLE, data=timings)
        print("unknown protocol; saved as a raw capture (%d edges)" % len(timings))

    signals = irfile.load(args.file) if os.path.exists(args.file) else []
    signals = [s for s in signals if s.get("name") != args.name] + [signal]
    irfile.save(signals, args.file)
    print("saved %r to %s" % (args.name, args.file))
    return 0


def _parse_ir_ctl_capture(text):
    """Turn `ir-ctl -r` output (pulse/space lines or +N/-N) into timings."""
    timings = []
    for token in text.replace("pulse", " ").replace("space", " ").split():
        token = token.lstrip("+-")
        if token.isdigit():
            timings.append(int(token))
    # ir-ctl often ends with a long trailing space/timeout; drop a dangling one.
    if len(timings) % 2 == 0 and timings:
        timings = timings[:-1]
    return timings


def main(argv=None):
    p = argparse.ArgumentParser(description="ZeroFlip infrared signal tool.")
    p.add_argument("-d", "--device", default=TX_DEVICE,
                   help="lirc device (default: %s)" % TX_DEVICE)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("list", help="list the signals in a .ir file")
    s.add_argument("file")
    s.set_defaults(func=cmd_list)

    s = sub.add_parser("show", help="show one signal and its timings")
    s.add_argument("file")
    s.add_argument("name")
    s.set_defaults(func=cmd_show)

    s = sub.add_parser("send", help="transmit one signal (needs hardware)")
    s.add_argument("file")
    s.add_argument("name")
    s.add_argument("-n", "--dry-run", action="store_true",
                   help="print the ir-ctl send file instead of transmitting")
    s.set_defaults(func=cmd_send)

    s = sub.add_parser("learn", help="record a signal from a remote (needs hardware)")
    s.add_argument("file")
    s.add_argument("name")
    s.add_argument("--timeout", type=float, default=15.0)
    s.set_defaults(func=cmd_learn)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
