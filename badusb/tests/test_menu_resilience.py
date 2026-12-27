"""The menus must survive things being unplugged, unpaired or broken.

zeroflip.sh runs under `set -euo pipefail`, and bridgectl exits non-zero to
report an ordinary state - nothing paired, no board - which a status screen
exists to display. An unguarded non-zero there does not print a warning: it
takes the whole app down to the shell prompt, mid-menu.

These run the real module.sh in a real bash, with no hardware, and check the
shell is still standing afterwards.
"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

BADUSB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(BADUSB)

# A port that cannot exist, so bridgectl reports "missing" and exits non-zero.
ABSENT_PORT = "/dev/zeroflip-no-such-port"

PRELUDE = r"""
set -euo pipefail
export ZF_ROOT=%(root)s
export BADBLE_PORT=%(port)s
cd "$ZF_ROOT"
. lib/ui.sh
zf_register() { :; }
zf_pause() { :; }
. badble/module.sh
. badusb/module.sh
""" % {"root": ROOT, "port": ABSENT_PORT}

SENTINEL = "STILL-ALIVE"


def run_menu_snippet(snippet):
    """Run a snippet against the real module, exactly as the app would."""
    script = PRELUDE + snippet + "\necho %s\n" % SENTINEL
    return subprocess.run(["bash", "-c", script], capture_output=True,
                          text=True, timeout=120)


class FirstRunScriptTests(unittest.TestCase):
    """badble/first_run.sh is what someone runs before anything works.

    It leans on the module's helpers rather than carrying its own copy of
    where things live, so a renamed helper would break it silently - it is
    the one script nobody has a working setup to notice that on.
    """

    SCRIPT = os.path.join(ROOT, "badble", "first_run.sh")

    def test_it_parses(self):
        result = subprocess.run(["bash", "-n", self.SCRIPT],
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_it_is_executable(self):
        self.assertTrue(os.access(self.SCRIPT, os.X_OK))

    def test_it_refuses_to_run_without_root(self):
        # It writes to the board and reads the boot config; half-doing that as
        # the wrong user is worse than not starting.
        result = subprocess.run(["bash", self.SCRIPT], capture_output=True,
                                text=True, timeout=60)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Run as root", result.stderr)

    def test_every_helper_it_calls_exists(self):
        with open(self.SCRIPT) as handle:
            script = handle.read()
        with open(os.path.join(ROOT, "badble", "module.sh")) as handle:
            module = handle.read()
        with open(os.path.join(ROOT, "lib", "ui.sh")) as handle:
            ui = handle.read()
        defined = set(re.findall(r"^([a-z_]+)\(\)", module, re.M))
        defined |= set(re.findall(r"^([a-z_]+)\(\)", ui, re.M))
        defined |= {"zf_register"}          # stubbed in the script itself
        defined |= set(re.findall(r"^([a-z_]+)\(\)", script, re.M))
        called = set(re.findall(r"^\s*((?:badble|zf)_[a-z_]+)\b", script, re.M))
        called |= set(re.findall(r"\$\((badble_[a-z_]+)", script))
        missing = sorted(called - defined)
        self.assertEqual(missing, [], "called but not defined: %s" % missing)


class LauncherTests(unittest.TestCase):
    """A failing module returns you to the menu; it does not end the app."""

    def _app_with_a_faulty_module(self, tmp):
        for name in ("zeroflip.sh", "lib"):
            src = os.path.join(ROOT, name)
            dst = os.path.join(tmp, name)
            if os.path.isdir(src):
                shutil.copytree(src, dst)
            else:
                shutil.copy2(src, dst)
        mod = os.path.join(tmp, "faulty")
        os.mkdir(mod)
        with open(os.path.join(mod, "module.sh"), "w") as handle:
            handle.write("faulty_menu() { echo IN-MODULE; false; }\n"
                         "zf_register 10 Faulty 'always fails' faulty_menu\n")
        return os.path.join(tmp, "zeroflip.sh")

    def test_a_module_that_fails_does_not_quit_the_app(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = self._app_with_a_faulty_module(tmp)
            result = subprocess.run(
                ["bash", app], input="1\nq\n", capture_output=True,
                text=True, timeout=120,
                env=dict(os.environ, ZF_SKIP_ELEVATE="1"))
            self.assertIn("IN-MODULE", result.stdout)
            # Back at the launcher, which only prints this when it redraws.
            self.assertIn("stopped with an error", result.stdout)
            # The banner is redrawn once per pass of the menu loop, so
            # twice means it came back rather than falling out of the app.
            # (The "zeroflip>" prompt itself goes to stderr, not stdout.)
            self.assertEqual(result.stdout.count("Flipper-style multi-tool"), 2,
                             "the menu was not redrawn:\n" + result.stdout)


class SurvivesMissingHardwareTests(unittest.TestCase):

    def assert_survived(self, result, what):
        self.assertIn(SENTINEL, result.stdout,
                      "%s took the app down.\nstdout:\n%s\nstderr:\n%s"
                      % (what, result.stdout, result.stderr))

    def test_status_with_no_board_does_not_exit_the_app(self):
        # The reported bug: run Bridge status before anything is paired and
        # the menu drops to the shell prompt instead of coming back.
        result = run_menu_snippet("badble_status")
        self.assert_survived(result, "Bridge status with no board")

    def test_status_still_prints_what_it_found(self):
        result = run_menu_snippet("badble_status")
        self.assertIn("Serial", result.stdout, result.stdout)

    def test_the_link_check_reports_rather_than_exiting(self):
        result = run_menu_snippet("badble_linked && echo linked || echo "
                                  "'no host'")
        self.assert_survived(result, "badble_linked with no board")
        self.assertIn("no host", result.stdout)

    def test_the_identity_list_survives_an_unmounted_board(self):
        result = run_menu_snippet("badble_identities")
        self.assert_survived(result, "listing identities")
        # It reads them out of the firmware, so it works with no board at all.
        self.assertIn("magic-keyboard", result.stdout)


if __name__ == "__main__":
    unittest.main()
