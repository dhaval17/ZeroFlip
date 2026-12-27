#!/usr/bin/env python3
"""Talk to the Bluetooth bridge board: is it there, is it paired, what mode?

This is the diagnostic half of `blehid.py`. The player only needs to know
whether a host is connected; when it is not, the question is *why*, and that
is what this answers - board enumerated, serial port present, firmware
responding, Bluetooth link up, HID protocol mode.

    ./bridgectl.py status          # one line per check, for the menu
    ./bridgectl.py check           # which host, and is it listening? types nothing
    ./bridgectl.py ping            # exit 0 only if a host is connected
    ./bridgectl.py restart         # make the board run code.py again
    ./bridgectl.py drop            # disconnect the current host, advertise again
    ./bridgectl.py interval        # estimate the link's connection interval
    ./bridgectl.py forget          # erase every pairing saved on the board
    ./bridgectl.py watch           # follow LINK / LED lines until Ctrl-C

One trap is worth knowing about. CircuitPython stops code.py and drops to the
REPL as soon as *any* byte arrives on its console serial - "press any key to
enter the REPL" means exactly that, and merely opening the console port with a
terminal is enough to do it. The bridge then looks plugged in and enumerated
while answering nothing, because code.py is no longer running. Nothing here
opens the console except `restart`, which uses it deliberately to put the board
back to work.

Exit status is 0 when the thing asked about is true, 1 when it is not, so the
shell menu can branch on it.
"""
import argparse
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import blehid  # noqa: E402

#: USB vendor:product the nice!nano presents while running CircuitPython.
BOARD_USB_ID = "239a:80b4"

#: CircuitPython's REPL console. The bridge's data serial is the *second* CDC
#: interface; this is the first, and opening it stops code.py.
CONSOLE_PORT = "/dev/ttyACM0"


def _open(port, settle=0.4):
    """Open the bridge's data serial, with DTR asserted.

    DTR matters more than it looks: CircuitPython's `usb_cdc.data.connected` is
    false until the host asserts it, and the bridge drops every reply while it
    is false. pyserial asserts DTR on open by default, so this is really a
    guard against that default ever changing underfoot.
    """
    import serial
    s = serial.Serial()
    s.port = port
    s.baudrate = blehid.BAUDRATE
    s.timeout = 0.3
    s.dtr = True
    s.open()
    time.sleep(settle)
    s.reset_input_buffer()
    return s


def ask(port, command, tries=3, wait=2.0, want=""):
    """Send a one-letter command and return the lines the bridge sends back.

    With `want`, lines not starting with it are skipped, so a LINK or LED line
    that happens to arrive first is not mistaken for the answer.
    """
    import serial
    try:
        s = _open(port)
    except serial.SerialException as exc:
        raise blehid.BLEError("cannot open %s: %s" % (port, exc))
    try:
        for attempt in range(tries):
            s.write(command.encode() + b"\n")
            s.flush()
            lines = []
            deadline = time.monotonic() + wait
            while time.monotonic() < deadline:
                raw = s.readline()
                if not raw:
                    continue
                line = raw.decode("utf-8", "replace").strip()
                if line.startswith(want) and line:
                    lines.append(line)
                    break
            if lines:
                return lines
            # A board that has been idle since boot sometimes misses the first
            # line; CircuitPython also prints its own banner down this pipe.
            time.sleep(0.3)
        return []
    finally:
        s.close()


def board_present():
    """True if the bridge board is enumerated on the Pi's USB port."""
    import subprocess
    try:
        out = subprocess.run(["lsusb"], capture_output=True, text=True,
                             timeout=5).stdout.lower()
    except (OSError, subprocess.SubprocessError):
        return False
    return BOARD_USB_ID in out or "nice!nano" in out


def advertised_name(diag):
    """The name from a DIAG line, which ends with it because a name has spaces."""
    # rpartition, so a name= inside an earlier field cannot win.
    _, sep, name = diag.rpartition("name=")
    name = name.strip()
    return name if sep and name else "the bridge"


def cmd_status(args):
    ok = True

    if board_present():
        print("OK    Board       : nice!nano enumerated on the USB port")
    else:
        ok = False
        print("WARN  Board       : not found by lsusb")
        print("      - plug the nice!nano into the Pi's USB port (OTG adapter)")
        print("      - the port must be in host mode: BadBLE > Enable USB host mode")

    if os.path.exists(args.port):
        print("OK    Serial      : %s present" % args.port)
    else:
        ok = False
        print("WARN  Serial      : %s missing" % args.port)
        print("      - boot.py must enable the data CDC, then the board needs")
        print("        one reset; see BadBLE > Deploy bridge firmware")
        return 0 if ok else 1

    try:
        reply = ask(args.port, "P")
    except blehid.BLEError as exc:
        print("WARN  Firmware    : %s" % exc)
        return 1
    # Read the diagnostics first: the advertised name lives there, and telling
    # the user to look for the wrong one sends them hunting for a device that
    # is not being advertised under that name at all.
    diag = ask(args.port, "D", want="DIAG")
    name = advertised_name(diag[0]) if diag else "the bridge"

    if not reply:
        ok = False
        print("WARN  Firmware    : no reply to a ping on %s" % args.port)
        print("      - code.py is probably not running: anything that opens the")
        print("        board's console serial drops it to the REPL and stops it")
        print("      - fix it with BadBLE > Restart the bridge")
    else:
        kind, value = blehid.parse_status(reply[0])
        if kind == "ready":
            print("OK    Firmware    : responding")
            print("OK    Bluetooth   : a host is paired and connected")
            print("      - only one at a time: the bridge stops advertising while")
            print("        connected, so no other machine can find it until this")
            print("        one goes away. 'Drop the connected host' frees it.")
        elif kind == "link" and value is False:
            print("OK    Firmware    : responding")
            ok = False
            print("WARN  Bluetooth   : advertising as \"%s\", nothing connected"
                  % name)
            print("      - pair from the target: Settings > Bluetooth > %s" % name)
        else:
            ok = False
            print("WARN  Firmware    : unexpected reply %r" % reply[0])

    if diag:
        print("      %s" % diag[0])
        if diag[0].startswith("DIAG") and "adv=False" in diag[0] \
                and "linked=False" in diag[0]:
            print("      - adv=False with nothing connected means the board is not")
            print("        advertising at all; try BadBLE > Restart the bridge")
        if diag[0].startswith("DIAG") and "mode=0" in diag[0]:
            print("      - mode=0 is HID Boot Protocol: the host ignores the report")
            print("        characteristic, so keystrokes would vanish. The bridge")
            print("        routes to the boot characteristic in that case.")
    return 0 if ok else 1


def is_listening(probe):
    """Read a PROBE line: True, False, or None if it does not say.

    A report the host subscribed to waits for the radio; one it did not is
    dropped at once, as fast as the boot-keyboard control write.
    """
    fields = dict(f.split("=", 1) for f in probe.split() if "=" in f)
    try:
        report, boot = int(fields["report_us"]), int(fields["boot_us"])
    except (KeyError, ValueError):
        return None
    # Measured: 0.7x the control unsubscribed; 3.6x (Windows) to 36x (Linux) subscribed.
    return report > 2 * max(boot, 1)


def cmd_check(args):
    """Name the connected host and say whether it is taking keystrokes."""
    try:
        host = ask(args.port, "H", tries=1, wait=15, want="HOST")
        probe = ask(args.port, "T", tries=1, wait=15, want="PROBE")
    except blehid.BLEError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(host[0] if host else "HOST no answer")
    print(probe[0] if probe else "PROBE no answer")
    listening = is_listening(probe[0]) if probe else None
    if listening:
        print("OK    the host is subscribed: keystrokes will be delivered")
    elif listening is False:
        print("WARN  the host is NOT subscribed: keystrokes are silently dropped")
        print("      - remove \"ZeroFlip\" on that machine and pair it again")
    return 0 if listening else 1


def cmd_ping(args):
    try:
        reply = ask(args.port, "P")
    except blehid.BLEError as exc:
        print(exc, file=sys.stderr)
        return 1
    if not reply:
        print("no reply from the bridge on %s" % args.port, file=sys.stderr)
        return 1
    kind, value = blehid.parse_status(reply[0])
    print(reply[0])
    return 0 if kind == "ready" else 1


def cmd_drop(args):
    """Disconnect whatever host holds the bridge, so another can pair.

    A BLE peripheral stops advertising while it is connected, so one machine
    that connects - and reconnects the instant it is dropped - makes the bridge
    invisible to every other machine. Dropping it reopens the door, though a
    host that auto-reconnects will race for the slot again; turn Bluetooth off
    on that machine, or forget the "ZeroFlip" pairing there, to settle it.
    """
    try:
        reply = ask(args.port, "X")
    except blehid.BLEError as exc:
        print(exc, file=sys.stderr)
        return 1
    if not reply:
        print("no reply from the bridge on %s" % args.port, file=sys.stderr)
        return 1
    print(reply[0])
    return 0


def cmd_interval(args):
    """Estimate the connection interval, which sets how fast it is safe to type."""
    reply = ask(args.port, "I", tries=2, wait=20, want="PACE")
    if not reply:
        print("no answer from the bridge", file=sys.stderr)
        return 1
    print(reply[0])
    fields = blehid.parse_pace(reply[0])
    if fields is None:
        if "not connected" in reply[0]:
            print("      - nothing connected, so there is no link to measure")
        else:
            print("      - inconclusive: no write in the burst waited for a")
            print("        connection event, so the burst says nothing about")
            print("        the interval. The player falls back to its default")
            print("        gap rather than trusting a figure made of noise.")
        return 1
    print("      - the link looks like about %.0f ms between connection events"
          % fields["wait_ms"])
    print("      - reports closer together than that share an event, and a host")
    print("        has been seen to drop reports that do; the player spaces them")
    print("        out from this measurement unless --report-gap says otherwise")
    return 0


def cmd_forget(args):
    """Erase the pairings saved on the board. Hosts must remove theirs too."""
    try:
        reply = ask(args.port, "F", tries=1, wait=10, want="FORGOT")
    except blehid.BLEError as exc:
        print(exc, file=sys.stderr)
        return 1
    if not reply:
        print("the bridge did not confirm the erase", file=sys.stderr)
        return 1
    print("every pairing saved on the board is erased")
    return 0


def cmd_restart(args):
    """Make the board run code.py again after it has fallen to the REPL.

    Ctrl-C interrupts whatever is running, Ctrl-D reloads - the same two keys a
    person would press in a terminal. Then the data serial is pinged, because
    the console saying "code.py" only means it started, not that it got as far
    as advertising.
    """
    import serial
    console = args.console
    if not os.path.exists(console):
        print("no console serial at %s" % console, file=sys.stderr)
        return 1
    try:
        c = serial.Serial(console, blehid.BAUDRATE, timeout=0.3)
    except serial.SerialException as exc:
        print("cannot open %s: %s" % (console, exc), file=sys.stderr)
        return 1
    try:
        time.sleep(0.3)
        c.reset_input_buffer()
        c.write(b"\x03")       # Ctrl-C: stop code.py / leave a wedged loop
        c.flush()
        time.sleep(0.6)
        c.write(b"\x04")       # Ctrl-D: reload, which re-runs code.py
        c.flush()
        time.sleep(2.5)
    finally:
        c.close()

    # The board needs a moment to advertise again after a reload.
    for _ in range(4):
        try:
            reply = ask(args.port, "P", tries=1, wait=1.5)
        except blehid.BLEError:
            reply = []
        if reply:
            print("bridge is running again: %s" % reply[0])
            kind, _ = blehid.parse_status(reply[0])
            return 0 if kind in ("ready", "link") else 1
        time.sleep(1.0)
    print("the board was reloaded but is still not answering on %s" % args.port,
          file=sys.stderr)
    return 1


def cmd_watch(args):
    """Follow the bridge's own reports, to watch a pairing happen live."""
    try:
        s = _open(args.port)
    except Exception as exc:
        print("cannot open %s: %s" % (args.port, exc), file=sys.stderr)
        return 1
    print("  Watching %s. Pair or unpair the target to see the link change." % args.port)
    print("  Ctrl-C to stop.")
    s.write(b"P\n")
    s.flush()
    try:
        while True:
            raw = s.readline()
            if not raw:
                continue
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            kind, value = blehid.parse_status(line)
            if kind == "ready":
                print("  a host is paired and connected")
            elif kind == "link":
                print("  Bluetooth link %s" % ("up" if value else "down"))
            elif kind == "led":
                print("  host lock keys changed: 0x%02X" % value)
            elif kind == "err":
                print("  bridge error: %s" % value)
            else:
                print("  %s" % line)
    except KeyboardInterrupt:
        print()
    finally:
        s.close()
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--port", default=blehid.DEFAULT_PORT,
                   help="bridge data serial (default: %s)" % blehid.DEFAULT_PORT)
    sub = p.add_subparsers(dest="cmd")
    p.add_argument("--console", default=CONSOLE_PORT,
                   help="the board's REPL console serial, used only by restart "
                        "(default: %s)" % CONSOLE_PORT)
    for name, fn in (("status", cmd_status), ("check", cmd_check),
                     ("ping", cmd_ping),
                     ("restart", cmd_restart), ("drop", cmd_drop),
                     ("forget", cmd_forget),
                     ("interval", cmd_interval),
                     ("watch", cmd_watch)):
        sp = sub.add_parser(name)
        sp.set_defaults(func=fn)
    args = p.parse_args(argv)
    if not getattr(args, "func", None):
        args.func = cmd_status
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
