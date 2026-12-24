"""Tests for the guided payload builder."""
import io
import os
import sys
import unittest
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import keymaps.us as us  # noqa: E402
import targets.linux as t_linux  # noqa: E402
import targets.macos as t_macos  # noqa: E402
import targets.windows as t_windows  # noqa: E402
from builder import (  # noqa: E402
    build_payload, slugify, payload_dir, check, list_targets, PAYLOAD_ROOT,
    wizard,
)
from prompt import BACK, Cancelled, ask, ask_choice  # noqa: E402
from duckyscript import DuckyError  # noqa: E402
from meta import read_metadata  # noqa: E402

ALL_TARGETS = (t_linux, t_windows, t_macos)


class SlugTests(unittest.TestCase):
    def test_simple(self):
        self.assertEqual(slugify("Open Terminal"), "open_terminal")

    def test_strips_punctuation_and_case(self):
        self.assertEqual(slugify("Hello, World!"), "hello_world")

    def test_collapses_separators(self):
        self.assertEqual(slugify("  a --- b  "), "a_b")

    def test_falls_back_when_nothing_usable(self):
        self.assertEqual(slugify("!!!"), "payload")
        self.assertEqual(slugify(""), "payload")

    def test_keeps_digits(self):
        self.assertEqual(slugify("Test 42"), "test_42")


class BuildTests(unittest.TestCase):
    def test_header_is_readable_back(self):
        text = build_payload("My name", "My description", text="hi")
        meta = read_metadata(text)
        self.assertEqual(meta["name"], "My name")
        self.assertEqual(meta["description"], "My description")

    def test_types_text_and_presses_enter(self):
        text = build_payload("n", "d", text="hello", press_enter=True)
        self.assertIn("STRING hello", text)
        self.assertIn("ENTER", text)

    def test_enter_can_be_omitted(self):
        text = build_payload("n", "d", text="hello", press_enter=False)
        self.assertIn("STRING hello", text)
        self.assertNotIn("\nENTER", text)

    def test_terminal_is_portable_and_needs_no_open_delay(self):
        # TERMINAL already waits for its own prompt.
        text = build_payload("n", "d", text="x", use_terminal=True)
        self.assertIn("TERMINAL", text)
        self.assertNotIn("LAUNCHER", text)
        self.assertNotIn("DELAY 2500", text)

    def test_launcher_waits_for_the_app(self):
        text = build_payload("n", "d", text="x", app="notepad", open_delay=1234)
        self.assertIn("LAUNCHER notepad", text)
        self.assertIn("DELAY 1234", text)

    def test_no_app_means_no_launcher(self):
        text = build_payload("n", "d", text="x")
        self.assertNotIn("LAUNCHER", text)
        self.assertNotIn("TERMINAL", text)

    def test_key_delay_only_when_set(self):
        self.assertIn("STRING_DELAY 15", build_payload("n", "d", text="x",
                                                       key_delay=15))
        self.assertNotIn("STRING_DELAY", build_payload("n", "d", text="x",
                                                       key_delay=0))

    def test_multiline_text_becomes_several_strings(self):
        text = build_payload("n", "d", text="one\ntwo")
        self.assertIn("STRING one", text)
        self.assertIn("STRING two", text)

    def test_empty_text_still_compiles(self):
        text = build_payload("n", "d", text="", use_terminal=True)
        self.assertTrue(check(text, "macos"))

    def test_output_ends_with_a_newline(self):
        self.assertTrue(build_payload("n", "d", text="x").endswith("\n"))


class CompileTests(unittest.TestCase):
    def test_built_payloads_compile_for_every_target(self):
        for name in list_targets():
            text = build_payload("n", "d", text="hello", use_terminal=True)
            self.assertTrue(check(text, name), name)

    def test_unsupported_characters_are_rejected(self):
        # The wizard relies on this to refuse before writing a file.
        text = build_payload("n", "d", text="caf\u00e9")
        with self.assertRaises(DuckyError):
            check(text, "linux")


class PayloadDirTests(unittest.TestCase):
    def test_terminal_payloads_are_portable(self):
        self.assertEqual(payload_dir("macos", None, True),
                         os.path.join(PAYLOAD_ROOT, "any"))

    def test_plain_typing_is_portable(self):
        self.assertEqual(payload_dir("windows", None, False),
                         os.path.join(PAYLOAD_ROOT, "any"))

    def test_app_specific_payloads_go_under_their_target(self):
        self.assertEqual(payload_dir("windows", "notepad", False),
                         os.path.join(PAYLOAD_ROOT, "windows"))


class ProfileAppsTests(unittest.TestCase):
    def test_every_profile_offers_apps(self):
        for prof in ALL_TARGETS:
            self.assertTrue(getattr(prof, "APPS", None), prof.__name__)
            for entry in prof.APPS:
                self.assertEqual(len(entry), 2, prof.__name__)

    def test_terminal_app_names_a_real_entry(self):
        for prof in ALL_TARGETS:
            labels = [label for label, _ in prof.APPS]
            self.assertIn(prof.TERMINAL_APP, labels, prof.__name__)

    def test_launcher_text_types_on_the_us_keymap(self):
        # A launcher name has to be typeable, or the payload cannot run.
        for prof in ALL_TARGETS:
            for _label, launcher in prof.APPS:
                for ch in launcher:
                    self.assertIn(ch, us.CHARS,
                                  "%s: %r" % (prof.__name__, launcher))


class NavigationTests(unittest.TestCase):
    """You must always be able to get out of the wizard without saving."""

    OPTIONS = [("one", ""), ("two", "")]

    def _choice(self, answers):
        with mock.patch("builtins.input", side_effect=answers), \
                redirect_stdout(io.StringIO()):
            return ask_choice("Pick", self.OPTIONS, 0)

    def test_b_steps_back(self):
        self.assertIs(self._choice(["b"]), BACK)

    def test_back_word_also_steps_back(self):
        self.assertIs(self._choice(["back"]), BACK)

    def test_back_is_case_insensitive(self):
        self.assertIs(self._choice(["B"]), BACK)

    def test_a_number_still_picks(self):
        self.assertEqual(self._choice(["2"]), 1)

    def test_empty_takes_the_default(self):
        self.assertEqual(self._choice([""]), 0)

    def test_bad_input_reasks(self):
        self.assertEqual(self._choice(["nonsense", "1"]), 0)

    def test_ctrl_d_cancels(self):
        with mock.patch("builtins.input", side_effect=EOFError), \
                self.assertRaises(Cancelled):
            ask("Anything")

    def test_ctrl_c_cancels(self):
        with mock.patch("builtins.input", side_effect=KeyboardInterrupt), \
                self.assertRaises(Cancelled):
            ask("Anything")

    def test_back_at_the_first_question_leaves_the_wizard(self):
        with mock.patch("builtins.input", side_effect=["b"]), \
                redirect_stdout(io.StringIO()) as out:
            self.assertEqual(wizard("linux"), 0)
        self.assertNotIn("Saved", out.getvalue())

    def test_back_from_the_app_list_returns_to_the_target_list(self):
        # target -> b (back) -> target again -> b again -> out of the wizard.
        # Only the target list offers "back to the menu", so counting it counts
        # how many times we were asked for the target. (A mocked input() does
        # not emit its prompt, so the printed option list is what to assert on.)
        with mock.patch("builtins.input", side_effect=["1", "b", "b"]), \
                redirect_stdout(io.StringIO()) as out:
            self.assertEqual(wizard("linux"), 0)
        self.assertEqual(out.getvalue().count("back to the menu"), 2)

    def test_cancelling_midway_saves_nothing(self):
        with mock.patch("builtins.input",
                        side_effect=["1", "1", KeyboardInterrupt]), \
                redirect_stdout(io.StringIO()) as out:
            self.assertEqual(wizard("linux"), 0)
        self.assertIn("nothing was saved", out.getvalue().lower())
        self.assertNotIn("Saved /", out.getvalue())

    def test_wizard_collects_several_lines_of_text(self):
        # target, app, three lines, blank to finish, enter?, key delay,
        # name, description, then decline the save.
        answers = ["1", "1", "one", "two", "three", "", "y", "0",
                   "Multi test", "desc", "n"]
        with mock.patch("builtins.input", side_effect=answers), \
                redirect_stdout(io.StringIO()) as out:
            wizard("linux")
        shown = out.getvalue()
        for line in ("STRING one", "STRING two", "STRING three"):
            self.assertIn(line, shown)
        self.assertIn("3 lines.", shown)

    def test_wizard_accepts_no_text_at_all(self):
        # Finishing the text straight away is how you build an open-only payload.
        answers = ["1", "2", "", "0", "2500", "Opener", "desc", "n"]
        with mock.patch("builtins.input", side_effect=answers), \
                redirect_stdout(io.StringIO()) as out:
            wizard("linux")
        shown = out.getvalue()
        self.assertNotIn("STRING", shown)
        self.assertIn("TERMINAL", shown)

    def test_declining_the_save_writes_nothing(self):
        before = sorted(os.listdir(os.path.join(PAYLOAD_ROOT, "any")))
        # "hello" then a blank line to finish the text, then the rest.
        answers = ["1", "1", "hello", "", "y", "0", "Nav test", "desc", "n"]
        with mock.patch("builtins.input", side_effect=answers), \
                redirect_stdout(io.StringIO()) as out:
            wizard("linux")
        self.assertIn("Nothing was saved", out.getvalue())
        self.assertEqual(sorted(os.listdir(os.path.join(PAYLOAD_ROOT, "any"))),
                         before)


if __name__ == "__main__":
    unittest.main()
