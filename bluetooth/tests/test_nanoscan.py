"""Tests for scanning with the nice!nano instead of the Pi's radio.

The point of the second radio is that a scan from either decodes with the
same code, so what matters here is that the board's lines turn into the same
Reports the Pi's controller produces.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import advertising          # noqa: E402
import hciscan              # noqa: E402
import nanoscan             # noqa: E402
import zeroflip_bt as bt    # noqa: E402


class ParseLineTests(unittest.TestCase):

    def test_an_advertisement_becomes_the_same_report_shape(self):
        kind, report = nanoscan.parse_line(
            "ADV AA:BB:CC:DD:EE:FF 1 -55 0 020106")
        self.assertEqual(kind, "advert")
        self.assertIsInstance(report, hciscan.Report)
        self.assertEqual(report.address, "AA:BB:CC:DD:EE:FF")
        self.assertEqual(report.rssi, -55)
        self.assertEqual(report.data, b"\x02\x01\x06")
        self.assertFalse(report.is_scan_response)

    def test_the_bytes_reach_the_shared_decoder_unchanged(self):
        # This is the whole point: one decoder, either radio.
        advert = ("ADV AA:BB:CC:DD:EE:FF 1 -40 0 "
                  "020106030312180319c1030f094d61676963204b6579626f617264")
        _, report = nanoscan.parse_line(advert)
        described = advertising.describe(report.data)
        self.assertEqual(described["name"], "Magic Keyboard")
        self.assertEqual(described["appearance"], "keyboard")

    def test_a_scan_response_is_marked(self):
        _, report = nanoscan.parse_line("ADV AA:BB:CC:DD:EE:FF 0 -55 1 00")
        self.assertTrue(report.is_scan_response)

    def test_address_types_collapse_to_public_or_random(self):
        # The board reports _bleio's finer types; a listing shows the two the
        # HCI layer does, so they are mapped rather than shown as numbers.
        public = nanoscan.parse_line("ADV AA:BB:CC:DD:EE:FF 0 -5 0 00")[1]
        self.assertEqual(public.addressing, "public")
        for kind in (1, 2, 3):
            report = nanoscan.parse_line(
                "ADV AA:BB:CC:DD:EE:FF %d -5 0 00" % kind)[1]
            self.assertEqual(report.addressing, "random", kind)

    def test_the_finish_line_carries_what_the_board_heard(self):
        self.assertEqual(nanoscan.parse_line("SCANNED 12"), ("done", 12))

    def test_a_refusal_is_an_error(self):
        kind, text = nanoscan.parse_line(
            "ERR scanning would disturb the connected host")
        self.assertEqual(kind, "error")
        self.assertIn("connected host", text)

    def test_the_boards_other_chatter_is_ignored(self):
        # It shares this serial with its own status lines and CircuitPython's
        # output; neither is a scan result nor a failure.
        for line in ("", "   ", "LINK up", "DIAG mode=1 kbd=True", None,
                     "Adafruit CircuitPython 8.1.0", "READY"):
            self.assertEqual(nanoscan.parse_line(line), (None, None))

    def test_a_malformed_advertisement_yields_nothing_rather_than_raising(self):
        for line in ("ADV", "ADV AA:BB:CC:DD:EE:FF", "ADV a b c d e",
                     "ADV AA:BB:CC:DD:EE:FF 0 -5 0 xyz",
                     "ADV AA:BB:CC:DD:EE:FF 0 -5 0 012"):
            kind, value = nanoscan.parse_line(line)
            self.assertEqual(kind, "advert", line)
            self.assertIsNone(value, line)

    def test_a_count_that_is_not_a_number(self):
        self.assertEqual(nanoscan.parse_line("SCANNED lots"), ("done", 0))


class RadioChoiceTests(unittest.TestCase):

    def _args(self, *argv):
        return bt.build_parser().parse_args(list(argv))

    def test_the_pi_is_the_default(self):
        args = self._args("scan")
        self.assertEqual(args.radio, bt.PI)
        self.assertIsInstance(bt.open_scanner(args), hciscan.Scanner)

    def test_asking_for_the_board_gets_the_board(self):
        args = self._args("scan", "--radio", "nano")
        scanner = bt.open_scanner(args)
        self.assertIsInstance(scanner, nanoscan.NanoScanner)
        self.assertEqual(scanner.port, nanoscan.DEFAULT_PORT)

    def test_the_board_port_can_be_pointed_elsewhere(self):
        args = self._args("scan", "--radio", "nano", "--port", "/dev/ttyACM9")
        self.assertEqual(bt.open_scanner(args).port, "/dev/ttyACM9")

    def test_active_scanning_carries_across_to_the_board(self):
        args = self._args("scan", "--radio", "nano", "--active")
        self.assertTrue(bt.open_scanner(args).active)

    def test_both_failures_are_caught_by_one_type(self):
        # The caller asked for a scan and did not get one; which radio
        # disappointed it is in the message, not in the type it has to catch.
        self.assertTrue(issubclass(nanoscan.NanoError, hciscan.ScanError))
        self.assertTrue(issubclass(hciscan.HCIError, hciscan.ScanError))


class OpeningTests(unittest.TestCase):

    def test_a_missing_board_says_what_to_check(self):
        scanner = nanoscan.NanoScanner(port="/dev/zeroflip-no-such-port")
        with self.assertRaises(nanoscan.NanoError) as caught:
            scanner.__enter__()
        self.assertIn("host mode", str(caught.exception))

    def test_listening_before_opening_is_refused(self):
        scanner = nanoscan.NanoScanner()
        with self.assertRaises(nanoscan.NanoError):
            list(scanner.listen(1))

    def test_available_checks_the_serial_exists(self):
        self.assertFalse(nanoscan.available("/dev/zeroflip-no-such-port"))


if __name__ == "__main__":
    unittest.main()
