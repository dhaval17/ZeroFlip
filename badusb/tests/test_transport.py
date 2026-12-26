"""Tests for choosing between the USB and Bluetooth transports."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import blehid  # noqa: E402
import hid  # noqa: E402
import transport  # noqa: E402


class ChoiceTests(unittest.TestCase):
    def test_usb_returns_a_hid_keyboard_for_a_device_that_exists(self):
        kbd = transport.open_keyboard(transport.USB, device="/dev/null")
        self.assertIsInstance(kbd, hid.HIDKeyboard)
        self.assertEqual(kbd.device, "/dev/null")

    def test_usb_explains_a_missing_gadget_device(self):
        with self.assertRaises(transport.TransportError) as caught:
            transport.open_keyboard(transport.USB, device="/dev/hidg-nope")
        self.assertIn("setup_gadget.sh", str(caught.exception))

    def test_ble_returns_a_ble_keyboard_for_a_port_that_exists(self):
        kbd = transport.open_keyboard(transport.BLE, bridge="/dev/null")
        self.assertIsInstance(kbd, blehid.BLEKeyboard)
        self.assertEqual(kbd.port, "/dev/null")

    def test_ble_explains_a_missing_bridge(self):
        with self.assertRaises(transport.TransportError) as caught:
            transport.open_keyboard(transport.BLE, bridge="/dev/ttyACM-nope")
        self.assertIn("nice!nano", str(caught.exception))

    def test_an_unknown_transport_is_refused(self):
        with self.assertRaises(transport.TransportError):
            transport.open_keyboard("carrier-pigeon")

    def test_press_delay_reaches_both(self):
        usb = transport.open_keyboard(transport.USB, device="/dev/null",
                                      press_delay=0.02)
        ble = transport.open_keyboard(transport.BLE, bridge="/dev/null",
                                      press_delay=0.02)
        self.assertEqual(usb.press_delay, 0.02)
        self.assertEqual(ble.press_delay, 0.02)

    def test_wait_becomes_the_bridge_connect_timeout(self):
        ble = transport.open_keyboard(transport.BLE, bridge="/dev/null", wait=3.5)
        self.assertEqual(ble.connect_timeout, 3.5)


class ErrorTests(unittest.TestCase):
    """One exception type, so a caller need not know which transport failed."""

    def test_ble_errors_are_transport_errors(self):
        self.assertTrue(issubclass(blehid.BLEError, transport.TransportError))

    def test_a_bridge_failure_is_caught_as_a_transport_error(self):
        kbd = blehid.BLEKeyboard(port="/dev/ttyACM-nope", connect_timeout=0.1)
        with self.assertRaises(transport.TransportError):
            kbd.__enter__()


class DescribeTests(unittest.TestCase):
    def test_names_the_path_each_transport_used(self):
        self.assertEqual(
            transport.describe(transport.USB, device="/dev/hidg0"), "/dev/hidg0")
        self.assertEqual(
            transport.describe(transport.BLE, bridge="/dev/ttyACM1"), "/dev/ttyACM1")

    def test_every_choice_has_a_label(self):
        for name in transport.CHOICES:
            self.assertIn(name, transport.LABELS)


if __name__ == "__main__":
    unittest.main()
