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
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import sendlog  # noqa: E402
from duckyscript import compile_script  # noqa: E402
import transport  # noqa: E402
from hid import decode_leds  # noqa: E402
from prompt import ask_choice, BACK, Cancelled  # noqa: E402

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


def load_target(name):
    try:
        return importlib.import_module("targets.%s" % name)
    except ImportError:
        return None


def opening_events(target, keymap):
    """Ask whether to open something first; return the events to send, or None.

    None means "go straight to typing". Raises Cancelled if the user backs out
    of the whole thing. Needs a target profile; without one, there is nothing
    to open, so it returns None without asking.
    """
    if target is None:
        return None

    launcher_name = getattr(target, "LAUNCHER_NAME", "the launcher")
    options = [
        ("Start typing now", "type into whatever is focused"),
        ("Open " + launcher_name, "then type the app name yourself and Enter"),
        ("Open a terminal", "wait for its prompt, then type"),
    ]
    choice = ask_choice("Before typing", options, 0, back_label="back to the menu")
    if choice is BACK:
        raise Cancelled()
    if choice == 0:
        return None
    if choice == 1:
        # Open the launcher box and leave it focused: the user types the app
        # name live, rather than LAUNCHER typing a name and pressing Enter.
        source = "\n".join(getattr(target, "LAUNCHER", []))
    else:
        source = "TERMINAL"  # opens a terminal and waits for its prompt
    return compile_script(source, keymap, target)


def run(device, keymap, target=None, log_path=sendlog.DEFAULT_PATH, use_log=True,
        kind=transport.USB, bridge=None):
    """Relay this terminal's keystrokes to the host until Ctrl-] is pressed.

    If a target is given, first offer to open its launcher or a terminal so an
    application can be brought up before typing into it.
    """
    import termios
    import tty

    if not sys.stdin.isatty():
        raise SystemExit("live typing needs a terminal; run it from the menu or a shell")
    try:
        keyboard = transport.open_keyboard(kind, device=device, bridge=bridge)
    except transport.TransportError as exc:
        raise SystemExit(str(exc))

    try:
        opener = opening_events(target, keymap)
    except Cancelled:
        print("  Cancelled.")
        return 0

    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    sent = 0
    status = "completed"
    print()
    print("  Live typing. Everything you type goes to the host.")
    print("  Ctrl-] ends the session; Ctrl-C is sent to the host, not here.")
    print()
    try:
        # Raw so keys arrive one at a time, unechoed, and Ctrl-C is a byte we
        # can forward rather than a signal that would kill us.
        tty.setraw(fd)
        with keyboard as kbd:
            leds = kbd.read_leds(timeout=0.3)
            if leds is not None and decode_leds(leds)["caps_lock"]:
                kbd.tap(0, [keymap.NAMED["CAPSLOCK"]])
            # Send the opener (launcher or terminal), then hand over to the user.
            if opener:
                for ev in opener:
                    if ev[0] == "delay":
                        time.sleep(ev[1] / 1000.0)
                    else:
                        kbd.tap(ev[1], ev[2])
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
                events=sent, device=transport.describe(kind, device, bridge),
                user=os.environ.get("SUDO_USER") or os.environ.get("USER", ""),
            )
            sendlog.append(entry, log_path)
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(
        description="Relay what you type to the host as keystrokes.")
    p.add_argument("--transport", choices=transport.CHOICES,
                   default=transport.USB,
                   help="usb types over the Pi's own USB keyboard gadget; ble "
                        "sends to a Bluetooth bridge board (default: usb)")
    p.add_argument("--bridge", default=None, metavar="PORT",
                   help="serial port of the Bluetooth bridge, with --transport ble")
    p.add_argument("-d", "--device", default="/dev/hidg0",
                   help="HID gadget device (default: /dev/hidg0)")
    p.add_argument("-l", "--layout", default="us",
                   help="keyboard layout / keymap (default: us)")
    p.add_argument("-t", "--target", default=None,
                   help="target OS profile, so live typing can offer to open its "
                        "launcher or a terminal first")
    p.add_argument("--log", default=sendlog.DEFAULT_PATH, help="send log to append to")
    p.add_argument("--no-log", action="store_true", help="do not record the session")
    args = p.parse_args(argv)
    target = load_target(args.target) if args.target else None
    return run(args.device, load_keymap(args.layout), target, args.log,
               not args.no_log, kind=args.transport, bridge=args.bridge)


if __name__ == "__main__":
    raise SystemExit(main())
