"""Tests for folding many packets into one device.

A device is not one packet. Its name often arrives in a scan response and its
services in the advertisement, so a listing built from whichever packet
happened to arrive last would show a different device each second.
"""
import contextlib
import io
import os
import struct
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import advertising as ad      # noqa: E402
import hciscan                # noqa: E402
import zeroflip_bt as bt      # noqa: E402

ADDRESS = "AA:BB:CC:DD:EE:FF"


def record(ad_type, payload):
    return bytes([len(payload) + 1, ad_type]) + payload


def report(data, rssi=-60, event_type=0x00, channel=None):
    return hciscan.Report(ADDRESS, 0x01, event_type, rssi, data,
                          channel=channel)


class DeviceTests(unittest.TestCase):

    def test_channels_are_tracked_when_reported(self):
        device = bt.Device(report(b"", channel=37))
        device.update(report(b"", channel=39))
        device.update(report(b"", channel=37))
        self.assertEqual(device.channels, {37: 2, 39: 1})

    def test_channels_stay_empty_without_channel_metadata(self):
        device = bt.Device(report(b""))
        self.assertEqual(device.channels, {})

    def test_a_scan_response_completes_the_advertisement(self):
        # The advertisement carries the services, the scan response the name;
        # neither alone describes the device.
        services = report(record(ad.UUID16_COMPLETE, struct.pack("<H", 0x1812)))
        name = report(record(ad.COMPLETE_NAME, b"Someone's Keyboard"),
                      event_type=0x04)
        device = bt.Device(services)
        device.update(name)
        self.assertEqual(device.name, "Someone's Keyboard")
        self.assertEqual(device.fields["services"], [0x1812])
        self.assertTrue(device.scan_response)
        self.assertIn("Human Interface Device", device.summary)

    def test_a_later_empty_packet_does_not_erase_what_is_known(self):
        # Most packets from a device carry less than the first one did.
        device = bt.Device(report(record(ad.COMPLETE_NAME, b"Speaker")))
        for _ in range(5):
            device.update(report(b""))
        self.assertEqual(device.name, "Speaker")
        self.assertEqual(device.count, 6)

    def test_the_strongest_signal_is_kept_not_the_latest(self):
        # RSSI swings several dB packet to packet; the best is the stabler
        # figure to sort a listing by.
        device = bt.Device(report(b"", rssi=-80))
        device.update(report(b"", rssi=-55))
        device.update(report(b"", rssi=-83))
        self.assertEqual(device.best_rssi, -55)
        self.assertEqual(device.rssi, -83)       # last heard, for watching

    def test_a_nameless_device_stays_nameless(self):
        device = bt.Device(report(record(ad.FLAGS, b"\x06")))
        self.assertIsNone(device.name)
        self.assertEqual(device.summary, "")

    def test_a_scan_response_does_not_become_the_advertising_kind(self):
        # "scan response" describes a packet, not a device; the device is
        # still connectable or not.
        device = bt.Device(report(b"", event_type=0x00))
        device.update(report(b"", event_type=0x04))
        self.assertEqual(device.kind, "connectable")


class SignalBarTests(unittest.TestCase):

    def test_stronger_signals_get_more_bars(self):
        self.assertEqual(bt.bar(-30).count("#"), 4)
        self.assertEqual(bt.bar(-95).count("#"), 0)
        self.assertGreater(bt.bar(-50).count("#"), bt.bar(-80).count("#"))

    def test_it_never_runs_off_the_end(self):
        # RSSI from a radio can be absurd; a listing must not break over it.
        for rssi in (0, -1, -127, 20, -200):
            self.assertEqual(len(bt.bar(rssi)), 4, rssi)


class ParserTests(unittest.TestCase):

    def test_every_subcommand_is_reachable(self):
        parser = bt.build_parser()
        for command in ("scan", "watch", "info", "capture"):
            args = parser.parse_args(
                [command] + (["AA:BB:CC:DD:EE:FF"] if command == "watch" else []))
            self.assertTrue(callable(args.func), command)

    def test_scanning_is_passive_unless_asked(self):
        # Active scanning transmits, so it should never be the thing that
        # happens because someone did not pass a flag.
        self.assertFalse(bt.build_parser().parse_args(["scan"]).active)
        self.assertTrue(bt.build_parser().parse_args(["scan", "--active"]).active)

    def test_no_command_is_not_an_error_but_is_not_success(self):
        # It prints usage, which belongs on the user's terminal and not in
        # the middle of a test run.
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            self.assertEqual(bt.main([]), 2)
        self.assertIn("usage:", printed.getvalue())


if __name__ == "__main__":
    unittest.main()
