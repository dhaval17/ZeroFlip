"""The RFID menu, run in a real bash against copies of the boot files.

Enabling the reader edits the two files a Pi starts from, so most of this is
about those edits: what they change, what they leave alone, and that doing it
twice is the same as doing it once. Nothing here goes near /boot.
"""
import os
import re
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import em4100                                   # noqa: E402
import rfidfile                                 # noqa: E402
from test_em4100 import NUMBER, OTHER, message  # noqa: E402

try:
    import pty
    import tty
    import serial
except ImportError:
    serial = None

MODULE_DIR = os.path.dirname(HERE)
ROOT = os.path.dirname(MODULE_DIR)
SENTINEL = "STILL-ALIVE"
MARKER = "# ZeroFlip RFID (RDM6300 on GPIO15)"

CONFIG = """# For more options and information see
dtparam=audio=on

[cm4]
otg_mode=1

[all]
# ZeroFlip infrared (gpio-ir)
dtoverlay=gpio-ir,gpio_pin=17
"""
CMDLINE = ("console=serial0,115200 console=tty1 root=PARTUUID=0000-02 "
           "rootfstype=ext4 fsck.repair=yes rootwait quiet "
           "plymouth.ignore-serial-consoles\n")
CMDLINE_AFTER = CMDLINE.replace("console=serial0,115200 ", "")

PRELUDE = r"""
set -euo pipefail
export ZF_ROOT=%s
. "$ZF_ROOT/lib/ui.sh"
zf_register() { :; }
zf_pause() { :; }
reboot() { echo REBOOTED; }
. "$ZF_ROOT/rfid/module.sh"
"""


class BootFiles(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = folder.name
        self.write("config.txt", CONFIG)
        self.write("cmdline.txt", CMDLINE)
        self.write("running", CMDLINE_AFTER)
        self.write("port", "")

    def path(self, name):
        return os.path.join(self.dir, name)

    def write(self, name, text):
        with open(self.path(name), "w") as f:
            f.write(text)

    def text(self, name):
        with open(self.path(name)) as f:
            return f.read()

    def backups(self):
        return sorted(n for n in os.listdir(self.dir) if ".zeroflip." in n)

    def run_sh(self, snippet, stdin="", root=ROOT, port=None):
        env = dict(os.environ, RFID_BOOT_DIR=self.dir,
                   RFID_PORT=port or self.path("port"),
                   RFID_RUNNING_CMDLINE=self.path("running"))
        result = subprocess.run(
            ["bash", "-c", PRELUDE % root + snippet + "\necho " + SENTINEL],
            input=stdin, env=env, capture_output=True, text=True, timeout=60)
        self.assertIn(SENTINEL, result.stdout,
                      "%s ended the shell.\nstdout:\n%s\nstderr:\n%s"
                      % (snippet, result.stdout, result.stderr))
        return result.stdout


class EnableTests(BootFiles):

    def test_a_fresh_pi(self):
        out = self.run_sh("rfid_enable", "y\nn\n")
        self.assertEqual(self.text("config.txt"),
                         CONFIG + "\n[all]\n" + MARKER + "\nenable_uart=1\n")
        self.assertEqual(self.text("cmdline.txt"), CMDLINE_AFTER)
        self.assertIn("serial cable", out)      # warned before, not after
        self.assertNotIn("REBOOTED", out)

    def test_the_originals_are_kept(self):
        self.run_sh("rfid_enable", "y\nn\n")
        names = self.backups()
        self.assertEqual(len(names), 2, names)
        self.assertEqual(self.text(names[0]), CMDLINE)
        self.assertEqual(self.text(names[1]), CONFIG)

    def test_saying_no_changes_nothing(self):
        for answer in ("n\n", "\n", ""):
            self.run_sh("rfid_enable", answer)
            self.assertEqual(self.text("config.txt"), CONFIG)
            self.assertEqual(self.text("cmdline.txt"), CMDLINE)
            self.assertEqual(self.backups(), [])

    def test_twice_is_the_same_as_once(self):
        self.run_sh("rfid_enable", "y\nn\n")
        config, before = self.text("config.txt"), self.backups()
        out = self.run_sh("rfid_enable", "y\ny\n")
        self.assertIn("already set up", out)
        self.assertEqual(self.text("config.txt"), config)
        self.assertEqual(self.backups(), before)

    def test_a_port_already_on_only_loses_the_console(self):
        done = CONFIG + "\n" + MARKER + "\nenable_uart=1\n"
        self.write("config.txt", done)
        self.run_sh("rfid_enable", "y\nn\n")
        self.assertEqual(self.text("config.txt"), done)
        self.assertEqual(self.text("cmdline.txt"), CMDLINE_AFTER)

    def test_no_console_leaves_the_command_line_alone(self):
        self.write("cmdline.txt", CMDLINE_AFTER)
        out = self.run_sh("rfid_enable", "y\nn\n")
        self.assertEqual(self.text("cmdline.txt"), CMDLINE_AFTER)
        self.assertIn("enable_uart=1", self.text("config.txt"))
        self.assertNotIn("serial cable", out)

    def test_every_serial_console_goes_and_nothing_else_does(self):
        self.write("cmdline.txt",
                   "console=ttyS0 console=ttyAMA0,115200n8 console=tty1 "
                   "root=/dev/x myconsole=serial0 console=ttyS01 "
                   "console=serial0\n")
        self.run_sh("rfid_enable", "y\nn\n")
        self.assertEqual(self.text("cmdline.txt"),
                         "console=tty1 root=/dev/x myconsole=serial0 "
                         "console=ttyS01\n")

    def test_a_marker_without_its_setting_does_not_count(self):
        self.write("config.txt", CONFIG + MARKER + "\n#enable_uart=1\n")
        self.run_sh("rfid_enable", "y\nn\n")
        self.assertRegex(self.text("config.txt"), r"(?m)^enable_uart=1$")

    def test_missing_boot_files(self):
        os.remove(self.path("cmdline.txt"))
        out = self.run_sh("rfid_enable", "y\ny\n")
        self.assertIn("not found", out)
        self.assertEqual(self.text("config.txt"), CONFIG)

    def test_no_backup_means_no_change(self):
        out = self.run_sh("cp() { return 1; }; rfid_enable", "y\ny\n")
        self.assertIn("nothing was changed", out)
        self.assertEqual(self.text("config.txt"), CONFIG)
        self.assertEqual(self.text("cmdline.txt"), CMDLINE)

    def test_a_failed_write_leaves_the_file_as_it_was(self):
        # A full boot partition, say: found out before the real file is touched.
        out = self.run_sh("sync() { return 1; }; rfid_enable", "y\ny\n")
        self.assertIn("Could not write", out)
        self.assertEqual(self.text("config.txt"), CONFIG)
        self.assertEqual(self.text("cmdline.txt"), CMDLINE)
        self.assertNotIn("REBOOTED", out)
        self.assertFalse([n for n in os.listdir(self.dir)
                          if n.endswith(".new")])

    def test_a_boot_file_is_never_replaced_with_nothing(self):
        out = self.run_sh("rfid_replace %s '' && echo WROTE || echo REFUSED"
                          % self.path("cmdline.txt"))
        self.assertIn("REFUSED", out)
        self.assertEqual(self.text("cmdline.txt"), CMDLINE)

    def test_reboot_only_when_asked_for(self):
        self.assertIn("REBOOTED", self.run_sh("rfid_enable", "y\ny\n"))

    def test_our_own_comment_holds_no_settings(self):
        # The Pi's firmware reads overlay syntax even behind a hash.
        self.assertNotIn("=", MARKER)
        self.assertNotIn(",", MARKER)


class StatusTests(BootFiles):

    def test_nothing_enabled(self):
        os.remove(self.path("port"))
        out = self.run_sh("rfid_status")
        self.assertIn("not switched on", out)
        self.assertIn("using the reader's port", out)
        self.assertIn("no " + self.path("port"), out)

    def test_everything_ready(self):
        self.run_sh("rfid_enable", "y\nn\n")
        out = self.run_sh("rfid_status")
        self.assertIn("serial port switched on", out)
        self.assertIn("not using the reader's port", out)
        self.assertNotIn("Reboot", out)

    def test_a_reboot_is_asked_for_until_it_has_happened(self):
        self.run_sh("rfid_enable", "y\nn\n")
        self.write("running", "console=ttyS0,115200 " + CMDLINE_AFTER)
        self.assertIn("Reboot      : needed", self.run_sh("rfid_status"))
        self.assertIn("REBOOTED", self.run_sh("rfid_enable", "y\n"))

    def test_no_boot_files_at_all(self):
        # Any computer that is not a Pi, which is where most tests are run.
        os.remove(self.path("config.txt"))
        os.remove(self.path("cmdline.txt"))
        self.assertIn("not switched on", self.run_sh("rfid_status"))


class MenuTests(BootFiles):

    def test_every_entry_opens_and_comes_back(self):
        # 6 is left out: it would run these tests inside themselves.
        out = self.run_sh("rfid_menu", "1\nn\n2\n4\nb\n5\nnonsense\nb\n",
                          port="/dev/no-such-port")
        self.assertIn("No changes made", out)
        self.assertIn("Saved cards", out)
        self.assertEqual(out.count("== RFID"), 6)

    def test_ctrl_d_leaves(self):
        self.assertEqual(self.run_sh("rfid_menu").count("== RFID"), 1)

    def test_the_menu_says_what_to_do_first(self):
        self.assertIn("start with option 1", self.run_sh("rfid_menu", "b\n"))
        self.run_sh("rfid_enable", "y\nn\n")
        out = self.run_sh("rfid_menu", "b\n")
        self.assertNotIn("start with option 1", out)
        self.assertNotIn("Reboot the Pi", out)
        os.remove(self.path("port"))
        self.assertIn("Reboot the Pi", self.run_sh("rfid_menu", "b\n"))

    def test_listed_and_handled_entries_are_the_same(self):
        with open(os.path.join(MODULE_DIR, "module.sh")) as f:
            source = f.read()
        listed = re.findall(r"^   (\d+)\)  ", source, re.M)
        handled = re.findall(r"^      (\d+)\) ", source, re.M)
        self.assertEqual(listed, handled)
        self.assertEqual(listed, [str(n + 1) for n in range(6)])

    def test_a_missing_reader_does_not_end_the_app(self):
        out = self.run_sh("rfid_read 2>&1", port="/dev/no-such-port")
        self.assertIn("Enable the reader first", out)

    def test_the_launcher_offers_it(self):
        result = subprocess.run(
            ["bash", os.path.join(ROOT, "zeroflip.sh")], input="q\n",
            env=dict(os.environ, ZF_SKIP_ELEVATE="1"), capture_output=True,
            text=True, timeout=60)
        self.assertRegex(result.stdout, r"\d\)  RFID +Read and save")


@unittest.skipIf(serial is None, "needs pyserial and a Unix terminal")
class ReadingTests(BootFiles):
    """Menu to file, with a pseudo-terminal as the reader."""

    def setUp(self):
        super().setUp()
        # A copy of the module, so that cards/ is not the real one.
        self.root = self.path("root")
        os.makedirs(os.path.join(self.root, "rfid"))
        os.symlink(os.path.join(ROOT, "lib"), os.path.join(self.root, "lib"))
        for name in os.listdir(MODULE_DIR):
            if name.endswith((".py", ".sh")):
                with open(os.path.join(MODULE_DIR, name)) as src, \
                        open(os.path.join(self.root, "rfid", name), "w") as to:
                    to.write(src.read())
        self.cards = os.path.join(self.root, "rfid", "cards")
        self.wire, self.end = pty.openpty()
        tty.setraw(self.end)
        self.addCleanup(os.close, self.wire)
        self.addCleanup(os.close, self.end)

    def present(self, snippet, stdin, card):
        """Run the snippet, and hold up a card once it asks for one."""
        env = dict(os.environ, RFID_BOOT_DIR=self.dir,
                   RFID_PORT=os.ttyname(self.end), PYTHONDONTWRITEBYTECODE="1",
                   RFID_RUNNING_CMDLINE=self.path("running"))
        with subprocess.Popen(
                ["bash", "-c", PRELUDE % self.root + snippet +
                 "\necho " + SENTINEL],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, env=env) as proc:
            proc.stdin.write(stdin)
            proc.stdin.close()
            out = ""
            for line in proc.stdout:
                out += line
                if "Hold a card" in line:
                    os.write(self.wire, message(card) * 7)
            proc.wait(30)
        self.assertIn(SENTINEL, out)
        return out

    def saved(self, name):
        return rfidfile.load(os.path.join(self.cards, name)).card.data

    def test_just_reading_saves_nothing(self):
        out = self.present("rfid_menu", "3\nb\n", NUMBER)
        self.assertIn(em4100.Card(NUMBER).hex, out)
        self.assertFalse(os.path.exists(self.cards))

    def test_reading_and_saving(self):
        self.present("rfid_menu", "4\nfront door\nb\n", NUMBER)
        self.assertEqual(self.saved("front door.rfid"), NUMBER)

    def test_a_name_that_looks_like_an_option(self):
        self.present("rfid_read_and_save", "--force\n", NUMBER)
        self.assertEqual(self.saved("--force.rfid"), NUMBER)
        self.present("rfid_read_and_save", "--force\ny\n", OTHER)
        self.assertEqual(self.saved("--force.rfid"), OTHER)

    def test_replacing_a_card_takes_a_yes(self):
        self.present("rfid_read_and_save", "office\n", NUMBER)
        out = self.present("rfid_read_and_save", "office.rfid\nn\n", OTHER)
        self.assertNotIn("Hold a card", out)
        self.assertEqual(self.saved("office.rfid"), NUMBER)
        self.present("rfid_read_and_save", "office\ny\n", OTHER)
        self.assertEqual(self.saved("office.rfid"), OTHER)

    def test_a_name_cannot_lead_out_of_the_folder(self):
        out = self.present("rfid_read_and_save", "../../oops\n", NUMBER)
        self.assertIn("slash", out)
        self.assertNotIn("Hold a card", out)


if __name__ == "__main__":
    unittest.main()
