"""Tests for the IR protocol codec."""
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import irproto  # noqa: E402


class RoundTripTests(unittest.TestCase):
    CASES = [
        {"protocol": "NEC", "address": 0x04, "command": 0x08},
        {"protocol": "NEC", "address": 0x00, "command": 0x45},
        {"protocol": "NEC", "address": 0xFF, "command": 0x7E},
        {"protocol": "NECext", "address": 0x1234, "command": 0x56},
        {"protocol": "Samsung32", "address": 0x07, "command": 0x02},
        {"protocol": "SIRC", "address": 0x01, "command": 0x15},
        {"protocol": "SIRC15", "address": 0x90, "command": 0x15},
        {"protocol": "SIRC20", "address": 0x1A3, "command": 0x15},
    ]

    def test_encode_then_decode_returns_the_signal(self):
        for sig in self.CASES:
            self.assertEqual(irproto.decode(irproto.encode(sig)), sig, sig)

    def test_decode_tolerates_capture_jitter(self):
        rng = random.Random(1)
        for sig in self.CASES:
            timings = irproto.encode(sig)
            jittered = [max(1, d + rng.randint(-90, 90)) for d in timings]
            self.assertEqual(irproto.decode(jittered), sig, sig)

    def test_every_supported_protocol_is_round_trippable(self):
        covered = {c["protocol"] for c in self.CASES}
        self.assertEqual(covered, set(irproto.SUPPORTED))


class NecTests(unittest.TestCase):
    def test_header_then_32_bits_then_trailing_mark(self):
        t = irproto.encode({"protocol": "NEC", "address": 0, "command": 0})
        self.assertEqual(t[:2], [irproto.NEC_HDR_PULSE, irproto.NEC_HDR_SPACE])
        self.assertEqual(len(t), 2 + 32 * 2 + 1)

    def test_standard_nec_checks_both_inversions(self):
        # address inverted correctly -> NEC, not NECext
        self.assertEqual(irproto.decode(irproto.encode(
            {"protocol": "NEC", "address": 0x12, "command": 0x34}))["protocol"], "NEC")

    def test_non_inverted_address_is_read_as_extended(self):
        t = irproto.encode({"protocol": "NECext", "address": 0x12AB, "command": 0x34})
        self.assertEqual(irproto.decode(t),
                         {"protocol": "NECext", "address": 0x12AB, "command": 0x34})

    def test_bad_command_inversion_is_rejected(self):
        self.assertIsNone(irproto.nec_decode(irproto._pd_encode(
            irproto.NEC_HDR_PULSE, irproto.NEC_HDR_SPACE, [0x12, 0xED, 0x34, 0x34])))


class SamsungTests(unittest.TestCase):
    def test_header_differs_from_nec(self):
        s = irproto.samsung_encode(0x07, 0x02)
        self.assertEqual(s[:2], [irproto.SAMSUNG_HDR_PULSE, irproto.SAMSUNG_HDR_SPACE])

    def test_nec_capture_is_not_read_as_samsung(self):
        nec = irproto.encode({"protocol": "NEC", "address": 1, "command": 2})
        self.assertIsNone(irproto.samsung_decode(nec))


class SircTests(unittest.TestCase):
    def test_bit_counts_map_to_names(self):
        self.assertEqual(irproto.sirc_decode(irproto.sirc_encode(1, 2, 12))["protocol"], "SIRC")
        self.assertEqual(irproto.sirc_decode(irproto.sirc_encode(1, 2, 15))["protocol"], "SIRC15")
        self.assertEqual(irproto.sirc_decode(irproto.sirc_encode(1, 2, 20))["protocol"], "SIRC20")


class SplitTests(unittest.TestCase):
    def _stream(self, *signals, gap=100000):
        """Join encoded signals with a long idle gap between them."""
        out = []
        for i, sig in enumerate(signals):
            if i:
                out.append(gap)  # idle space separating frames
            out += irproto.encode(sig)
        return out

    def test_a_single_signal_comes_back_whole(self):
        sig = {"protocol": "NEC", "address": 4, "command": 8}
        parts = irproto.split_signal(irproto.encode(sig))
        self.assertEqual(len(parts), 1)
        self.assertEqual(irproto.decode(parts[0]), sig)

    def test_two_presses_split_into_two(self):
        a = {"protocol": "NEC", "address": 4, "command": 8}
        b = {"protocol": "SIRC", "address": 1, "command": 0x12}
        parts = irproto.split_signal(self._stream(a, b))
        self.assertEqual(len(parts), 2)
        self.assertEqual(irproto.decode(parts[0]), a)
        self.assertEqual(irproto.decode(parts[1]), b)

    def test_the_header_space_does_not_split_a_frame(self):
        # NEC's 4500us header space must not be mistaken for a frame gap.
        sig = {"protocol": "NEC", "address": 0, "command": 0x45}
        self.assertEqual(len(irproto.split_signal(irproto.encode(sig))), 1)

    def test_short_fragments_are_dropped(self):
        # A NEC repeat code (9000, 2250, 560) is too short to be a signal.
        stream = irproto.encode({"protocol": "NEC", "address": 4, "command": 8})
        stream += [100000, 9000, 2250, 560]
        self.assertEqual(len(irproto.split_signal(stream)), 1)

    def test_a_trailing_gap_leaves_one_signal(self):
        stream = irproto.encode({"protocol": "NEC", "address": 4, "command": 8}) + [100000]
        parts = irproto.split_signal(stream)
        self.assertEqual(len(parts), 1)
        self.assertEqual(irproto.decode(parts[0]),
                         {"protocol": "NEC", "address": 4, "command": 8})


class RejectionTests(unittest.TestCase):
    def test_noise_decodes_to_nothing(self):
        self.assertIsNone(irproto.decode([100, 200, 300, 400, 500]))

    def test_empty_decodes_to_nothing(self):
        self.assertIsNone(irproto.decode([]))

    def test_truncated_nec_is_rejected(self):
        full = irproto.encode({"protocol": "NEC", "address": 1, "command": 2})
        self.assertIsNone(irproto.decode(full[:20]))

    def test_encode_rejects_an_unknown_protocol(self):
        with self.assertRaises(ValueError):
            irproto.encode({"protocol": "RC5", "address": 1, "command": 2})


if __name__ == "__main__":
    unittest.main()
