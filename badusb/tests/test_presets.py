"""Tests for the preset store: a saved target plus payload."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import presets  # noqa: E402

PAYLOAD_ROOT = presets.PAYLOAD_ROOT


def make(name="One", target="macos", payload="any/demo_hello.txt", **extra):
    preset = {"name": name, "target": target, "payload": payload}
    preset.update(extra)
    return preset


class StoreTests(unittest.TestCase):
    def test_save_then_load_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "sub", "presets.json")  # dir is created
            self.assertTrue(presets.save([make()], path))
            self.assertEqual(presets.load(path), [make()])

    def test_missing_file_is_empty(self):
        self.assertEqual(presets.load("/nonexistent/presets.json"), [])

    def test_corrupt_file_is_empty_rather_than_fatal(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "presets.json")
            with open(path, "w", encoding="utf-8") as f:
                f.write("{not json")
            self.assertEqual(presets.load(path), [])

    def test_entries_without_a_name_are_dropped(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "presets.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump([{"target": "macos"}, make()], f)
            self.assertEqual(presets.load(path), [make()])

    def test_save_reports_failure_rather_than_raising(self):
        self.assertFalse(presets.save([make()], "/proc/cannot/write.json"))


class LookupTests(unittest.TestCase):
    def test_find_is_case_insensitive(self):
        store = [make(name="Mac hello")]
        self.assertIsNotNone(presets.find(store, "mac hello"))
        self.assertIsNotNone(presets.find(store, "  MAC HELLO "))

    def test_find_missing_returns_none(self):
        self.assertIsNone(presets.find([make()], "nope"))

    def test_add_replaces_a_preset_of_the_same_name(self):
        store = presets.add([make(target="linux")], make(target="macos"))
        self.assertEqual(len(store), 1)
        self.assertEqual(store[0]["target"], "macos")

    def test_add_keeps_others(self):
        store = presets.add([make(name="A")], make(name="B"))
        self.assertEqual(sorted(p["name"] for p in store), ["A", "B"])

    def test_remove(self):
        self.assertEqual(presets.remove([make(name="A")], "a"), [])

    def test_remove_unknown_changes_nothing(self):
        self.assertEqual(len(presets.remove([make(name="A")], "B")), 1)


class PayloadTests(unittest.TestCase):
    def test_path_is_relative_to_the_payload_root(self):
        self.assertEqual(presets.payload_path(make(payload="any/x.txt")),
                         os.path.join(PAYLOAD_ROOT, "any/x.txt"))

    def test_a_shipped_payload_is_not_missing(self):
        self.assertFalse(presets.is_missing(make(payload="any/demo_hello.txt")))

    def test_a_deleted_payload_is_missing(self):
        self.assertTrue(presets.is_missing(make(payload="any/gone.txt")))

    def test_list_payloads_covers_any_plus_the_target(self):
        found = presets.list_payloads("macos")
        self.assertIn("any/demo_hello.txt", found)
        self.assertIn("macos/demo_textedit_hello.txt", found)
        self.assertNotIn("windows/demo_notepad_hello.txt", found)

    def test_list_payloads_for_an_unknown_target_still_offers_portable_ones(self):
        found = presets.list_payloads("nosuchos")
        self.assertIn("any/demo_hello.txt", found)


class DescribeTests(unittest.TestCase):
    def test_describe_is_one_line_with_the_essentials(self):
        line = presets.describe(make(name="Mac hello"))
        self.assertNotIn("\n", line)
        self.assertIn("Mac hello", line)
        self.assertIn("macos", line)
        self.assertIn("any/demo_hello.txt", line)

    def test_describe_flags_a_missing_payload(self):
        self.assertIn("PAYLOAD MISSING",
                      presets.describe(make(payload="any/gone.txt")))

    def test_describe_shows_timing_overrides(self):
        self.assertIn("25ms/key", presets.describe(make(key_delay=25)))


if __name__ == "__main__":
    unittest.main()
