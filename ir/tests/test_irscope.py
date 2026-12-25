"""Tests for the live monitor's rendering."""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import irproto  # noqa: E402
import irscope  # noqa: E402

# A real Sony SIRC-12 "Power" frame, captured off a TV remote.
SONY_POWER = [2349, 646, 1142, 643, 547, 644, 1142, 646, 545, 647, 1140, 646,
              548, 643, 545, 646, 1142, 646, 548, 643, 545, 646, 546, 645, 556]


class WaveformTests(unittest.TestCase):
    def test_starts_on_a_mark(self):
        wave = irscope.waveform(SONY_POWER, 44)
        self.assertTrue(wave.startswith(irscope.MARK))

    def test_never_exceeds_the_width(self):
        # NEC needs 67 characters before any scaling, so it must be cut down.
        for frame in (SONY_POWER,
                      irproto.nec_encode(0x04, 0x08),
                      irproto.samsung_encode(0x07, 0x02),
                      irproto.sirc_encode(0x1A, 0x2D, 20)):
            for width in (20, 44, 80, 120):
                self.assertLessEqual(len(irscope.waveform(frame, width)), width)

    def test_short_frame_fills_the_width_exactly(self):
        # Cumulative boundaries, not per-edge rounding: 25 edges each rounded
        # up on their own would overshoot by a dozen characters.
        self.assertEqual(len(irscope.waveform(SONY_POWER, 44)), 44)
        self.assertEqual(len(irscope.waveform(SONY_POWER, 80)), 80)

    def test_long_frame_is_marked_as_truncated(self):
        wave = irscope.waveform(irproto.nec_encode(0x04, 0x08), 44)
        self.assertTrue(wave.endswith(irscope.ELLIPSIS))

    def test_every_edge_survives_when_there_is_room(self):
        # One cell minimum per edge, so no pulse disappears entirely.
        wave = irscope.waveform(SONY_POWER, 200)
        self.assertGreaterEqual(len(wave), len(SONY_POWER))

    def test_alternates_mark_and_space(self):
        wave = irscope.waveform([1000, 1000, 1000], 30)
        self.assertEqual(wave, (irscope.MARK * 10) + (irscope.SPACE * 10)
                         + (irscope.MARK * 10))

    def test_degenerate_input(self):
        self.assertEqual(irscope.waveform([], 44), "")
        self.assertEqual(irscope.waveform([0, 0], 44), "")
        self.assertEqual(irscope.waveform(SONY_POWER, 0), "")


class SummariseTests(unittest.TestCase):
    def test_reports_the_shape(self):
        info = irscope.summarise(SONY_POWER)
        self.assertEqual(info["edges"], 25)
        self.assertEqual(info["header_pulse"], 2349)
        self.assertEqual(info["header_space"], 646)
        self.assertEqual(info["duration_us"], sum(SONY_POWER))

    def test_empty_frame(self):
        self.assertEqual(irscope.summarise([])["edges"], 0)


class SignalKeyTests(unittest.TestCase):
    def test_jittered_repeats_of_one_button_share_a_key(self):
        # Two presses of the same button never have identical timings; they
        # must still collapse onto one monitor line.
        jittered = [t + (3 if i % 2 else -3) for i, t in enumerate(SONY_POWER)]
        a = irscope.signal_key(irproto.decode(SONY_POWER), SONY_POWER)
        b = irscope.signal_key(irproto.decode(jittered), jittered)
        self.assertEqual(a, b)

    def test_different_commands_differ(self):
        power = irproto.sirc_encode(0x01, 0x15)
        volume = irproto.sirc_encode(0x01, 0x12)
        self.assertNotEqual(
            irscope.signal_key(irproto.decode(power), power),
            irscope.signal_key(irproto.decode(volume), volume))

    def test_undecodable_frames_key_on_their_timings(self):
        frame = [900, 400, 900, 400, 1800]
        self.assertIsNone(irproto.decode(frame))
        self.assertEqual(irscope.signal_key(None, frame), ("raw", tuple(frame)))


class LineTests(unittest.TestCase):
    def test_decoded_frame_names_its_payload(self):
        text = irscope.describe_frame(irproto.decode(SONY_POWER), SONY_POWER)
        self.assertIn("SIRC", text)
        self.assertIn("0x01", text)
        self.assertIn("0x15", text)

    def test_unknown_frame_falls_back_to_its_shape(self):
        frame = [900, 400, 900, 400, 1800]
        text = irscope.describe_frame(None, frame)
        self.assertIn("unknown", text)
        self.assertIn("5 edges", text)

    def test_repeat_counter_only_shows_above_one(self):
        # Matched on a word boundary: the addresses are written 0x01, so a
        # bare "x" is not evidence of a counter.
        decoded = irproto.decode(SONY_POWER)
        once = irscope.format_line(decoded, SONY_POWER, 1)
        thrice = irscope.format_line(decoded, SONY_POWER, 3)
        self.assertIsNone(re.search(r"\bx\d+", once))
        self.assertIsNotNone(re.search(r"\bx3\b", thrice))

    def test_counter_keeps_the_line_length_steady(self):
        # The monitor rewrites the line in place with \r, so a growing count
        # must not shift anything or leave residue behind.
        decoded = irproto.decode(SONY_POWER)
        lengths = {len(irscope.format_line(decoded, SONY_POWER, n, "10:42:01"))
                   for n in (1, 3, 42, 999)}
        self.assertEqual(len(lengths), 1)


if __name__ == "__main__":
    unittest.main()


class MonitorStreamTests(unittest.TestCase):
    """The display loop itself, driven from captured text rather than a device."""

    POWER = ("+2349 -646 +1142 -643 +547 -644 +1142 -646 +545 -647 +1140 -646 "
             "+548 -643 +545 -646 +1142 -646 +548 -643 +545 -646 +546 -645 "
             "+556 -19882")
    VOLUP = ("+2328 -652 +1131 -657 +532 -655 +1133 -655 +536 -658 +1129 -655 "
             "+536 -655 +539 -652 +1131 -656 +535 -655 +1135 -655 +537 -656 "
             "+534 -17298")

    def _run(self, lines):
        import io
        import zeroflip_ir
        out = io.StringIO()
        frames, distinct = zeroflip_ir.monitor_stream(lines, out=out)
        return frames, distinct, out.getvalue()

    def test_counts_every_frame(self):
        frames, _, _ = self._run([self.POWER] * 5)
        self.assertEqual(frames, 5)

    def test_a_held_button_stays_on_one_line(self):
        # Five repeats of one button must not scroll five lines past the user.
        _, distinct, text = self._run([self.POWER] * 5)
        self.assertEqual(distinct, 1)
        self.assertEqual(text.count("\n"), 0)
        self.assertIn("x5", text.split("\r")[-1])

    def test_a_new_signal_starts_a_new_line(self):
        _, distinct, text = self._run([self.POWER, self.POWER, self.VOLUP])
        self.assertEqual(distinct, 2)
        self.assertEqual(text.count("\n"), 1)

    def test_rewrites_in_place_for_each_repeat(self):
        _, _, text = self._run([self.POWER] * 3)
        self.assertEqual(text.count("\r"), 3)

    def test_blank_input_draws_nothing(self):
        frames, distinct, text = self._run([])
        self.assertEqual((frames, distinct, text), (0, 0, ""))

    def test_nothing_is_written_to_disk(self):
        # The whole point of monitor mode: no file is produced.
        before = set(os.listdir(os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "remotes")))
        self._run([self.POWER, self.VOLUP])
        after = set(os.listdir(os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "remotes")))
        self.assertEqual(before, after)
