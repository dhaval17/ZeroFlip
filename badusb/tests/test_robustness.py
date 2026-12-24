"""Tests for the typing-pace and LED-report handling added for reliability."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import keymaps.us as us  # noqa: E402
import targets.windows as t_windows  # noqa: E402
from duckyscript import compile_script  # noqa: E402
from hid import (  # noqa: E402
    build_report, decode_leds, LED_CAPS_LOCK, LED_NUM_LOCK, LED_SCROLL_LOCK,
)

A, B, C = 0x04, 0x05, 0x06
ENTER = us.NAMED["ENTER"]


class StringDelayTests(unittest.TestCase):
    def test_no_delay_by_default(self):
        self.assertEqual(compile_script("STRING ab", us),
                         [("tap", 0, [A]), ("tap", 0, [B])])

    def test_delay_goes_between_characters_only(self):
        # Not before the first character: DEFAULT_DELAY already covers that.
        self.assertEqual(
            compile_script("STRING_DELAY 7\nSTRING abc", us),
            [("tap", 0, [A]), ("delay", 7), ("tap", 0, [B]),
             ("delay", 7), ("tap", 0, [C])],
        )

    def test_argument_sets_the_starting_delay(self):
        self.assertEqual(
            compile_script("STRING ab", us, string_delay=5),
            [("tap", 0, [A]), ("delay", 5), ("tap", 0, [B])],
        )

    def test_payload_overrides_the_argument(self):
        self.assertEqual(
            compile_script("STRING_DELAY 9\nSTRING ab", us, string_delay=5),
            [("tap", 0, [A]), ("delay", 9), ("tap", 0, [B])],
        )

    def test_can_be_turned_off_mid_payload(self):
        self.assertEqual(
            compile_script("STRING_DELAY 0\nSTRING ab", us, string_delay=5),
            [("tap", 0, [A]), ("tap", 0, [B])],
        )

    def test_stringln_paces_the_trailing_enter(self):
        self.assertEqual(
            compile_script("STRING_DELAY 4\nSTRINGLN ab", us),
            [("tap", 0, [A]), ("delay", 4), ("tap", 0, [B]),
             ("delay", 4), ("tap", 0, [ENTER])],
        )

    def test_single_character_gets_no_delay(self):
        self.assertEqual(compile_script("STRING_DELAY 4\nSTRING a", us),
                         [("tap", 0, [A])])

    def test_applies_inside_portable_expansions(self):
        # A target that drops keystrokes drops them in the launcher box too.
        events = compile_script("STRING_DELAY 3\nLAUNCHER ab", us, t_windows)
        self.assertIn(("delay", 3), events)
        self.assertEqual(events[-1], ("tap", 0, [ENTER]))


class LedReportTests(unittest.TestCase):
    def test_all_clear(self):
        self.assertEqual(
            decode_leds(0x00),
            {"num_lock": False, "caps_lock": False, "scroll_lock": False,
             "compose": False, "kana": False},
        )

    def test_caps_lock_bit(self):
        self.assertTrue(decode_leds(LED_CAPS_LOCK)["caps_lock"])
        self.assertFalse(decode_leds(LED_NUM_LOCK)["caps_lock"])

    def test_several_bits_together(self):
        leds = decode_leds(LED_NUM_LOCK | LED_CAPS_LOCK | LED_SCROLL_LOCK)
        self.assertTrue(leds["num_lock"])
        self.assertTrue(leds["caps_lock"])
        self.assertTrue(leds["scroll_lock"])
        self.assertFalse(leds["kana"])

    def test_unknown_bits_are_ignored(self):
        self.assertFalse(decode_leds(0x80)["caps_lock"])


class ReportTests(unittest.TestCase):
    def test_report_is_eight_bytes(self):
        self.assertEqual(len(build_report(0, [A])), 8)

    def test_six_key_rollover_cap(self):
        report = build_report(0, [1, 2, 3, 4, 5, 6, 7, 8])
        self.assertEqual(report[2:], bytes([1, 2, 3, 4, 5, 6]))

    def test_empty_report(self):
        self.assertEqual(build_report(), bytes(8))


if __name__ == "__main__":
    unittest.main()
