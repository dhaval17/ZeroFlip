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
