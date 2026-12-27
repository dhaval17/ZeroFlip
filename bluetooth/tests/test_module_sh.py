"""The Bluetooth menu must survive a radio that is missing or down.

zeroflip.sh runs under `set -euo pipefail`, where an unguarded non-zero does
not print a warning - it ends the app. A status screen that reports "no
adapter" by failing would take the whole program with it, which is a bug this
project has already had once.
"""
import os
import re
import subprocess
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
MODULE_DIR = os.path.dirname(HERE)
ROOT = os.path.dirname(MODULE_DIR)

SENTINEL = "STILL-ALIVE"

PRELUDE = r"""
set -euo pipefail
export ZF_ROOT=%s
cd "$ZF_ROOT"
. lib/ui.sh
zf_register() { :; }
zf_pause() { :; }
. bluetooth/module.sh
""" % ROOT


def run(snippet, stdin=""):
    script = PRELUDE + snippet + "\necho %s\n" % SENTINEL
    return subprocess.run(["bash", "-c", script], input=stdin,
                          capture_output=True, text=True, timeout=120)


class SurvivesTests(unittest.TestCase):

    def assert_survived(self, result, what):
        self.assertIn(SENTINEL, result.stdout,
                      "%s ended the shell.\nstdout:\n%s\nstderr:\n%s"
                      % (what, result.stdout, result.stderr))

    def test_status_survives_whatever_the_radio_is_doing(self):
        # Runs against whatever this machine has, which for a build host is
        # usually no adapter at all - the case most likely to be untested.
        self.assert_survived(run("bluetooth_status"), "the status screen")

    def test_status_says_something_either_way(self):
        result = run("bluetooth_status")
        self.assertTrue("Adapter" in result.stdout,
                        "said nothing at all:\n" + result.stdout)

    def test_the_adapter_checks_do_not_fail_the_shell(self):
        # They are plain true/false tests, so they must be usable in an if
        # without errexit treating a "no" as a fault.
        result = run("if bluetooth_adapter_present; then echo yes; "
                     "else echo no; fi")
        self.assert_survived(result, "the adapter check")
        self.assertRegex(result.stdout, r"\b(yes|no)\b")

    def test_a_bad_address_is_refused_rather_than_scanned_for(self):
        result = run("bluetooth_watch", stdin="not-an-address\n")
        self.assert_survived(result, "watching a bad address")
        self.assertIn("not a Bluetooth address", result.stdout)

    def test_going_back_from_the_address_prompt(self):
        result = run("bluetooth_watch", stdin="b\n")
        self.assert_survived(result, "backing out of watch")


class RegistrationTests(unittest.TestCase):

    def test_it_registers_itself_with_the_launcher(self):
        with open(os.path.join(MODULE_DIR, "module.sh")) as handle:
            source = handle.read()
        self.assertIn("zf_register 25", source)
        self.assertIn("bluetooth_menu", source)

    def test_every_menu_entry_has_a_handler(self):
        with open(os.path.join(MODULE_DIR, "module.sh")) as handle:
            source = handle.read()
        listed = set(re.findall(r"^\s+(\d+)\)\s", source, re.M))
        handled = set(re.findall(r"^\s+(\d+)\)\s+bluetooth_|^\s+(\d+)\) echo",
                                 source, re.M))
        handled = {a or b for a, b in handled}
        self.assertEqual(listed - handled, set(),
                         "listed in the menu but not dispatched: %s"
                         % sorted(listed - handled))


if __name__ == "__main__":
    unittest.main()
