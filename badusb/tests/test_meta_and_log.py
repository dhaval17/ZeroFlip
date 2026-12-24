"""Tests for payload metadata headers and the send log."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sendlog  # noqa: E402
from meta import read_metadata, display_name  # noqa: E402

PAYLOAD_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "payloads"
)


class MetadataTests(unittest.TestCase):
    def test_reads_name_and_description(self):
        self.assertEqual(
            read_metadata("REM NAME: Hello\nREM DESCRIPTION: Says hi\nSTRING a"),
            {"name": "Hello", "description": "Says hi"},
        )

    def test_desc_is_accepted_as_a_short_form(self):
        self.assertEqual(read_metadata("REM DESC: Short")["description"], "Short")

    def test_author_field(self):
        self.assertEqual(read_metadata("REM AUTHOR: someone")["author"], "someone")

    def test_missing_header_is_empty(self):
        self.assertEqual(read_metadata("STRING a"), {})

    def test_plain_comments_are_not_fields(self):
        self.assertEqual(read_metadata("REM just a note\nSTRING a"), {})

    def test_case_insensitive_keys(self):
        self.assertEqual(read_metadata("rem name: Hi")["name"], "Hi")

    def test_first_occurrence_wins(self):
        self.assertEqual(read_metadata("REM NAME: One\nREM NAME: Two")["name"], "One")

    def test_header_ends_at_the_first_command(self):
        # A REM after a command is a comment and cannot rename the payload.
        text = "REM NAME: Real\nSTRING a\nREM NAME: Sneaky"
        self.assertEqual(read_metadata(text)["name"], "Real")

    def test_leading_blank_lines_are_skipped(self):
        self.assertEqual(read_metadata("\n\nREM NAME: Hi")["name"], "Hi")

    def test_rem_prefixed_words_are_not_rem(self):
        # "REMOVE" must not be mistaken for a REM comment.
        self.assertEqual(read_metadata("REMOVE: x\nREM NAME: Hi"), {})

    def test_colon_in_the_value_is_kept(self):
        self.assertEqual(read_metadata("REM DESC: a: b")["description"], "a: b")

    def test_display_name_falls_back_to_filename(self):
        self.assertEqual(display_name("STRING a", "demo.txt"), "demo.txt")
        self.assertEqual(display_name("REM NAME: Hi", "demo.txt"), "Hi")

    def test_shipped_demos_have_a_name_and_description(self):
        """Only the demos that ship with ZeroFlip are held to this.

        Payloads you create with the builder live alongside them and are your
        own: a description is optional there, so this must not fail the self
        tests just because one of yours leaves it blank.
        """
        checked = 0
        for root, _dirs, files in os.walk(PAYLOAD_DIR):
            for fn in sorted(files):
                if not (fn.startswith("demo_") and fn.endswith(".txt")):
                    continue
                with open(os.path.join(root, fn), encoding="utf-8") as f:
                    info = read_metadata(f.read())
                rel = os.path.relpath(os.path.join(root, fn), PAYLOAD_DIR)
                self.assertTrue(info.get("name"), "%s has no NAME" % rel)
                self.assertTrue(info.get("description"), "%s has no DESCRIPTION" % rel)
                checked += 1
        self.assertGreater(checked, 0, "no demo payloads were checked")

    def test_a_payload_without_a_description_is_still_valid(self):
        # What the builder writes when the description is left blank.
        info = read_metadata("REM NAME: Mine\nSTRING hi")
        self.assertEqual(info["name"], "Mine")
        self.assertNotIn("description", info)


class SendLogTests(unittest.TestCase):
    def test_entry_records_the_essentials(self):
        entry = sendlog.make_entry(
            payload="p.txt", text="STRING a", status="completed",
            target="macos", layout="us", events=3, when="2026-01-01T00:00:00+0000",
        )
        self.assertEqual(entry["payload"], "p.txt")
        self.assertEqual(entry["status"], "completed")
        self.assertEqual(entry["target"], "macos")
        self.assertEqual(entry["events"], 3)
        self.assertEqual(entry["time"], "2026-01-01T00:00:00+0000")

    def test_entry_never_contains_the_keystrokes(self):
        secret = "STRING hunter2"
        entry = sendlog.make_entry(payload="p.txt", text=secret, status="completed")
        self.assertNotIn(secret, sendlog.format_entry(entry))
        self.assertNotIn("hunter2", sendlog.format_entry(entry))

    def test_digest_identifies_the_version(self):
        a = sendlog.payload_digest("STRING a")
        self.assertEqual(a, sendlog.payload_digest("STRING a"))
        self.assertNotEqual(a, sendlog.payload_digest("STRING b"))
        self.assertEqual(len(a), 12)

    def test_format_is_one_stable_json_line(self):
        entry = sendlog.make_entry(payload="p", text="x", status="completed")
        line = sendlog.format_entry(entry)
        self.assertNotIn("\n", line)
        self.assertEqual(json.loads(line)["payload"], "p")

    def test_append_then_read_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "sub", "badusb.log")  # dir is created for us
            for i in range(3):
                entry = sendlog.make_entry(payload="p%d" % i, text="x",
                                           status="completed")
                self.assertTrue(sendlog.append(entry, path))
            entries = sendlog.read_entries(path, limit=2)
            self.assertEqual([e["payload"] for e in entries], ["p1", "p2"])

    def test_append_reports_failure_instead_of_raising(self):
        # A log we cannot write must never stop a payload.
        self.assertFalse(sendlog.append({"a": 1}, "/proc/cannot/write/here.log"))

    def test_read_skips_corrupt_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "badusb.log")
            with open(path, "w", encoding="utf-8") as f:
                f.write('{"payload": "good"}\n')
                f.write("not json\n")
                f.write("\n")
            self.assertEqual([e["payload"] for e in sendlog.read_entries(path)],
                             ["good"])

    def test_read_missing_file_is_empty(self):
        self.assertEqual(sendlog.read_entries("/nonexistent/badusb.log"), [])

    def test_describe_entry_is_one_line(self):
        entry = sendlog.make_entry(payload="p", text="x", status="completed",
                                   target="linux", events=4)
        line = sendlog.describe_entry(entry)
        self.assertNotIn("\n", line)
        self.assertIn("completed", line)
        self.assertIn("linux", line)


if __name__ == "__main__":
    unittest.main()
