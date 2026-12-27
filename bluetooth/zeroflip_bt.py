#!/usr/bin/env python3
"""ZeroFlip Bluetooth: listen to what the air around you is advertising.

    sudo ./zeroflip_bt.py scan                 # 10 seconds, passive
    sudo ./zeroflip_bt.py scan -s 30 --active  # ask devices for their names
    sudo ./zeroflip_bt.py watch AA:BB:CC:DD:EE:FF
    sudo ./zeroflip_bt.py info
    sudo ./zeroflip_bt.py capture -s 30 -o /tmp/air.pcap

Advertisements only. The Pi's radio has no monitor mode, so connections
between other devices cannot be heard - see the module README.
"""

import argparse
import os
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import advertising                                            # noqa: E402
import hciscan                                                # noqa: E402
import nanoscan                                               # noqa: E402


class Device:
    """Everything heard from one address, folded together.

    A device's name often arrives in a separate scan response from the
    advertisement that carries its services, so neither packet alone
    describes it. Fields are kept from the first packet that had them.
    """

    def __init__(self, report):
        self.address = report.address
        self.addressing = report.addressing
        self.kind = report.kind
        self.first_seen = self.last_seen = time.monotonic()
        self.count = 0
        self.rssi = report.rssi
        self.best_rssi = report.rssi
        self.fields = {}
        self.scan_response = False
        self.update(report)

    def update(self, report):
        self.count += 1
        self.last_seen = time.monotonic()
        self.rssi = report.rssi
        self.best_rssi = max(self.best_rssi, report.rssi)
        if report.is_scan_response:
            self.scan_response = True
        else:
            self.kind = report.kind
        for key, value in advertising.describe(report.data).items():
            if key != "records":
                self.fields.setdefault(key, value)

    @property
    def name(self):
        return self.fields.get("name")

    @property
    def summary(self):
        return advertising.summary(self.fields)


PI, NANO = "pi", "nano"


def open_scanner(args):
    """The scanner for the chosen radio.

    Both give back the same Reports carrying raw advertising bytes, so
    everything past this point - decoding, folding, display - is the same
    whichever radio was used.
    """
    if getattr(args, "radio", PI) == NANO:
        return nanoscan.NanoScanner(port=args.port, active=args.active)
    return hciscan.Scanner(device=args.device, active=args.active)


def collect(scanner, seconds, on_new=None):
    """Scan for this long, returning devices keyed by address."""
    devices = {}
    with scanner:
        for report in scanner.listen(seconds):
            known = devices.get(report.address)
            if known is None:
                known = devices[report.address] = Device(report)
                if on_new:
                    on_new(known)
            else:
                known.update(report)
    return devices


def bar(rssi):
    """A rough signal bar. RSSI is not distance, but it does track it."""
    steps = max(0, min(4, (rssi + 100) // 13))
    return "#" * steps + "." * (4 - steps)


def cmd_scan(args):
    print("Listening for %d seconds (%s scan) on %s. Advertisements only."
          % (args.seconds, "active" if args.active else "passive",
             "the nice!nano" if args.radio == NANO else "the Pi's radio"))
    if args.active:
        print("Active scanning transmits scan requests, so it is not quiet.")
    print()

    def announce(dev):
        print("  + %-17s %4d dBm  %s"
              % (dev.address, dev.rssi, dev.summary or ""))

    scanner = open_scanner(args)
    try:
        devices = collect(scanner, args.seconds, announce)
    except hciscan.ScanError as exc:
        print("\n%s" % exc, file=sys.stderr)
        return 1
    lost = getattr(scanner, "lost", 0)
    if lost:
        # The board counts what it heard; a gap means lines were dropped on
        # the way back, not that the room went quiet.
        print("\n%d advertisement%s were lost between the board and here."
              % (lost, "" if lost == 1 else "s"))

    named = [d for d in devices.values() if d.name]
    print("\n%d device%s heard, %d of them named.\n"
          % (len(devices), "" if len(devices) == 1 else "s", len(named)))
    if not devices:
        print("Nothing advertised in that time. Phones mostly stay quiet "
              "unless\ntheir Bluetooth settings screen is open.")
        return 0

    order = sorted(devices.values(), key=lambda d: -d.best_rssi)
    print("  %-17s %-5s %-6s %-5s %s"
          % ("ADDRESS", "RSSI", "SIGNAL", "SEEN", "WHAT IT SAYS IT IS"))
    for dev in order:
        print("  %-17s %4d  %-6s %5d %s"
              % (dev.address, dev.best_rssi, bar(dev.best_rssi), dev.count,
                 dev.summary or "-"))
    print()
    print("Addresses marked random are usually rotating privacy addresses: "
          "the\nsame phone will look like a different device later on.")
    return 0


def cmd_watch(args):
    target = args.address.upper()
    print("Following %s for %d seconds. Ctrl-C to stop early.\n"
          % (target, args.seconds))
    heard = 0
    try:
        with open_scanner(args) as scan:
            for report in scan.listen(args.seconds):
                if report.address.upper() != target:
                    continue
                heard += 1
                described = advertising.describe(report.data)
                print("  %s  %4d dBm  %-6s %s"
                      % (time.strftime("%H:%M:%S"), report.rssi,
                         bar(report.rssi),
                         advertising.summary(described) or report.kind))
    except hciscan.ScanError as exc:
        print("\n%s" % exc, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print()
    if not heard:
        print("\nNothing heard from %s. It may have stopped advertising, or "
              "be\nusing a rotating address that has since changed." % target)
        return 1
    print("\n%d packets from %s." % (heard, target))
    return 0


def cmd_info(args):
    """What the adapter is and what it can do, read from the system."""
    path = "/sys/class/bluetooth/hci%d" % args.device
    if not os.path.isdir(path):
        print("No hci%d. Is the radio enabled?" % args.device, file=sys.stderr)
        return 1
    print("  %-10s: hci%d" % ("Adapter", args.device))
    try:
        print("  %-10s: %s" % ("Address", hciscan.read_bd_addr(args.device)))
    except hciscan.HCIError as exc:
        # Say so rather than printing nothing: a blank line here reads as
        # "no address", which is a different thing from "could not ask".
        print("  %-10s: could not read it (%s)" % ("Address", exc))
    print()
    print("  Hears     : advertisements, and connections this Pi is part of")
    print("  Cannot    : sniff connections between other devices - the radio")
    print("              has no monitor mode, whatever the scan settings")
    print("  Shares    : one chip and antenna with Wi-Fi, so a long scan")
    print("              slows anything running over Wi-Fi, SSH included")
    return 0


def cmd_capture(args):
    """Record HCI traffic to a pcap, for reading in Wireshark later.

    This is everything the host and controller say to each other, so it
    covers connections this Pi is part of - decrypted and parsed, which a
    radio sniffer could not give you - but still not other people's.
    """
    if shutil.which("btmon") is None:
        print("btmon is not installed (apt install bluez)", file=sys.stderr)
        return 1
    target = os.path.abspath(args.output)
    print("Capturing HCI traffic to %s for %d seconds..."
          % (target, args.seconds))
    try:
        subprocess.run(["btmon", "-w", target], timeout=args.seconds,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        pass                            # the only way btmon ever stops
    except KeyboardInterrupt:
        pass
    if not os.path.exists(target):
        print("btmon wrote nothing - it needs root.", file=sys.stderr)
        return 1
    print("Wrote %s (%d bytes). Open it with Wireshark."
          % (target, os.path.getsize(target)))
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        description="Listen to Bluetooth LE advertising with the Pi's radio.")
    parser.add_argument("--device", type=int, default=0, metavar="N",
                        help="adapter number (default: hci0)")
    subs = parser.add_subparsers(dest="command")

    def radio_options(sub):
        """The radio choice belongs to the commands that actually listen."""
        sub.add_argument("--radio", choices=(PI, NANO), default=PI,
                         help="which radio to listen with: the Pi's own, or "
                              "the nice!nano bridge board, which has an "
                              "aerial of its own and does not share one "
                              "with Wi-Fi")
        sub.add_argument("--port", default=nanoscan.DEFAULT_PORT,
                         help="the board's data serial, for --radio nano")
        sub.add_argument("--active", action="store_true",
                         help="ask devices for their names (transmits)")
        return sub

    scan = radio_options(
        subs.add_parser("scan", help="list what is advertising nearby"))
    scan.add_argument("-s", "--seconds", type=int, default=10)
    scan.set_defaults(func=cmd_scan)

    watch = radio_options(
        subs.add_parser("watch", help="follow one device's signal"))
    watch.add_argument("address")
    watch.add_argument("-s", "--seconds", type=int, default=30)
    watch.set_defaults(func=cmd_watch)

    info = subs.add_parser("info", help="what this radio is and is not")
    info.set_defaults(func=cmd_info)

    capture = subs.add_parser("capture", help="record HCI traffic to a pcap")
    capture.add_argument("-s", "--seconds", type=int, default=30)
    capture.add_argument("-o", "--output", default="/tmp/zeroflip-hci.pcap")
    capture.set_defaults(func=cmd_capture)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 2
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
