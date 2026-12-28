"""The Bluetooth menu must survive a radio that is missing or down.

zeroflip.sh runs under `set -euo pipefail`, where an unguarded non-zero does
not print a warning - it ends the app. A status screen that reports "no
adapter" by failing would take the whole program with it, which is a bug this
project has already had once.
"""
import os
import re
import subprocess
import tempfile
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


class RadioChoiceTests(unittest.TestCase):
    """Which radio listens is remembered between runs, like the target OS."""

    def _with_stored(self, value):
        """Run bluetooth_get_radio against a stored choice, as root would."""
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "radio")
            if value is not None:
                with open(path, "w") as handle:
                    handle.write(value)
            return run('BLUETOOTH_RADIO_FILE=%s; bluetooth_get_radio' % path)

    def test_the_pi_is_the_default(self):
        self.assertIn("pi", self._with_stored(None).stdout.split())

    def test_the_board_is_remembered(self):
        self.assertIn("nano", self._with_stored("nano\n").stdout.split())

    def test_the_sniffer_is_remembered(self):
        self.assertIn("sniffer", self._with_stored("sniffer\n").stdout.split())

    def test_rubbish_falls_back_rather_than_being_passed_on(self):
        # It is handed to --radio, which only accepts the three.
        for stored in ("", "   ", "wifi", "NANO!", "sniffer!"):
            words = self._with_stored(stored).stdout.split()
            self.assertIn("pi", words, repr(stored))

    def test_the_sniffer_port_has_a_fallback(self):
        result = run("bluetooth_sniffer_port")
        self.assert_survived(result, "asking for the sniffer port")
        self.assertIn("/dev/ttyACM", result.stdout)

    def test_the_sniffer_port_can_be_pointed_elsewhere(self):
        result = run("BLUETOOTH_SNIFFER_PORT=/dev/ttyACM5 "
                     "bluetooth_sniffer_port")
        self.assertIn("/dev/ttyACM5", result.stdout)

    def test_the_port_passed_to_a_scan_follows_the_chosen_radio(self):
        # One board flashed two ways sits at two different ports, so handing
        # a scan the wrong one would open a port that is not there.
        for radio, expected in (("sniffer", "/dev/ttyACM0"),
                                ("nano", "/dev/ttyACM1")):
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "radio")
                with open(path, "w") as handle:
                    handle.write(radio + "\n")
                result = run('BLUETOOTH_RADIO_FILE=%s; bluetooth_radio_port'
                             % path)
                self.assert_survived(result, "asking for the %s port" % radio)
                self.assertIn(expected, result.stdout, radio)

    def test_the_board_port_comes_from_badble_when_it_is_loaded(self):
        # BadBLE is the one place that knows how to find the data serial.
        result = run('. badusb/module.sh; . badble/module.sh; '
                     'BADBLE_PORT=/dev/ttyACM7 bluetooth_nano_port')
        self.assertIn("/dev/ttyACM7", result.stdout)

    def test_the_board_port_has_a_fallback_without_badble(self):
        result = run("bluetooth_nano_port")
        self.assert_survived(result, "asking for the board port")
        self.assertIn("/dev/ttyACM", result.stdout)

    assert_survived = SurvivesTests.assert_survived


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
