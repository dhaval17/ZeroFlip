"""Tests for the commands: bursts, saving, listing, and what silence means."""
import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import em4100                                   # noqa: E402
import rdm6300                                  # noqa: E402
import rfidfile                                 # noqa: E402
import zeroflip_rfid as rfid                    # noqa: E402
from test_em4100 import NUMBER, OTHER, message  # noqa: E402
from test_rdm6300 import FakeSerial             # noqa: E402

CARD, OTHER_CARD = em4100.Card(NUMBER), em4100.Card(OTHER)


class Clock:
    """A clock that only moves when a poll happens, a tenth of a second each."""

    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class ScriptedReader:
    """Hears these cards at these times, given in seconds from the start."""

    def __init__(self, clock, script):
        self.clock, self.start = clock, clock.now
        self.script = sorted(script, key=lambda item: item[0])

    def poll(self):
        self.clock.now += 0.1
        due = []
        while self.script and self.script[0][0] <= self.clock.now - self.start:
            due.append(self.script.pop(0)[1])
        return due


def held(card, start, seconds):
    """A card held on the coil, heard ten times a second."""
    return [(start + n / 10, card) for n in range(int(seconds * 10))]


class BurstTests(unittest.TestCase):

    def read(self, script, seconds=5):
        clock = Clock()
        heard = rfid.read_burst(ScriptedReader(clock, script), seconds,
                                settle=0.5, clock=clock)
        return heard, clock.now - 100.0

    def test_nothing_arrives(self):
        heard, took = self.read([])
        self.assertEqual(heard, [])
        self.assertAlmostEqual(took, 5, delta=0.2)

    def test_it_stops_soon_after_a_card_not_at_the_time_limit(self):
        heard, took = self.read([(1.0, CARD)])
        self.assertEqual(heard, [CARD])
        self.assertLess(took, 2)

    def test_a_card_left_on_the_coil_does_not_keep_it_waiting(self):
        heard, took = self.read(held(CARD, 1.0, 60))
        self.assertGreater(len(heard), 1)
        self.assertEqual(set(heard), {CARD})
        self.assertLess(took, 2)

    def test_a_card_at_the_last_moment_is_still_followed(self):
        heard, _ = self.read(held(CARD, 4.9, 1))
        self.assertGreater(len(heard), 2)


class WatchTests(unittest.TestCase):

    def presented(self, script, seconds=10):
        clock, shown = Clock(), []
        count = rfid.watch(ScriptedReader(clock, script), seconds,
                           shown.append, gap=1.0, clock=clock)
        self.assertEqual(count, len(shown))
        return shown

    def test_a_held_card_is_shown_once(self):
        self.assertEqual(self.presented(held(CARD, 1, 6)), [CARD])

    def test_three_taps_are_three_cards(self):
        taps = held(CARD, 0, 0.5) + held(CARD, 3, 0.5) + held(CARD, 6, 0.5)
        self.assertEqual(self.presented(taps), [CARD] * 3)

    def test_swapping_cards_shows_both(self):
        swap = held(CARD, 0, 1) + held(OTHER_CARD, 1.1, 1)
        self.assertEqual(self.presented(swap), [CARD, OTHER_CARD])


class NameTests(unittest.TestCase):

    def test_a_bare_name_goes_in_cards(self):
        self.assertEqual(rfid.resolve_card("office", "/x/cards"),
                         "/x/cards/office.rfid")
        self.assertEqual(rfid.resolve_card(" office.rfid ", "/x/cards"),
                         "/x/cards/office.rfid")

    def test_it_always_ends_in_rfid_because_git_ignores_that(self):
        for name in ("badge v1.2", "office.txt", "/tmp/office", ".."):
            self.assertTrue(rfid.resolve_card(name).endswith(".rfid"), name)

    def test_a_directory_is_respected(self):
        self.assertEqual(rfid.resolve_card("/tmp/a.rfid"), "/tmp/a.rfid")

    def test_no_name_is_refused(self):
        for name in ("", "  ", None, "folder/"):
            with self.assertRaises(ValueError):
                rfid.resolve_card(name)


class CommandTests(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = folder.name
        self.path = os.path.join(self.dir, "office.rfid")

    def run_main(self, *argv, chunks=()):
        """Run a command with a pretend reader. Returns (code, out, err)."""
        self.port = FakeSerial(*chunks)
        out, err = io.StringIO(), io.StringIO()
        real = rdm6300.Reader
        with mock.patch.object(
                rdm6300, "Reader",
                lambda port: real(port, lambda name: self.port)), \
                mock.patch.object(rfid, "SETTLE_SECONDS", 0.05), \
                contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            code = rfid.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_reading_a_burst_shows_one_card(self):
        code, out, _ = self.run_main("read", chunks=[message() * 7])
        self.assertEqual(code, 0)
        self.assertEqual(out.count("3500A1B2C3"), 1)
        self.assertIn("0010597059", out)
        self.assertIn("161,45763", out)
        self.assertIn("7 good messages", out)

    def test_saving(self):
        code, out, _ = self.run_main("read", "--save", self.path,
                                     chunks=[message()])
        self.assertEqual(code, 0)
        self.assertIn(self.path, out)
        self.assertEqual(rfidfile.load(self.path).card, CARD)

    def test_a_folder_that_does_not_exist_yet_is_made(self):
        path = os.path.join(self.dir, "new", "office.rfid")
        code, _, _ = self.run_main("read", "--save", path, chunks=[message()])
        self.assertEqual(code, 0)
        self.assertEqual(rfidfile.load(path).card, CARD)

    def test_a_taken_name_is_refused_before_asking_for_a_card(self):
        rfidfile.save(OTHER_CARD, self.path)
        code, out, err = self.run_main("read", "--save", self.path,
                                       chunks=[message()])
        self.assertEqual(code, 1)
        self.assertIn("already exists", err)
        self.assertNotIn("Hold a card", out)
        self.assertEqual(rfidfile.load(self.path).card, OTHER_CARD)

        code, _, _ = self.run_main("read", "--force", "--save", self.path,
                                   chunks=[message()])
        self.assertEqual(code, 0)
        self.assertEqual(rfidfile.load(self.path).card, CARD)

    def test_two_cards_at_once_saves_neither(self):
        code, out, err = self.run_main("read", "--save", self.path,
                                       chunks=[message() + message(OTHER)])
        self.assertEqual(code, 1)
        self.assertIn("More than one card", err)
        self.assertIn(CARD.hex, out)
        self.assertIn(OTHER_CARD.hex, out)
        self.assertFalse(os.path.exists(self.path))

    def test_silence_and_rubbish_are_told_apart(self):
        code, _, err = self.run_main("read", "-s", "0.05")
        self.assertEqual(code, 1)
        self.assertIn("Nothing arrived", err)
        code, _, err = self.run_main("read", "-s", "0.05",
                                     chunks=[message()[2:]])
        self.assertEqual(code, 1)
        self.assertIn("12 bytes arrived", err)

    def test_watch_counts_a_burst_as_one(self):
        code, out, _ = self.run_main("watch", "-s", "0.05",
                                     chunks=[message() * 7])
        self.assertEqual(code, 0)
        self.assertEqual(out.count("3500A1B2C3"), 1)
        self.assertIn("1 card presented", out)

    def test_stopping_watch_with_ctrl_c_is_not_a_failure(self):
        code, out, _ = self.run_main(
            "watch", chunks=[message(), KeyboardInterrupt()])
        self.assertEqual(code, 0)
        self.assertIn("1 card presented", out)
        self.assertTrue(self.port.closed)

    def test_a_lost_port_is_a_message_not_a_traceback(self):
        code, _, err = self.run_main("read", chunks=[OSError(5, "gone")])
        self.assertEqual(code, 1)
        self.assertIn("error: lost the serial port", err)

    def test_listing_carries_on_past_a_broken_file(self):
        rfidfile.save(CARD, self.path)
        with open(os.path.join(self.dir, "broken.rfid"), "w") as f:
            f.write("nonsense")
        with open(os.path.join(self.dir, "work.rfid"), "w") as f:
            f.write("Filetype: Flipper RFID key\nVersion: 1\n"
                    "Key type: H10301\nData: 12 34 56\n")
        with open(os.path.join(self.dir, "notes.txt"), "w") as f:
            f.write("not a card")
        code, out, _ = self.run_main("list", "--dir", self.dir)
        self.assertEqual(code, 0)
        self.assertRegex(out, r"office +EM4100  3500A1B2C3")
        self.assertRegex(out, r"broken +unreadable")
        self.assertRegex(out, r"work +H10301  12 34 56")
        self.assertNotIn("notes", out)

    def test_listing_nothing(self):
        for folder in (self.dir, os.path.join(self.dir, "missing")):
            code, out, _ = self.run_main("list", "--dir", folder)
            self.assertEqual(code, 0)
            self.assertIn("no saved cards", out)

    def test_show(self):
        rfidfile.save(CARD, self.path)
        code, out, _ = self.run_main("show", self.path)
        self.assertEqual(code, 0)
        self.assertIn("0010597059", out)
        code, _, err = self.run_main("show", os.path.join(self.dir, "none"))
        self.assertEqual(code, 1)
        self.assertIn("no saved card", err)

    def test_nonsense_times_are_refused(self):
        for value in ("0", "-1", "nan", "inf", "soon"):
            with self.assertRaises(SystemExit), \
                    contextlib.redirect_stderr(io.StringIO()):
                rfid.main(["read", "-s", value])


class PrivacyTests(unittest.TestCase):

    def test_git_ignores_anything_saved_in_cards(self):
        root = os.path.dirname(os.path.dirname(HERE))
        if not os.path.exists(os.path.join(root, ".git")):
            self.skipTest("not a git checkout")
        for name in ("office.rfid", "office.txt"):
            done = subprocess.run(
                ["git", "-C", root, "check-ignore", "-q",
                 os.path.join(rfid.CARDS_DIR, name)])
            self.assertEqual(done.returncode, 0, name)


if __name__ == "__main__":
    unittest.main()
