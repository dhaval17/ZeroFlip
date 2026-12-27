"""Checks on the shipped payloads, chiefly the character-set test payload.

That payload exists to exercise a transport, so its coverage is the point: if
an edit quietly drops a key, every run after it tests less than it claims to.
"""
import importlib
import os
import sys
import unittest

BADUSB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BADUSB)

from duckyscript import compile_script  # noqa: E402

PAYLOADS = os.path.join(BADUSB, "payloads")
CHARSET = os.path.join(PAYLOADS, "any", "test_charset.txt")


def typed_by(path, target="windows", layout="us"):
    """The text a host would receive, rebuilt from the compiled events."""
    keymap = importlib.import_module("keymaps.%s" % layout)
    with open(path) as handle:
        text = handle.read()
    back = {(mod, usage): ch for ch, (mod, usage) in keymap.CHARS.items()}
    out = ""
    for event in compile_script(text, keymap, target):
        if event[0] != "tap":
            continue
        _, modifier, keys = event
        for key in keys:
            out += back.get((modifier, key), "\ufffd")
    return out, text, keymap


class CharsetPayloadTests(unittest.TestCase):

    def test_it_types_exactly_what_its_STRING_lines_say(self):
        # Backslash and double quote are the ones to watch: a compiler that
        # treated either as an escape would type something else entirely.
        typed, text, _ = typed_by(CHARSET)
        expected = "".join(line[len("STRING "):] + "\n"
                           for line in text.splitlines()
                           if line.startswith("STRING "))
        self.assertEqual(typed, expected)
        self.assertIn("\\", typed)
        self.assertIn('"', typed)

    def test_it_covers_every_printable_key_the_layout_has(self):
        typed, _, keymap = typed_by(CHARSET)
        printable = {c for c in keymap.CHARS if c.isprintable() and c != " "}
        self.assertTrue(printable - set(typed) == set(),
                        "not covered: %s" % "".join(sorted(printable - set(typed))))

    def test_it_covers_both_states_of_every_two_state_key(self):
        # The fault this payload was written for lost a modifier and kept the
        # key, so a shifted character is the interesting case, not a spare one.
        typed, _, keymap = typed_by(CHARSET)
        shifted = {c for c in keymap.CHARS
                   if c.isprintable() and c != " " and keymap.CHARS[c][0]}
        self.assertTrue(shifted)
        self.assertEqual(shifted - set(typed), set())

    def test_it_is_denser_than_the_prose_demo(self):
        # The whole point: one run should say as much as many runs of prose.
        charset, _, keymap = typed_by(CHARSET)
        prose, _, _ = typed_by(os.path.join(PAYLOADS, "any", "demo_hello.txt"))
        shifted_in = lambda s: sum(bool(keymap.CHARS[c][0])
                                   for c in s if c in keymap.CHARS)
        self.assertGreater(shifted_in(charset), 3 * shifted_in(prose))

    def test_it_compiles_for_every_target(self):
        for target in ("windows", "linux", "macos"):
            typed, _, _ = typed_by(CHARSET, target=target)
            self.assertIn("abcdefghijklmnopqrstuvwxyz", typed, target)

    def test_it_types_nowhere_but_where_the_cursor_is(self):
        # It is offered under payloads/any, so it must not assume a target's
        # launcher or desktop; it has to be safe to play into a text editor.
        with open(CHARSET) as handle:
            body = [l for l in handle.read().splitlines()
                    if l and not l.startswith("REM")]
        allowed = ("STRING ", "ENTER", "DEFAULT_DELAY ", "DELAY ")
        for line in body:
            self.assertTrue(line.startswith(allowed), line)


if __name__ == "__main__":
    unittest.main()
