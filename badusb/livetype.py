#!/usr/bin/env python3
"""Live typing: relay what you type to the host, keystroke by keystroke.

    BadUSB > Live type

Your terminal becomes the target's keyboard. Every key you press is translated
into a HID report and sent straight on, so you can drive a machine you can only
reach through the Pi. Ctrl-] ends the session.

Because every key goes to the target, Ctrl-C is relayed rather than interrupting
ZeroFlip - that is usually what you want when driving someone's shell. Ctrl-] is
the way out.

`translate` is a pure function - an input sequence in, a key to send out - so
the mapping is unit-tested without a terminal or a gadget.
"""
import argparse
import importlib
import os
import select
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import sendlog  # noqa: E402
from hid import HIDKeyboard, decode_leds  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))

# Ends the session. Ctrl-] by long convention (telnet, ssh).
QUIT = "\x1d"

# Escape sequences a terminal sends for the keys that are not characters.
SEQUENCES = {
    "\x1b[A": "UP",
    "\x1b[B": "DOWN",
    "\x1b[C": "RIGHT",
    "\x1b[D": "LEFT",
    "\x1b[H": "HOME",
    "\x1b[F": "END",
    "\x1b[2~": "INSERT",
    "\x1b[3~": "DELETE",
    "\x1b[5~": "PAGEUP",
    "\x1b[6~": "PAGEDOWN",
    "\x1bOP": "F1",
    "\x1bOQ": "F2",
    "\x1bOR": "F3",
    "\x1bOS": "F4",
}

# Single control bytes with a key of their own.
CONTROLS = {
    "\r": "ENTER",
    "\n": "ENTER",
    "\t": "TAB",
    "\x7f": "BACKSPACE",
    "\x08": "BACKSPACE",
    "\x1b": "ESC",
}


def translate(seq, keymap):
    """Return (modifier, [usage ids]) for one input sequence, or None.

    None means "nothing sensible to send", which the caller ignores rather than
    guessing - sending the wrong key to someone's shell is worse than sending
    none.
    """
    if not seq:
        return None

    name = SEQUENCES.get(seq)
    if name:
        return 0, [keymap.NAMED[name]]

    if len(seq) == 1:
        name = CONTROLS.get(seq)
        if name:
            return 0, [keymap.NAMED[name]]

        code = ord(seq)
        # Ctrl with a letter arrives as 0x01-0x1a; Tab, Enter and Escape are
        # in that range too and were handled above.
        if 1 <= code <= 26:
            letter = chr(code + 0x60)
            return keymap.MODIFIERS["CTRL"], [keymap.CHARS[letter][1]]

        if seq in keymap.CHARS:
            mod, usage = keymap.CHARS[seq]
            return mod, [usage]

    return None


def read_key(fd, timeout=0.02):
    """Read one keypress, gathering an escape sequence if that is what it is."""
    first = os.read(fd, 1).decode("utf-8", "ignore")
    if first != "\x1b":
        return first
    # Escape alone, or the start of a sequence: whatever follows arrives at once.
    seq = first
    while True:
        readable, _, _ = select.select([fd], [], [], timeout)
        if not readable:
            break
        seq += os.read(fd, 1).decode("utf-8", "ignore")
        if seq in SEQUENCES or len(seq) > 5:
            break
    return seq


def load_keymap(name):
    try:
        return importlib.import_module("keymaps.%s" % name)
    except ImportError:
        raise SystemExit("unknown keymap %r" % name)


def run(device, keymap, log_path=sendlog.DEFAULT_PATH, use_log=True):
    """Relay this terminal's keystrokes to the host until Ctrl-] is pressed."""
    import termios
    import tty

    if not sys.stdin.isatty():
        raise SystemExit("live typing needs a terminal; run it from the menu or a shell")
    if not os.path.exists(device):
        raise SystemExit("%s not found; set up the gadget first" % device)

    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    sent = 0
    status = "completed"
    print("  Live typing. Everything you type goes to the host.")
    print("  Ctrl-] ends the session; Ctrl-C is sent to the host, not here.")
    print()
    try:
        # Raw so keys arrive one at a time, unechoed, and Ctrl-C is a byte we
        # can forward rather than a signal that would kill us.
        tty.setraw(fd)
        with HIDKeyboard(device) as kbd:
            leds = kbd.read_leds(timeout=0.3)
            if leds is not None and decode_leds(leds)["caps_lock"]:
                kbd.tap(0, [keymap.NAMED["CAPSLOCK"]])
            while True:
                seq = read_key(fd)
                if seq == QUIT or seq == "":
                    break
                key = translate(seq, keymap)
                if key is None:
                    continue
                kbd.tap(key[0], key[1])
                sent += 1
    except Exception:
        status = "failed"
        raise
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)
        print("\r")
        print("  Session ended: %d keystrokes sent." % sent)
        if use_log:
            entry = sendlog.make_entry(
                payload="(live typing)", text="", status=status,
                layout=getattr(keymap, "__name__", "").split(".")[-1],
                events=sent, device=device,
                user=os.environ.get("SUDO_USER") or os.environ.get("USER", ""),
            )
            sendlog.append(entry, log_path)
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(
        description="Relay what you type to the host as keystrokes.")
    p.add_argument("-d", "--device", default="/dev/hidg0",
                   help="HID gadget device (default: /dev/hidg0)")
    p.add_argument("-l", "--layout", default="us",
                   help="keyboard layout / keymap (default: us)")
    p.add_argument("--log", default=sendlog.DEFAULT_PATH, help="send log to append to")
    p.add_argument("--no-log", action="store_true", help="do not record the session")
    args = p.parse_args(argv)
    return run(args.device, load_keymap(args.layout), args.log, not args.no_log)


if __name__ == "__main__":
    raise SystemExit(main())
