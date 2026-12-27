"""Tests for the Bluetooth keyboard transport's wire format and surface."""
import inspect
import os
import sys
import unittest
from unittest import mock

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


class FakeSerial:
    """Stands in for the bridge's serial port, so a send can be tested.

    Records what was written and replays queued reply lines, which is enough
    to cover the two halves the real hardware proved were not covered: a
    report that the bridge rejects, and one it accepts.
    """

    answers = True          # whether pings are answered, as the bridge does

    clock = None            # set by the pacing tests to timestamp writes
    pace = None             # the PACE line to answer an "I" with, if any

    def __init__(self, replies=()):
        self.written = []
        self.times = []
        self._pending = list(replies)

    # -- the bits BLEKeyboard uses --
    @property
    def in_waiting(self):
        return len(self._pending)

    def write(self, data):
        self.written.append(data)
        self.times.append(self.clock.now if self.clock else 0.0)
        if data == b"I\n" and self.pace:
            self._pending.append(self.pace)
        if data == b"P\n" and self.answers:
            self._pending.append("READY")
        return len(data)

    def flush(self):
        pass

    def readline(self):
        if not self._pending:
            return b""
        return (self._pending.pop(0) + "\n").encode()

    def close(self):
        pass


class Clock:
    """A fake clock, so pacing is asserted without the tests waiting for it."""

    def __init__(self, now=1000.0):
        self.now = now
        self.slept = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += max(0.0, seconds)


class MeasuredGapTests(unittest.TestCase):
    """The gap comes from the link, because a fixed one is wrong half the time.

    The same laptop measured 9-10 ms between connection events one hour and
    28 ms the next.
    """

    def _gap_for(self, pace, timeout=None):
        kbd = blehid.BLEKeyboard()
        kbd._serial = FakeSerial()
        kbd._serial.pace = pace
        kbd.linked = True
        if timeout is None:
            return kbd._gap_from_the_link(), kbd
        with mock.patch.object(blehid, "PACE_TIMEOUT", timeout):
            return kbd._gap_from_the_link(), kbd

    def test_the_gap_is_a_multiple_of_the_measured_interval(self):
        gap, kbd = self._gap_for(
            "PACE med_us=335 max_us=29022 wait_us=27801 waits=5 of 60")
        self.assertAlmostEqual(gap, 0.027801 * blehid.GAP_SAFETY)
        self.assertAlmostEqual(kbd.measured_interval_ms, 27.801)

    def test_a_quick_link_still_gets_the_floor(self):
        gap, _ = self._gap_for(
            "PACE med_us=10 max_us=900 wait_us=900 waits=3 of 60")
        self.assertEqual(gap, blehid.MIN_REPORT_GAP)

    def test_an_inconclusive_burst_falls_back(self):
        gap, _ = self._gap_for(
            "PACE med_us=183 max_us=305 waits=0 of 180 inconclusive")
        self.assertEqual(gap, blehid.DEFAULT_REPORT_GAP)

    def test_no_link_falls_back_rather_than_failing(self):
        # Better a payload typed on a guessed gap than no payload at all.
        gap, _ = self._gap_for("PACE not connected")
        self.assertEqual(gap, blehid.DEFAULT_REPORT_GAP)

    def test_a_silent_bridge_falls_back(self):
        gap, _ = self._gap_for(None, timeout=0.05)
        self.assertEqual(gap, blehid.DEFAULT_REPORT_GAP)

    def test_other_lines_are_not_mistaken_for_the_answer(self):
        kbd = blehid.BLEKeyboard()
        kbd._serial = FakeSerial(["LED 02", "LINK up"])
        kbd._serial.pace = "PACE med_us=300 max_us=9000 wait_us=9000 waits=4 of 60"
        gap = kbd._gap_from_the_link()
        self.assertAlmostEqual(gap, 0.009 * blehid.GAP_SAFETY)
        self.assertEqual(kbd._leds, 0x02)      # the LED line was still acted on

    def test_measuring_is_the_default_and_an_explicit_gap_wins(self):
        self.assertIsNone(blehid.BLEKeyboard().report_gap)
        self.assertEqual(blehid.BLEKeyboard(report_gap=0).report_gap, 0)
        self.assertEqual(blehid.BLEKeyboard(report_gap=0.2).report_gap, 0.2)


class RemeasureTests(unittest.TestCase):
    """A long payload must not finish on a gap the link has outgrown."""

    FAST = "PACE med_us=300 max_us=9000 wait_us=9000 waits=12 of 180"
    SLOW = "PACE med_us=400 max_us=58000 wait_us=58000 waits=4 of 180"

    def _keyboard(self, gap=None):
        kbd = blehid.BLEKeyboard(report_gap=gap)
        kbd._serial = FakeSerial()
        kbd._serial.pace = self.FAST
        kbd.linked = True
        if gap is None:
            kbd.report_gap = kbd._gap_from_the_link()
            kbd._measured_the_gap = True
        return kbd

    def test_the_gap_is_taken_again_part_way_through(self):
        kbd = self._keyboard()
        self.assertAlmostEqual(kbd.report_gap, 0.009 * blehid.GAP_SAFETY)
        kbd._serial.pace = self.SLOW           # the link slows mid-payload
        with mock.patch.object(blehid, "REMEASURE_AFTER", 3):
            for _ in range(3):
                kbd._remeasure_if_due()
        self.assertAlmostEqual(kbd.report_gap, 0.058 * blehid.GAP_SAFETY)

    def test_it_waits_for_the_count_rather_than_measuring_every_report(self):
        kbd = self._keyboard()
        kbd._serial.pace = self.SLOW
        with mock.patch.object(blehid, "REMEASURE_AFTER", 400):
            for _ in range(50):
                kbd._remeasure_if_due()
        self.assertAlmostEqual(kbd.report_gap, 0.009 * blehid.GAP_SAFETY)

    def test_a_gap_the_caller_chose_is_never_overridden(self):
        kbd = self._keyboard(gap=0.2)
        kbd._serial.pace = self.SLOW
        with mock.patch.object(blehid, "REMEASURE_AFTER", 1):
            for _ in range(5):
                kbd._remeasure_if_due()
        self.assertEqual(kbd.report_gap, 0.2)

    def test_pacing_off_stays_off(self):
        kbd = self._keyboard(gap=0)
        with mock.patch.object(blehid, "REMEASURE_AFTER", 1):
            kbd._remeasure_if_due()
        self.assertEqual(kbd.report_gap, 0)


class PacingTests(unittest.TestCase):
    """Reports crowded into one connection event were dropped by the host.

    Five runs on a Windows laptop lost 15 of 450 characters, in bursts, with
    no error at either end. Spacing them is the whole defence, so it is worth
    pinning down.
    """

    def _type(self, gap, taps=3, jump=0.0):
        kbd = blehid.BLEKeyboard(report_gap=gap)
        kbd._serial = FakeSerial()
        kbd.linked = True
        clock = Clock()
        kbd._serial.clock = clock
        with mock.patch.object(blehid, "time", clock):
            for _ in range(taps):
                kbd.tap(0, [0x04])
                clock.now += jump          # as if the caller took its time
        sent = [t for data, t in zip(kbd._serial.written, kbd._serial.times)
                if data.startswith(b"R ")]
        return sent, clock

    # Accumulated floating-point error, not a real shortfall.
    SLACK = 1e-6

    def _assert_spaced(self, sent, gap):
        apart = [b - a for a, b in zip(sent, sent[1:])]
        self.assertTrue(all(d + self.SLACK >= gap for d in apart), apart)
        return apart

    def test_reports_get_a_connection_event_each(self):
        sent, _ = self._type(blehid.DEFAULT_REPORT_GAP)
        self.assertEqual(len(sent), 6)      # a press and a release per tap
        self._assert_spaced(sent, blehid.DEFAULT_REPORT_GAP)

    def test_the_gap_is_what_was_asked_for(self):
        sent, _ = self._type(0.1)
        self._assert_spaced(sent, 0.1)

    def test_zero_turns_pacing_off(self):
        # A cable needs no spacing, and neither does a host that tolerates it.
        # What is left is press_delay, which tap has always slept either side.
        sent, clock = self._type(0, taps=2)
        self.assertEqual([round(b - a, 6) for a, b in zip(sent, sent[1:])],
                         [0.005, 0.005, 0.005])
        self.assertNotIn(blehid.DEFAULT_REPORT_GAP, clock.slept)

    def test_a_slow_caller_is_not_held_up_twice(self):
        # Time already spent counts towards the gap; pacing must not add to it.
        sent, _ = self._type(blehid.DEFAULT_REPORT_GAP, taps=3, jump=1.0)
        apart = self._assert_spaced(sent, blehid.DEFAULT_REPORT_GAP)
        # The second report of a tap still waits; the first after a long pause
        # does not, so the whole tap costs the gap once, not twice.
        self.assertEqual(round(apart[1], 6), round(1.0 + 0.005, 6))


class ModifierTests(unittest.TestCase):
    """A modifier must settle in its own report before the key follows."""

    SHIFT = 0x02
    T = 0x17

    def _reports(self, modifier, keys):
        kbd = blehid.BLEKeyboard(report_gap=0)
        kbd._serial = FakeSerial()
        kbd.linked = True
        kbd.tap(modifier, keys)
        return [d.decode().strip() for d in kbd._serial.written
                if d.startswith(b"R ")]

    def test_a_shifted_key_presses_shift_first(self):
        self.assertEqual(self._reports(self.SHIFT, [self.T]), [
            "R 0200000000000000",       # shift alone
            "R 0200170000000000",       # shift and the key
            "R 0000000000000000",       # everything up
        ])

    def test_an_unshifted_key_is_left_alone(self):
        # No modifier, nothing to settle, so no extra report to pay for.
        self.assertEqual(self._reports(0, [self.T]), [
            "R 0000170000000000",
            "R 0000000000000000",
        ])

    def test_a_modifier_on_its_own_is_not_sent_twice(self):
        self.assertEqual(self._reports(self.SHIFT, []), [
            "R 0200000000000000",
            "R 0000000000000000",
        ])

    def test_the_extra_report_is_spaced_like_the_rest(self):
        # It is useless if it shares a connection event with the key.
        kbd = blehid.BLEKeyboard(report_gap=0.035)
        kbd._serial = FakeSerial()
        kbd.linked = True
        clock = Clock()
        kbd._serial.clock = clock
        with mock.patch.object(blehid, "time", clock):
            kbd.tap(self.SHIFT, [self.T])
        sent = [t for data, t in zip(kbd._serial.written, kbd._serial.times)
                if data.startswith(b"R ")]
        self.assertEqual(len(sent), 3)
        apart = [b - a for a, b in zip(sent, sent[1:])]
        self.assertTrue(all(d + 1e-6 >= 0.035 for d in apart), apart)


class CableIsUnchangedTests(unittest.TestCase):
    """The cable never had this problem, and must not pay for the fix."""

    def test_usb_still_sends_two_reports_a_key(self):
        # One for the press, one for the release, and no modifier report.
        source = inspect.getsource(hid.HIDKeyboard.tap)
        self.assertEqual(source.count("os.write"), 2, source)

    def test_usb_keyboard_takes_no_report_gap(self):
        self.assertNotIn("report_gap",
                         inspect.signature(hid.HIDKeyboard.__init__).parameters)


class SendTests(unittest.TestCase):
    """A rejected report must not pass for a keystroke."""

    def _keyboard(self, replies=()):
        kbd = blehid.BLEKeyboard(port="/dev/null", press_delay=0)
        kbd._serial = FakeSerial(replies)
        return kbd

    def test_a_clean_send_writes_the_report_and_raises_nothing(self):
        kbd = self._keyboard()
        kbd.tap(0, [0x04])
        self.assertEqual(kbd._serial.written[0], b"R 0000040000000000\n")

    def test_an_error_reply_raises_rather_than_being_discarded(self):
        # This is the regression that mattered: the bridge rejected every
        # report and the player still reported the payload as completed.
        kbd = self._keyboard(["ERR bad hex 'xx': invalid syntax"])
        with self.assertRaises(blehid.BLEError) as caught:
            kbd.tap(0, [0x04])
        self.assertIn("bad hex", str(caught.exception))

    def test_a_bridge_loop_error_also_raises(self):
        kbd = self._keyboard(["ERR loop: type object 'bytes' has no attribute 'fromhex'"])
        with self.assertRaises(blehid.BLEError):
            kbd.tap(0, [0x04])

    def test_an_error_is_not_re_raised_on_the_next_send(self):
        kbd = self._keyboard(["ERR transient"])
        with self.assertRaises(blehid.BLEError):
            kbd.tap(0, [0x04])
        kbd.tap(0, [0x05])          # must not raise again

    def test_each_key_press_is_confirmed(self):
        # Closing the port on an unfinished queue lost the end of a payload.
        kbd = self._keyboard()
        kbd.tap(0, [0x04])
        self.assertEqual(kbd._serial.written[-1], b"P\n")
        self.assertEqual(kbd._serial.in_waiting, 0)

    def test_a_silent_bridge_or_lost_target_raises(self):
        kbd = self._keyboard()
        kbd._serial.answers = False
        with mock.patch.object(blehid, "SYNC_TIMEOUT", 0.01):
            with self.assertRaisesRegex(blehid.BLEError, "stopped answering"):
                kbd.tap(0, [0x04])
        kbd = self._keyboard(["LINK down"])
        kbd._serial.answers = False
        with self.assertRaises(blehid.BLEError):
            kbd._sync()

    def test_led_and_link_lines_are_still_acted_on(self):
        kbd = self._keyboard(["LINK up", "LED 02"])
        kbd.tap(0, [0x04])
        self.assertTrue(kbd.linked)
        self.assertEqual(kbd.read_leds(), 0x02)


class WireFormatTests(unittest.TestCase):
    """What the host sends must be what the bridge can decode."""

    @staticmethod
    def _unhex(text):
        """The bridge's decoder, mirrored. CircuitPython has no bytes.fromhex."""
        text = text.strip()
        if len(text) % 2:
            raise ValueError("odd number of hex digits")
        out = bytearray(len(text) // 2)
        for i in range(0, len(text), 2):
            out[i // 2] = int(text[i:i + 2], 16)
        return bytes(out)

    def test_the_bridge_can_decode_everything_the_host_encodes(self):
        import itertools
        for mod in (0, 1, 0x0F, 0xFF):
            for keys in ([], [4], [4, 5, 6], [0x39], list(range(4, 10))):
                report = hid.build_report(mod, keys)
                body = blehid.encode_report(report).split()[1]
                self.assertEqual(self._unhex(body), report,
                                 "round trip failed for %r/%r" % (mod, keys))

    def test_the_encoding_is_upper_case_hex_of_the_right_length(self):
        body = blehid.encode_report(hid.build_report(0, [0x04])).split()[1]
        self.assertEqual(len(body), hid.REPORT_LEN * 2)
        self.assertEqual(body, body.upper())
