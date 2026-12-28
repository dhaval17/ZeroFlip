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
import connection                                             # noqa: E402
import hciscan                                                # noqa: E402
import nanoscan                                               # noqa: E402
import snifferscan                                            # noqa: E402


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
        self.channels = {}
        self.scan_response = False
        self.update(report)

    def update(self, report):
        self.count += 1
        self.last_seen = time.monotonic()
        self.rssi = report.rssi
        self.best_rssi = max(self.best_rssi, report.rssi)
        if report.channel is not None:
            self.channels[report.channel] = \
                self.channels.get(report.channel, 0) + 1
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


PI, NANO, SNIFFER = "pi", "nano", "sniffer"

RADIO_NAMES = {
    PI: "the Pi's radio",
    NANO: "the nice!nano",
    SNIFFER: "the sniffer board",
}

#: Each radio's serial, for when --port is not given. The boards are not
#: interchangeable: CircuitPython offers two serial ports and the sniffer
#: firmware one, so the same board changes address when it is reflashed.
RADIO_PORTS = {
    NANO: nanoscan.DEFAULT_PORT,
    SNIFFER: snifferscan.DEFAULT_PORT,
}


def open_scanner(args):
    """The scanner for the chosen radio.

    All three give back the same Reports carrying raw advertising bytes, so
    everything past this point - decoding, folding, display - is the same
    whichever radio was used.
    """
    radio = getattr(args, "radio", PI)
    port = getattr(args, "port", None) or RADIO_PORTS.get(radio)
    if radio == NANO:
        return nanoscan.NanoScanner(port=port, active=args.active)
    if radio == SNIFFER:
        return snifferscan.SnifferScanner(port=port, active=args.active)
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
    sniffing = args.radio == SNIFFER
    print("Listening for %d seconds (%s scan) on %s. Advertisements only."
          % (args.seconds,
             "passive" if sniffing or not args.active else "active",
             RADIO_NAMES.get(args.radio, args.radio)))
    if args.active and sniffing:
        print("This board only receives, so the scan is passive whatever is\n"
              "asked of it. It does still pick up the replies other people's\n"
              "scanners draw out, which is where many names come from.")
    elif args.active:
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
    if lost and sniffing:
        # Nothing was lost on the way here: these arrived and their checksum
        # did not match, so the bytes cannot be trusted. A large share means
        # a weak or crowded channel rather than a quiet room.
        print("\n%d packet%s failed the checksum and %s ignored."
              % (lost, "" if lost == 1 else "s",
                 "was" if lost == 1 else "were"))
    elif lost:
        # The board counts what it heard; a gap means lines were dropped on
        # the way back, not that the room went quiet.
        print("\n%d advertisement%s were lost between the board and here."
              % (lost, "" if lost == 1 else "s"))

    channels = getattr(scanner, "channels", None)
    if channels:
        # Only this radio can say; the other two merge the three channels.
        print("Heard on channel%s %s."
              % ("" if len(channels) == 1 else "s",
                 ", ".join("%d (%d packets)" % (c, n)
                           for c, n in sorted(channels.items()))))

    named = [d for d in devices.values() if d.name]
    print("\n%d device%s heard, %d of them named.\n"
          % (len(devices), "" if len(devices) == 1 else "s", len(named)))
    if not devices:
        print("Nothing advertised in that time. Phones mostly stay quiet "
              "unless\ntheir Bluetooth settings screen is open.")
        return 0

    order = sorted(devices.values(), key=lambda d: -d.best_rssi)
    show_channels = any(d.channels for d in order)
    if show_channels:
        print("  %-17s %-5s %-6s %-5s %-8s %s"
              % ("ADDRESS", "RSSI", "SIGNAL", "SEEN", "CHANNELS",
                 "WHAT IT SAYS IT IS"))
        for dev in order:
            ch_text = ",".join(str(c) for c in sorted(dev.channels)) or "-"
            print("  %-17s %4d  %-6s %5d %-8s %s"
                  % (dev.address, dev.best_rssi, bar(dev.best_rssi),
                     dev.count, ch_text, dev.summary or "-"))
    else:
        print("  %-17s %-5s %-6s %-5s %s"
              % ("ADDRESS", "RSSI", "SIGNAL", "SEEN", "WHAT IT SAYS IT IS"))
        for dev in order:
            print("  %-17s %4d  %-6s %5d %s"
                  % (dev.address, dev.best_rssi, bar(dev.best_rssi),
                     dev.count, dev.summary or "-"))

    active_scanners = getattr(scanner, "scanners", None)
    if active_scanners:
        print("\nActive scanners sending SCAN_REQ:")
        print("  %-17s %-5s %s" % ("SCANNER", "SEEN", "CHANNELS"))
        ranked = sorted(active_scanners.items(),
                        key=lambda item: -sum(item[1].values()))
        for addr, by_ch in ranked:
            total = sum(by_ch.values())
            ch_counts = ", ".join("%d (%d)" % (c, n)
                                  for c, n in sorted(by_ch.items()))
            print("  %-17s %5d %s" % (addr, total, ch_counts))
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


def cmd_follow(args):
    """Follow one device into its connections, with the sniffer board."""
    if args.radio != SNIFFER:
        print("Following a connection needs the sniffer board — it is the one\n"
              "thing the other two radios cannot do, because a Bluetooth stack\n"
              "only reports what is addressed to it. Pick it with\n"
              "--radio sniffer, or Radio in the menu.", file=sys.stderr)
        return 2
    target = args.address.upper()
    try:
        snifferscan.address_bytes(target)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2

    print("Following %s for %d seconds. Only this device is reported, so\n"
          "silence means it is not on the air — not that the room is quiet.\n"
          % (target, args.seconds))

    scanner = snifferscan.SnifferScanner(
        port=getattr(args, "port", None) or RADIO_PORTS[SNIFFER])
    now = time.strftime
    adverts = scan_reqs = packets = empties = ciphered = connections = 0
    announced = 0.0
    last_summary = None
    encrypted = False

    def say(text):
        print("  %s  %s" % (now("%H:%M:%S"), text))

    def fmt_radio(event, rssi=None):
        ch = "ch=%02d" % event.channel if event is not None else "ch=--"
        power = rssi if rssi is not None else (
            event.rssi if event is not None else None)
        if power is None:
            return ch
        return "%s  %4d dBm" % (ch, power)

    try:
        with scanner:
            random_address = args.address_type == "random"
            if args.address_type == "auto":
                # The board needs to be told whether the address is random,
                # and gets it wrong silently: it simply never finds anything.
                # Cheaper to listen for a moment than to make anyone look it
                # up.
                print("Listening for %s to see how it advertises..." % target)
                heard = None
                for report in scanner.listen(args.learn):
                    if report.address.upper() == target:
                        heard = report.address_type
                        break
                if heard is None:
                    print("Not heard yet — assuming a public address. If "
                          "nothing comes\nof it, try --address-type random.\n")
                else:
                    random_address = heard == snifferscan.RANDOM
                    print("It uses a %s address.\n"
                          % ("random" if random_address else "public"))
            for seen in scanner.follow(target, args.seconds,
                                       args.only_advertisements,
                                       random_address):
                if isinstance(seen, snifferscan.Advert):
                    adverts += 1
                    summary = advertising.summary(
                        advertising.describe(seen.report.data))
                    if summary:
                        last_summary = summary
                    # A device can advertise a hundred times a second; one
                    # line each would bury the connection when it comes.
                    if time.monotonic() - announced > 5:
                        announced = time.monotonic()
                        say("advertising   %s  %s"
                            % (fmt_radio(seen.event, seen.report.rssi),
                               summary or last_summary or seen.report.kind))
                elif isinstance(seen, snifferscan.ScanRequest):
                    scan_reqs += 1
                    say("scan request  %s  from %s"
                        % (fmt_radio(seen.event), seen.scanner))
                elif isinstance(seen, snifferscan.Connected):
                    connections += 1
                    encrypted = False
                    if seen.event is not None:
                        say("*** connected ***  %s" % fmt_radio(seen.event))
                    else:
                        say("*** connected ***")
                    if seen.info is not None:
                        info = seen.info
                        print("            %s -> %s"
                              % (info.initiator, info.advertiser))
                        print("            AA 0x%08x · interval %.2f ms · "
                              "timeout %d ms · latency %d · hop %d · %d/37 ch"
                              % (info.access_address, info.interval_ms,
                                 info.timeout_ms, info.latency, info.hop,
                                 info.active_channels))
                elif isinstance(seen, snifferscan.Disconnected):
                    say("*** disconnected ***")
                    encrypted = False
                else:
                    packets += 1
                    if seen.pdu.is_empty:
                        empties += 1
                        if not args.all:
                            continue
                    if encrypted:
                        ciphered += 1
                    say("  %s  %s"
                        % (fmt_radio(seen.event),
                           connection.describe(seen.pdu, encrypted)))
                    if connection.starts_encryption(seen.pdu) and not encrypted:
                        encrypted = True
                        print("            from here the connection is "
                              "encrypted: sizes only,\n"
                              "            and no way to read what is inside")
    except hciscan.ScanError as exc:
        print("\n%s" % exc, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print()

    print("\n%d advertisement%s, %d connection%s, %d packet%s inside them"
          % (adverts, "" if adverts == 1 else "s",
             connections, "" if connections == 1 else "s",
             packets, "" if packets == 1 else "s"))
    if scan_reqs:
        print("%d scan request%s targeting %s."
              % (scan_reqs, "" if scan_reqs == 1 else "s", target))
    if packets:
        print("%d of those were empty keep-alives%s."
              % (empties, "" if args.all else ", not shown"))
    if ciphered:
        print("%d were encrypted, so only their size is known."
              % ciphered)
    adv_ch = getattr(scanner, "adv_channels", None)
    if adv_ch:
        print("Advertising channels: %s."
              % ", ".join("%d (%d)" % (c, n) for c, n in sorted(adv_ch.items())))
    data_ch = getattr(scanner, "data_channels", None)
    if data_ch:
        print("Data channels hopped (%d): %s."
              % (len(data_ch),
                 ", ".join("%d (%d)" % (c, n) for c, n in sorted(data_ch.items()))))
    if scanner.lost:
        print("%d packet%s failed the checksum and %s ignored."
              % (scanner.lost, "" if scanner.lost == 1 else "s",
                 "was" if scanner.lost == 1 else "were"))
    if getattr(scanner, "strays", 0):
        print("%d advertisement%s from other devices came through the "
              "board's filter and %s ignored."
              % (scanner.strays, "" if scanner.strays == 1 else "s",
                 "was" if scanner.strays == 1 else "were"))
    if adverts and not connections and not args.only_advertisements:
        print("No connection seen. CONNECT_IND is one packet on channel 37, "
              "38 or 39;\ntry connecting again (disconnect first if a "
              "previous attempt stayed up).")
    if not adverts and not packets:
        print("Nothing from that address. It may be asleep, already in a\n"
              "connection the board did not see start, or using a private\n"
              "address that has since changed.")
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
        sub.add_argument("--radio", choices=(PI, NANO, SNIFFER), default=PI,
                         help="which radio to listen with: the Pi's own, the "
                              "nice!nano bridge board, which has an aerial of "
                              "its own and does not share one with Wi-Fi, or "
                              "a board running nRF Sniffer firmware, which "
                              "hears all three advertising channels and the "
                              "exchanges between other devices")
        sub.add_argument("--port", default=None,
                         help="the board's serial, for --radio nano (default "
                              "%s) or --radio sniffer (default %s)"
                              % (nanoscan.DEFAULT_PORT,
                                 snifferscan.DEFAULT_PORT))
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

    chase = radio_options(
        subs.add_parser("follow", help="follow one device into a connection "
                                       "(sniffer board only)"))
    chase.add_argument("address")
    chase.add_argument("-s", "--seconds", type=int, default=60)
    chase.add_argument("--all", action="store_true",
                       help="show empty keep-alives too, not just real traffic")
    chase.add_argument("--only-advertisements", action="store_true",
                       dest="only_advertisements",
                       help="stay on the advertising channels and do not "
                            "follow it into a connection")
    chase.add_argument("--address-type", choices=("auto", "public", "random"),
                       default="auto", dest="address_type",
                       help="whether the address is a random one. The board "
                            "has to be told, and gets it wrong silently; "
                            "auto listens first and works it out")
    chase.add_argument("--learn", type=int, default=6, metavar="SECONDS",
                       help="how long to listen before following, to work "
                            "out the address type (default 6)")
    chase.set_defaults(func=cmd_follow)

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
