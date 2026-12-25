#!/usr/bin/env python3
"""ZeroFlip infrared: list, inspect and send Flipper `.ir` signals.

The parsing and protocol work is pure Python and needs no hardware, so most of
this runs anywhere. Sending and learning drive the kernel's `ir-ctl` against a
`gpio-ir-tx` / `gpio-ir` device, so those need the overlays enabled and the LED
and receiver wired up.

    ./zeroflip_ir.py list    remotes/tv.ir           # what is in a file
    ./zeroflip_ir.py show    remotes/tv.ir Power      # one signal, decoded
    ./zeroflip_ir.py send    remotes/tv.ir Power      # transmit it (needs hardware)
    ./zeroflip_ir.py learn   remotes/tv.ir Power      # record one button (needs hardware)
    ./zeroflip_ir.py read    remotes/tv.ir            # observe & save all (needs hardware)
    ./zeroflip_ir.py monitor                          # watch live, save nothing
"""
import argparse
import os
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import irfile  # noqa: E402
import irproto  # noqa: E402
import irscope  # noqa: E402

TX_DEVICE = "/dev/lirc0"

HERE = os.path.dirname(os.path.abspath(__file__))
REMOTES_DIR = os.path.join(HERE, "remotes")


def resolve_remote(name, remotes_dir=REMOTES_DIR):
    """Where a remote file named `name` should live.

    Remotes belong in remotes/, so a bare name goes there and gains a `.ir`
    suffix: "sony-tv" becomes <repo>/ir/remotes/sony-tv.ir. That is the whole
    point — nobody should have to type the directory every time.

    A name that already carries a directory, or is absolute, is taken as given,
    so a file can still be written anywhere deliberately. An extension that is
    already there is left alone rather than being doubled up.
    """
    name = (name or "").strip()
    if not name:
        raise ValueError("a remote file name is required")

    if os.path.isabs(name) or os.sep in name or (os.altsep and os.altsep in name):
        path = name
    else:
        path = os.path.join(remotes_dir, name)

    if not os.path.splitext(path)[1]:
        path += ".ir"
    return path


def describe(signal):
    """A readable one-liner for a signal."""
    name = signal.get("name", "?")
    if signal.get("type") == "parsed":
        return "%-24s %-10s address=0x%X command=0x%X" % (
            name, signal["protocol"], signal["address"], signal["command"])
    data = signal.get("data", [])
    decoded = irproto.decode(data)
    tail = "  -> %s a=0x%X c=0x%X" % (
        decoded["protocol"], decoded["address"], decoded["command"]) if decoded else ""
    return "%-24s %-10s %d edges%s" % (name, "raw", len(data), tail)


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
    path = resolve_remote(args.file)
    if not os.path.exists(args.device):
        raise SystemExit(
            "%s not found. Enable IR first (ZeroFlip menu: Infrared > Enable IR), "
            "reboot, and wire up the receiver." % args.device)
    print("Point the remote at the receiver and press the button once...")
    result = subprocess.run(
        ["ir-ctl", "-d", args.device, "-r", "-1"],
        capture_output=True, text=True, timeout=args.timeout)
    captures = irproto.split_signal(parse_ir_ctl(result.stdout))
    if not captures:
        raise SystemExit("nothing captured; check the wiring and try again")
    timings = max(captures, key=len)  # the fullest frame, ignoring repeat codes

    decoded = irproto.decode(timings)
    if decoded:
        signal = dict(name=args.name, type="parsed", **decoded)
        print("decoded as %s (address=0x%X command=0x%X)"
              % (decoded["protocol"], decoded["address"], decoded["command"]))
    else:
        signal = dict(name=args.name, type="raw", frequency=irfile.DEFAULT_FREQUENCY,
                      duty_cycle=irfile.DEFAULT_DUTY_CYCLE, data=timings)
        print("unknown protocol; saved as a raw capture (%d edges)" % len(timings))

    signals = irfile.load(path) if os.path.exists(path) else []
    signals = [s for s in signals if s.get("name") != args.name] + [signal]
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    irfile.save(signals, path)
    print("saved %r to %s" % (args.name, path))
    return 0


def cmd_read(args):
    """Observe IR for a while and save every distinct signal seen."""
    path = resolve_remote(args.file)
    if not os.path.exists(args.device):
        raise SystemExit(
            "%s not found. Enable IR first (ZeroFlip menu: Infrared > Enable IR), "
            "reboot, and wire up the receiver." % args.device)

    print("Observing for %gs. Press the remote buttons you want to capture..."
          % args.duration)
    text = ""
    try:
        result = subprocess.run(
            ["ir-ctl", "-d", args.device, "-r"],
            capture_output=True, text=True, timeout=args.duration)
        text = result.stdout
    except subprocess.TimeoutExpired as expired:
        # Expected: we stop it after the observe window and keep what it saw.
        text = expired.stdout or ""
        if isinstance(text, bytes):
            text = text.decode("utf-8", "ignore")

    captured = process_capture(text, gap_us=args.gap, name_prefix=args.prefix)
    if not captured:
        raise SystemExit("nothing captured; check the wiring and try again")

    existing = irfile.load(path) if os.path.exists(path) else []
    merged, added = merge_signals(existing, captured)
    print()
    for signal in captured:
        print("  " + describe(signal))
    print()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    irfile.save(merged, path)
    print("saved %d new signal(s) to %s (%d already present)"
          % (added, path, len(captured) - added))
    return 0


def monitor_stream(lines, width=irscope.DEFAULT_WIDTH, out=None, pace=0.0):
    """Draw every frame in `lines` as it arrives. Returns (frames, distinct).

    Split out from the device handling so the display can be driven from a
    saved capture as well as from a live receiver — see `--replay`. Nothing
    here touches the disk.
    """
    out = out or sys.stdout
    last_key = None
    repeats = 0
    frames = 0
    seen = set()

    for line in lines:
        for frame in irproto.split_signal(parse_ir_ctl(line)):
            decoded = irproto.decode(frame)
            key = irscope.signal_key(decoded, frame)
            frames += 1
            seen.add(key)

            if key == last_key:
                repeats += 1
            else:
                if last_key is not None:
                    out.write("\n")
                last_key = key
                repeats = 1
            # A held button repeats its frame; rewrite the line in place with
            # a count rather than scrolling the same signal away.
            out.write("\r  " + irscope.format_line(
                decoded, frame, repeats, time.strftime("%H:%M:%S"), width))
            out.flush()
            if pace:
                time.sleep(pace)

    return frames, len(seen)


def cmd_monitor(args):
    """Show signals as they arrive, and save nothing.

    The counterpart to `read`: when you only want to know whether a remote is
    talking, and what it is saying, watching is enough — there is no file to
    name and nothing is written.
    """
    replay = getattr(args, "replay", None)
    proc = None

    if replay:
        print("  ZeroFlip IR monitor - replaying %s - nothing is saved." % replay)
        source = open(replay, "r", encoding="utf-8")
    else:
        if not os.path.exists(args.device):
            raise SystemExit(
                "%s not found. Enable IR first (ZeroFlip menu: Infrared > Enable "
                "IR), reboot, and wire up the receiver." % args.device)
        print("  ZeroFlip IR monitor - %s - nothing is saved." % args.device)
        print("  Point a remote at the receiver. Ctrl-C to stop.")
        # stdbuf keeps ir-ctl line-buffered through the pipe; without it the
        # frames arrive in blocks and the display is no longer live.
        proc = subprocess.Popen(
            ["stdbuf", "-oL", "ir-ctl", "-d", args.device, "-r"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        source = proc.stdout
    print()

    frames = distinct = 0
    try:
        frames, distinct = monitor_stream(source, args.width, pace=args.pace)
    except KeyboardInterrupt:
        pass
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
            if frames == 0:
                err = (proc.stderr.read() or "").strip()
                if err:
                    print("ir-ctl: %s" % err, file=sys.stderr)
        else:
            source.close()
        print()
        print()
        print("  Stopped. %d frame(s), %d distinct signal(s). Nothing was saved."
              % (frames, distinct))
    return 0
    return 0


def parse_ir_ctl(text):
    """Turn `ir-ctl -r` output into a flat pulse/space timing list.

    Handles the `pulse N` / `space N` / `timeout N` form and the `+N` / `-N`
    form, and bare numbers. Long gaps are kept (split_signal uses them to
    separate frames); a leading space is dropped so the stream starts on a
    pulse.
    """
    events = []  # (kind, duration)
    tokens = text.split()
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok in ("pulse", "space", "timeout"):
            if i + 1 < len(tokens) and tokens[i + 1].lstrip("+-").isdigit():
                kind = "pulse" if tok == "pulse" else "space"
                events.append((kind, int(tokens[i + 1].lstrip("+-"))))
                i += 2
                continue
            i += 1
            continue
        if tok and tok[0] in "+-" and tok[1:].isdigit():
            events.append(("pulse" if tok[0] == "+" else "space", int(tok[1:])))
        elif tok.isdigit():
            events.append(("pulse" if len(events) % 2 == 0 else "space", int(tok)))
        i += 1

    while events and events[0][0] != "pulse":
        events.pop(0)
    return [duration for _, duration in events]


def capture_name(decoded, prefix="Captured"):
    """A name for a signal nobody has named yet.

    Both halves of the payload go in, labelled. The obvious shorter form —
    protocol plus command — reads as a protocol: Sony's command 0x15 came out
    as "Captured_SIRC_15", which looks exactly like the 15-bit SIRC variant
    that this decoder also supports, and command 0x20 collided with SIRC20 the
    same way. The a/c labels make that unambiguous, and carrying the address
    keeps two devices answering on different addresses apart.

    Names stay free of spaces: the menu's signal picker splits `list` output
    on whitespace and takes the first field.
    """
    return "%s_%s_a%02X_c%02X" % (
        prefix, decoded["protocol"], decoded["address"], decoded["command"])


def process_capture(text, gap_us=12000, name_prefix="Captured"):
    """Parse an ir-ctl capture into named, de-duplicated signal dicts.

    A held button repeats its frame; a decoded signal is kept once per distinct
    protocol/address/command, and an undecodable one once per distinct timing.
    """
    timings = parse_ir_ctl(text)
    signals = []
    seen = set()
    raw_n = 0
    for frame in irproto.split_signal(timings, gap_us):
        decoded = irproto.decode(frame)
        if decoded:
            key = (decoded["protocol"], decoded["address"], decoded["command"])
            if key in seen:
                continue
            seen.add(key)
            signals.append(dict(
                name=capture_name(decoded, name_prefix),
                type="parsed", **decoded))
        else:
            key = ("raw", tuple(frame))
            if key in seen:
                continue
            seen.add(key)
            raw_n += 1
            signals.append(dict(
                name="%s_raw_%d" % (name_prefix, raw_n), type="raw",
                frequency=irfile.DEFAULT_FREQUENCY, duty_cycle=irfile.DEFAULT_DUTY_CYCLE,
                data=frame))
    return signals


def _identity(signal):
    if signal.get("type") == "parsed":
        return ("parsed", signal["protocol"], signal["address"], signal["command"])
    return ("raw", tuple(signal.get("data", [])))


def merge_signals(existing, new):
    """Add `new` signals not already present (by identity). Returns (merged, added)."""
    have = {_identity(s) for s in existing}
    merged = list(existing)
    added = 0
    for signal in new:
        if _identity(signal) in have:
            continue
        have.add(_identity(signal))
        merged.append(signal)
        added += 1
    return merged, added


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

    s = sub.add_parser("learn", help="record one named button (needs hardware)")
    s.add_argument("file", help="remote file; a bare name lands in remotes/")
    s.add_argument("name")
    s.add_argument("--timeout", type=float, default=15.0)
    s.set_defaults(func=cmd_learn)

    s = sub.add_parser("monitor",
                       help="show signals live without saving any (needs hardware)")
    s.add_argument("--width", type=int, default=irscope.DEFAULT_WIDTH,
                   help="characters of waveform to draw (default: %d; widen it "
                        "on a roomy terminal to resolve long NEC frames)"
                        % irscope.DEFAULT_WIDTH)
    s.add_argument("--replay", metavar="FILE",
                   help="draw a saved 'ir-ctl -r' capture instead of listening, "
                        "so the display can be seen without a receiver")
    s.add_argument("--pace", type=float, default=0.0, metavar="SECONDS",
                   help="pause between frames, for watching a replay at a "
                        "readable speed (default: 0)")
    s.set_defaults(func=cmd_monitor)

    s = sub.add_parser("read", help="observe IR and save every signal seen (needs hardware)")
    s.add_argument("file", help="remote file; a bare name lands in remotes/")
    s.add_argument("--duration", type=float, default=10.0,
                   help="seconds to observe (default: 10)")
    s.add_argument("--gap", type=int, default=12000,
                   help="microsecond gap that separates two signals (default: 12000)")
    s.add_argument("--prefix", default="Captured",
                   help="name prefix for captured signals (default: Captured)")
    s.set_defaults(func=cmd_read)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
