"""Tests for LIRC RX/TX auto-detection and ir-ctl send-file formatting."""
import os
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import zeroflip_ir as zi  # noqa: E402


FEATURES = {
    "/dev/lirc0": (
        "Receive features /dev/lirc0:\n - Device can receive raw IR\n"
        "Send features /dev/lirc0:\n - Device cannot send\n"
    ),
    "/dev/lirc1": (
        "Receive features /dev/lirc1:\n - Device cannot receive\n"
        "Send features /dev/lirc1:\n - Device can send raw IR\n"
    ),
}


def fake_run(cmd, **_kwargs):
    dev = cmd[cmd.index("-d") + 1]
    return SimpleNamespace(stdout=FEATURES.get(dev, ""), stderr="")


class DeviceSelectionTests(unittest.TestCase):

    def test_selects_tx_and_rx_devices_separately(self):
        devs = ["/dev/lirc0", "/dev/lirc1"]
        self.assertEqual(zi.find_lirc_device("receive", devs, run=fake_run), "/dev/lirc0")
        self.assertEqual(zi.find_lirc_device("send", devs, run=fake_run), "/dev/lirc1")

    def test_handles_reversed_device_order(self):
        devs = ["/dev/lirc1", "/dev/lirc0"]
        self.assertEqual(zi.find_lirc_device("receive", devs, run=fake_run), "/dev/lirc0")
        self.assertEqual(zi.find_lirc_device("send", devs, run=fake_run), "/dev/lirc1")

    def test_returns_none_when_no_tx_device(self):
        self.assertIsNone(zi.find_lirc_device("send", ["/dev/lirc0"], run=fake_run))


class IrCtlTextTests(unittest.TestCase):

    def test_drops_trailing_space(self):
        text = zi._ir_ctl_text([2400, 600, 1200, 600])
        self.assertEqual(text, "pulse 2400\nspace 600\npulse 1200\n")

    def test_keeps_odd_length_ending_on_pulse(self):
        text = zi._ir_ctl_text([2400, 600, 1200])
        self.assertEqual(text, "pulse 2400\nspace 600\npulse 1200\n")


class TxDefaultsAndRepeatTests(unittest.TestCase):

    def test_sirc_uses_40khz_and_3_repeats(self):
        sig = {"type": "parsed", "protocol": "SIRC", "address": 1, "command": 0x15}
        self.assertEqual(zi._signal_tx_defaults(sig), (40000, 3, 45000))

    def test_nec_uses_38khz_and_1_repeat(self):
        sig = {"type": "parsed", "protocol": "NEC", "address": 0, "command": 0x12}
        self.assertEqual(zi._signal_tx_defaults(sig), (38000, 1, 0))

    def test_repeat_timings_joins_odd_frames_with_gap(self):
        frame = [2400, 600, 1200, 600]  # trailing space trimmed -> [2400, 600, 1200] (4200 us)
        rep = zi._repeat_timings(frame, repeats=3, period_us=45000)
        expected_gap = 45000 - (2400 + 600 + 1200)
        self.assertEqual(
            rep,
            [2400, 600, 1200, expected_gap, 2400, 600, 1200, expected_gap, 2400, 600, 1200],
        )
        self.assertEqual(len(rep) % 2, 1)

    def test_chunk_repeats_respects_lirc_512_limit(self):
        # SIRC 12-bit frame is 25 entries (sample-only limit -> 19 per batch)
        chunks = zi._chunk_repeats(25, 30)
        self.assertEqual(chunks, [19, 11])
        self.assertEqual(sum(chunks), 30)
        for c in chunks:
            self.assertLessEqual(c * 25 + (c - 1), zi.LIRC_MAX_SAMPLES)
        # With real SIRC duration (45 ms period -> <= 450 ms per batch -> 10 per batch)
        dur_chunks = zi._chunk_repeats(25, 30, frame_us=17400, gap_us=27600)
        self.assertEqual(dur_chunks, [10, 10, 10])
        for c in dur_chunks:
            self.assertLessEqual(c * 17400 + (c - 1) * 27600, zi.LIRC_MAX_DURATION_US)
        # NEC frame is 67 entries -> max 7 repeats per write
        self.assertEqual(zi._chunk_repeats(67, 10), [7, 3])
        # Small counts stay in one chunk
        self.assertEqual(zi._chunk_repeats(25, 3, frame_us=17400, gap_us=27600), [3])


if __name__ == "__main__":
    unittest.main()
