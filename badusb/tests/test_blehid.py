"""Tests for the Bluetooth keyboard transport's wire format and surface."""
import inspect
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import blehid  # noqa: E402
import hid  # noqa: E402


class EncodeTests(unittest.TestCase):
    def test_frames_a_report_as_hex(self):
        report = hid.build_report(hid.LED_CAPS_LOCK, [0x04])
        self.assertEqual(blehid.encode_report(report), "R 0200040000000000\n")

    def test_empty_report(self):
        self.assertEqual(blehid.encode_report(hid.build_report()),
                         "R 0000000000000000\n")

    def test_round_trips_back_to_the_same_bytes(self):
        for mod, keys in ((0, []), (1, [4]), (0x0F, [4, 5, 6, 7, 8, 9])):
            report = hid.build_report(mod, keys)
            body = blehid.encode_report(report).split()[1]
            self.assertEqual(bytes.fromhex(body), report)

    def test_rejects_a_wrong_sized_report(self):
        for bad in (b"", b"\x00" * 7, b"\x00" * 9):
            with self.assertRaises(ValueError):
                blehid.encode_report(bad)


class StatusTests(unittest.TestCase):
    def test_ready(self):
        self.assertEqual(blehid.parse_status("READY"), ("ready", None))

    def test_link_up_and_down(self):
        self.assertEqual(blehid.parse_status("LINK up"), ("link", True))
        self.assertEqual(blehid.parse_status("LINK down"), ("link", False))

    def test_led_byte(self):
        self.assertEqual(blehid.parse_status("LED 02"), ("led", 0x02))
        self.assertEqual(blehid.parse_status("LED ff"), ("led", 0xFF))

    def test_error_text_is_kept(self):
        self.assertEqual(blehid.parse_status("ERR not paired"),
                         ("err", "not paired"))

    def test_noise_is_ignored_rather_than_failing(self):
        # The bridge shares this pipe with CircuitPython's own output.
        for line in ("", "   ", "Traceback (most recent call last):",
                     "Adafruit CircuitPython 8.1.0", "LED zz", None):
            self.assertEqual(blehid.parse_status(line), (None, None))

    def test_is_case_insensitive_on_the_keyword(self):
        self.assertEqual(blehid.parse_status("ready"), ("ready", None))
        self.assertEqual(blehid.parse_status("Link Up"), ("link", True))


class SurfaceTests(unittest.TestCase):
    """The player swaps transports, so the two must look the same."""

    def test_same_public_methods_as_the_usb_transport(self):
        usb = {n for n, _ in inspect.getmembers(hid.HIDKeyboard, inspect.isfunction)
               if not n.startswith("_")}
        ble = {n for n, _ in inspect.getmembers(blehid.BLEKeyboard, inspect.isfunction)
               if not n.startswith("_")}
        self.assertTrue(usb <= ble, "BLE transport is missing: %s" % (usb - ble))

    def test_both_are_context_managers(self):
        for cls in (hid.HIDKeyboard, blehid.BLEKeyboard):
            self.assertTrue(hasattr(cls, "__enter__") and hasattr(cls, "__exit__"))

    def test_tap_and_read_leds_take_the_same_arguments(self):
        for name in ("tap", "read_leds"):
            self.assertEqual(
                list(inspect.signature(getattr(hid.HIDKeyboard, name)).parameters),
                list(inspect.signature(getattr(blehid.BLEKeyboard, name)).parameters),
                "%s differs between the transports" % name)

    def test_press_delay_is_configurable_on_both(self):
        for cls in (hid.HIDKeyboard, blehid.BLEKeyboard):
            self.assertIn("press_delay", inspect.signature(cls).parameters)


if __name__ == "__main__":
    unittest.main()
