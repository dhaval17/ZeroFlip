"""Tests for the observe/read capture processing (no hardware)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import irproto  # noqa: E402
import zeroflip_ir as zir  # noqa: E402


def ir_ctl_text(timings, kind_first="pulse"):
    """Render timings as `ir-ctl -r` output (pulse/space lines)."""
    lines = []
    kind = kind_first
    for d in timings:
        lines.append("%s %d" % (kind, d))
        kind = "space" if kind == "pulse" else "pulse"
    return "\n".join(lines) + "\n"


def nec(cmd, addr=4):
    return irproto.encode({"protocol": "NEC", "address": addr, "command": cmd})


class ParseIrCtlTests(unittest.TestCase):
    def test_pulse_space_lines(self):
        self.assertEqual(zir.parse_ir_ctl("pulse 9000\nspace 4500\npulse 560\n"),
                         [9000, 4500, 560])

    def test_plus_minus_form(self):
        self.assertEqual(zir.parse_ir_ctl("+9000 -4500 +560"), [9000, 4500, 560])

    def test_timeout_becomes_a_space(self):
        self.assertEqual(zir.parse_ir_ctl("pulse 560\ntimeout 100000\n"),
                         [560, 100000])

    def test_leading_space_is_dropped(self):
        # ir-ctl may emit an initial idle space; the stream must start on a pulse.
        self.assertEqual(zir.parse_ir_ctl("space 5000\npulse 9000\nspace 4500\n"),
                         [9000, 4500])

    def test_empty_input(self):
        self.assertEqual(zir.parse_ir_ctl(""), [])


class ProcessCaptureTests(unittest.TestCase):
    def test_single_press_is_decoded(self):
        signals = zir.process_capture(ir_ctl_text(nec(0x08)))
        self.assertEqual(len(signals), 1)
        self.assertEqual(signals[0]["protocol"], "NEC")
        self.assertEqual(signals[0]["command"], 0x08)
        self.assertEqual(signals[0]["type"], "parsed")

    def test_a_held_button_is_saved_once(self):
        # Same frame three times (as a held button repeats) -> one signal.
        stream = nec(0x08) + [100000] + nec(0x08) + [100000] + nec(0x08)
        signals = zir.process_capture(ir_ctl_text(stream))
        self.assertEqual(len(signals), 1)

    def test_distinct_buttons_are_kept_separately(self):
        stream = nec(0x08) + [100000] + nec(0x09) + [100000] + nec(0x0A)
        signals = zir.process_capture(ir_ctl_text(stream))
        self.assertEqual(sorted(s["command"] for s in signals), [0x08, 0x09, 0x0A])

    def test_names_use_the_prefix(self):
        signals = zir.process_capture(ir_ctl_text(nec(0x08)), name_prefix="TV")
        self.assertTrue(signals[0]["name"].startswith("TV_NEC_"))

    def test_an_unknown_signal_is_kept_raw(self):
        # A valid-length but unrecognised frame: a long run of equal pulses.
        weird = [600, 600] * 20
        signals = zir.process_capture(ir_ctl_text([100000] + weird))
        self.assertEqual(len(signals), 1)
        self.assertEqual(signals[0]["type"], "raw")

    def test_nothing_in_empty_capture(self):
        self.assertEqual(zir.process_capture(""), [])


class MergeTests(unittest.TestCase):
    def test_new_signals_are_added(self):
        existing = zir.process_capture(ir_ctl_text(nec(0x08)))
        incoming = zir.process_capture(ir_ctl_text(nec(0x09)))
        merged, added = zir.merge_signals(existing, incoming)
        self.assertEqual(added, 1)
        self.assertEqual(len(merged), 2)

    def test_a_signal_already_present_is_not_duplicated(self):
        existing = zir.process_capture(ir_ctl_text(nec(0x08)))
        incoming = zir.process_capture(ir_ctl_text(nec(0x08)))
        merged, added = zir.merge_signals(existing, incoming)
        self.assertEqual(added, 0)
        self.assertEqual(len(merged), 1)


if __name__ == "__main__":
    unittest.main()


class ResolveRemoteTests(unittest.TestCase):
    """A bare name belongs in remotes/, so nobody types the directory twice."""

    def test_bare_name_lands_in_remotes_with_an_ir_suffix(self):
        path = zir.resolve_remote("sony-tv", "/r")
        self.assertEqual(path, os.path.join("/r", "sony-tv.ir"))

    def test_existing_suffix_is_not_doubled(self):
        self.assertEqual(zir.resolve_remote("sony-tv.ir", "/r"),
                         os.path.join("/r", "sony-tv.ir"))

    def test_a_path_of_your_own_is_respected(self):
        # Someone deliberately writing elsewhere should not be redirected.
        self.assertEqual(zir.resolve_remote("/tmp/abs.ir", "/r"), "/tmp/abs.ir")
        self.assertEqual(zir.resolve_remote("sub/dir/y.ir", "/r"), "sub/dir/y.ir")

    def test_a_relative_path_still_gains_a_suffix(self):
        self.assertEqual(zir.resolve_remote("sub/y", "/r"), "sub/y.ir")

    def test_another_extension_is_left_alone(self):
        self.assertEqual(zir.resolve_remote("mine.txt", "/r"),
                         os.path.join("/r", "mine.txt"))

    def test_surrounding_space_is_ignored(self):
        self.assertEqual(zir.resolve_remote("  sony-tv  ", "/r"),
                         os.path.join("/r", "sony-tv.ir"))

    def test_an_empty_name_is_refused(self):
        for bad in ("", "   ", None):
            with self.assertRaises(ValueError):
                zir.resolve_remote(bad, "/r")


class CaptureNameTests(unittest.TestCase):
    """Auto-generated names must not read as protocol variants."""

    def test_labels_address_and_command(self):
        self.assertEqual(
            zir.capture_name({"protocol": "SIRC", "address": 0x01, "command": 0x15}),
            "Captured_SIRC_a01_c15")

    def test_sony_commands_no_longer_look_like_sirc_variants(self):
        # 0x15 and 0x20 are exactly the numbers in SIRC15 and SIRC20.
        for cmd in (0x15, 0x20):
            name = zir.capture_name(
                {"protocol": "SIRC", "address": 0x01, "command": cmd})
            self.assertNotIn("SIRC_%X" % cmd, name)
            self.assertNotIn("SIRC%X" % cmd, name)

    def test_address_keeps_two_devices_apart(self):
        one = zir.capture_name({"protocol": "NEC", "address": 0x04, "command": 0x08})
        two = zir.capture_name({"protocol": "NEC", "address": 0x77, "command": 0x08})
        self.assertNotEqual(one, two)

    def test_wide_addresses_are_not_truncated(self):
        name = zir.capture_name(
            {"protocol": "NECext", "address": 0x1234, "command": 0x56})
        self.assertIn("a1234", name)

    def test_prefix_is_honoured(self):
        name = zir.capture_name(
            {"protocol": "NEC", "address": 0x04, "command": 0x08}, "TV")
        self.assertTrue(name.startswith("TV_"))

    def test_names_never_contain_spaces(self):
        # The menu's picker takes the first whitespace-separated field.
        for proto in ("NEC", "NECext", "Samsung32", "SIRC", "SIRC15", "SIRC20"):
            name = zir.capture_name(
                {"protocol": proto, "address": 0xAB, "command": 0xCD})
            self.assertNotIn(" ", name)
