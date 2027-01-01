"""Unit tests for Flipper .sub parser/writer and EV1527/PT2262 decoder."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import subfile  # noqa: E402


def encode_ev1527_pulses(code: int, te_us: int = 350, sync_low_us: int = 10850) -> list[int]:
    out: list[int] = []
    for shift in range(23, -1, -1):
        bit = (code >> shift) & 1
        if bit == 0:
            out.extend([te_us, -3 * te_us])
        else:
            out.extend([3 * te_us, -te_us])
    out.extend([te_us, -sync_low_us])
    return out


class SubFileTests(unittest.TestCase):

    def test_roundtrip_and_multiline_chunking(self):
        raw = [350 if i % 2 == 0 else -700 for i in range(600)]
        sf = subfile.SubFile(frequency_hz=433_920_000, preset="AM650", raw_data=raw)
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "demo.sub")
            sf.save(path)
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            self.assertIn("Filetype: Flipper SubGhz RAW File", text)
            self.assertIn("Preset: FuriHalSubGhzPresetOok650Async", text)
            self.assertEqual(text.count("RAW_Data:"), 2)
            loaded = subfile.load_sub_file(path)
        self.assertEqual(loaded.frequency_hz, 433_920_000)
        self.assertEqual(loaded.short_preset, "AM650")
        self.assertEqual(loaded.raw_data, raw)

    def test_filter_glitches_absorbs_short_spikes(self):
        pulses = [500, -40, 460, -1000, 30, -970]
        cleaned = subfile.filter_glitches(pulses, min_us=80)
        self.assertEqual(cleaned, [1000, -2000])

    def test_split_bursts_on_silence_gap(self):
        frame = encode_ev1527_pulses(0xA5C301, te_us=350, sync_low_us=20_000)
        stream = [-5000] + frame + frame
        bursts = subfile.split_bursts(stream, gap_us=15_000, min_pulses=24)
        self.assertEqual(len(bursts), 2)
        self.assertEqual(len(bursts[0]), 49)  # 24 pairs + sync HIGH

    def test_decode_ev1527_roundtrip(self):
        frame = encode_ev1527_pulses(0x12AB45, te_us=320)
        dec = subfile.decode_ev1527(frame)
        self.assertIsNotNone(dec)
        self.assertEqual(dec.code, 0x12AB45)
        self.assertEqual(dec.address, 0x12AB4)
        self.assertEqual(dec.button, 0x5)
        self.assertAlmostEqual(dec.te_us, 320.0, delta=1.0)

    def test_decode_ev1527_rejects_random_pulses(self):
        self.assertIsNone(subfile.decode_ev1527([100, -100] * 10))
        self.assertIsNone(subfile.decode_ev1527([500, -500] * 24))

    def test_summarize_bursts_includes_decode(self):
        frame = encode_ev1527_pulses(0xABCDEF, te_us=350)
        lines = subfile.summarize_bursts([frame[:49]])
        self.assertEqual(len(lines), 1)
        self.assertIn("EV1527 0xABCDEF", lines[0])
        self.assertIn("btn=0xF", lines[0])

    def test_default_gap_splits_ev1527_10ms_sync_and_consensus(self):
        frame = encode_ev1527_pulses(0x0FBA61, te_us=334, sync_low_us=10350)
        bursts = subfile.split_bursts(frame * 3, min_pulses=24)
        self.assertEqual(len(bursts), 3)
        cons = "\n".join(subfile.format_consensus(bursts))
        self.assertIn("0x0FBA61", cons)
        self.assertIn("x3/3 frames", cons)

    def test_inspect_shows_all_bursts_without_truncation(self):
        import contextlib, io
        import zeroflip_subghz as zsub

        frame = encode_ev1527_pulses(0x0FBA61, te_us=334, sync_low_us=10350)
        sf = subfile.SubFile(frequency_hz=433_920_000, preset="AM650", raw_data=frame * 25)
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "many.sub")
            sf.save(path)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = zsub.main(["inspect", path])
        out = buf.getvalue()
        self.assertEqual(rc, 0)
        self.assertNotIn("more)", out)
        self.assertIn("Burst #25:", out)


if __name__ == "__main__":
    unittest.main()
