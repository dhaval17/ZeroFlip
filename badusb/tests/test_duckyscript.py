"""Unit tests for the DuckyScript compiler. No hardware required."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import keymaps.us as us  # noqa: E402
from duckyscript import compile_script, DuckyError  # noqa: E402


def c(text):
    return compile_script(text, us)


class StringTests(unittest.TestCase):
    def test_string_types_each_char(self):
        # a=0x04, b=0x05
        self.assertEqual(c("STRING ab"), [("tap", 0, [0x04]), ("tap", 0, [0x05])])

    def test_uppercase_adds_shift(self):
        self.assertEqual(c("STRING A"), [("tap", us.LSHIFT, [0x04])])

    def test_shifted_symbol(self):
        # '@' is Shift+2 (usage 0x1f)
        self.assertEqual(c("STRING @"), [("tap", us.LSHIFT, [0x1f])])

    def test_space_preserved_in_string(self):
        self.assertEqual(
            c("STRING a b"),
            [("tap", 0, [0x04]), ("tap", 0, [0x2c]), ("tap", 0, [0x05])],
        )

    def test_stringln_appends_enter(self):
        self.assertEqual(c("STRINGLN a"), [("tap", 0, [0x04]), ("tap", 0, [0x28])])

    def test_unknown_char_raises(self):
        with self.assertRaises(DuckyError):
            c("STRING \u00e9")  # 'é' is not in the US keymap


class CommandTests(unittest.TestCase):
    def test_delay(self):
        self.assertEqual(c("DELAY 500"), [("delay", 500)])

    def test_rem_ignored(self):
        self.assertEqual(c("REM just a comment"), [])

    def test_blank_lines_ignored(self):
        self.assertEqual(c("\n\n   \nENTER\n"), [("tap", 0, [0x28])])

    def test_bad_number_raises(self):
        with self.assertRaises(DuckyError):
            c("DELAY soon")


class ComboTests(unittest.TestCase):
    def test_named_key(self):
        self.assertEqual(c("ENTER"), [("tap", 0, [0x28])])

    def test_gui_letter(self):
        # GUI + r ; r usage = 0x04 + 17 = 0x15
        self.assertEqual(c("GUI r"), [("tap", us.LGUI, [0x15])])

    def test_ctrl_alt_delete(self):
        self.assertEqual(
            c("CTRL ALT DELETE"),
            [("tap", us.LCTRL | us.LALT, [0x4C])],
        )

    def test_ctrl_letter_case_insensitive(self):
        self.assertEqual(c("CTRL C"), c("CTRL c"))

    def test_lone_gui(self):
        self.assertEqual(c("GUI"), [("tap", us.LGUI, [])])

    def test_unknown_key_raises(self):
        with self.assertRaises(DuckyError):
            c("FLOOP")


class DefaultDelayAndRepeatTests(unittest.TestCase):
    def test_default_delay_prefixes_each_command(self):
        self.assertEqual(
            c("DEFAULT_DELAY 10\nSTRING a\nENTER"),
            [("delay", 10), ("tap", 0, [0x04]),
             ("delay", 10), ("tap", 0, [0x28])],
        )

    def test_repeat_repeats_previous_command(self):
        # one 'a' plus two repeats = three taps
        self.assertEqual(
            c("STRING a\nREPEAT 2"),
            [("tap", 0, [0x04]), ("tap", 0, [0x04]), ("tap", 0, [0x04])],
        )

    def test_repeat_includes_default_delay(self):
        self.assertEqual(
            c("DEFAULT_DELAY 5\nENTER\nREPEAT 1"),
            [("delay", 5), ("tap", 0, [0x28]),
             ("delay", 5), ("tap", 0, [0x28])],
        )


if __name__ == "__main__":
    unittest.main()
