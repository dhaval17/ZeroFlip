"""Tests for live typing's key translation.

Sending the wrong key into someone's shell is worse than sending none, so the
mapping is worth checking carefully - especially the control and escape
sequences, which are easy to get subtly wrong.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import keymaps.us as us  # noqa: E402
from livetype import QUIT, SEQUENCES, translate  # noqa: E402


def key(seq):
    return translate(seq, us)


class CharacterTests(unittest.TestCase):
    def test_plain_letter(self):
        self.assertEqual(key("a"), (0, [0x04]))

    def test_capital_carries_shift(self):
        self.assertEqual(key("A"), (us.LSHIFT, [0x04]))

    def test_digit(self):
        self.assertEqual(key("1"), (0, [0x1E]))

    def test_shifted_symbol(self):
        self.assertEqual(key("@"), (us.LSHIFT, [0x1F]))

    def test_space(self):
        self.assertEqual(key(" "), (0, [0x2C]))

    def test_character_outside_the_keymap_sends_nothing(self):
        self.assertIsNone(key("\u00e9"))


class ControlKeyTests(unittest.TestCase):
    def test_carriage_return_and_newline_are_both_enter(self):
        self.assertEqual(key("\r"), (0, [us.NAMED["ENTER"]]))
        self.assertEqual(key("\n"), (0, [us.NAMED["ENTER"]]))

    def test_tab(self):
        self.assertEqual(key("\t"), (0, [us.NAMED["TAB"]]))

    def test_both_backspace_codes(self):
        for seq in ("\x7f", "\x08"):
            self.assertEqual(key(seq), (0, [us.NAMED["BACKSPACE"]]), repr(seq))

    def test_escape_alone(self):
        self.assertEqual(key("\x1b"), (0, [us.NAMED["ESC"]]))


class ControlCombinationTests(unittest.TestCase):
    def test_ctrl_c_is_relayed_not_swallowed(self):
        # The point of raw mode: Ctrl-C goes to the target's shell.
        self.assertEqual(key("\x03"), (us.LCTRL, [0x06]))

    def test_ctrl_a_and_ctrl_z_bound_the_range(self):
        self.assertEqual(key("\x01"), (us.LCTRL, [0x04]))   # Ctrl-A
        self.assertEqual(key("\x1a"), (us.LCTRL, [0x1D]))   # Ctrl-Z

    def test_tab_enter_and_escape_win_over_the_ctrl_range(self):
        # 0x09, 0x0d and 0x1b are inside 1-26 but are their own keys.
        self.assertEqual(key("\t"), (0, [us.NAMED["TAB"]]))
        self.assertEqual(key("\r"), (0, [us.NAMED["ENTER"]]))
        self.assertEqual(key("\x1b"), (0, [us.NAMED["ESC"]]))


class EscapeSequenceTests(unittest.TestCase):
    def test_arrow_keys(self):
        self.assertEqual(key("\x1b[A"), (0, [us.NAMED["UP"]]))
        self.assertEqual(key("\x1b[B"), (0, [us.NAMED["DOWN"]]))
        self.assertEqual(key("\x1b[C"), (0, [us.NAMED["RIGHT"]]))
        self.assertEqual(key("\x1b[D"), (0, [us.NAMED["LEFT"]]))

    def test_navigation_keys(self):
        self.assertEqual(key("\x1b[3~"), (0, [us.NAMED["DELETE"]]))
        self.assertEqual(key("\x1b[5~"), (0, [us.NAMED["PAGEUP"]]))

    def test_function_keys(self):
        self.assertEqual(key("\x1bOP"), (0, [us.NAMED["F1"]]))

    def test_every_mapped_sequence_resolves(self):
        for seq, name in SEQUENCES.items():
            self.assertIn(name, us.NAMED, "%r -> %s" % (seq, name))
            self.assertIsNotNone(key(seq), repr(seq))

    def test_an_unknown_sequence_sends_nothing(self):
        self.assertIsNone(key("\x1b[99~"))


class QuitKeyTests(unittest.TestCase):
    def test_quit_is_ctrl_bracket(self):
        self.assertEqual(QUIT, "\x1d")

    def test_quit_is_not_in_the_relayed_ctrl_range(self):
        # 0x1d is above Ctrl-Z, so ending the session cannot be mistaken for a
        # key meant for the target.
        self.assertIsNone(key(QUIT))


class EmptyInputTests(unittest.TestCase):
    def test_empty_sequence(self):
        self.assertIsNone(key(""))


if __name__ == "__main__":
    unittest.main()
