"""Unit tests for Discovery & RF features (Frequency Analyzer & auto-save naming)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cc1101                   # noqa: E402
import zeroflip_subghz as zsub  # noqa: E402


def encode_ev1527(code: int, te_us: int = 334) -> list[int]:
    out: list[int] = []
    for shift in range(23, -1, -1):
        if (code >> shift) & 1:
            out.extend([3 * te_us, -te_us])
        else:
            out.extend([te_us, -3 * te_us])
    out.append(te_us)
    return out


class DiscoveryTests(unittest.TestCase):

    def test_detect_new_peaks_suppresses_steady_spurs(self):
        # Bin 0 is a strong steady spur (baseline -66, now -65 -> SNR +1 dB -> ignored).
        # Bin 1 is a quiet channel with a real new burst (baseline -98, now -60 -> SNR +38 dB!).
        # Bin 2 is quiet noise (baseline -99, now -96 -> ignored).
        baseline = [-66.0, -98.0, -99.0]
        bins = [
            cc1101.BandBin(433.30, -65.0, -65.0, -65.0, -65.0, 1),
            cc1101.BandBin(433.92, -60.0, -60.0, -60.0, -60.0, 1),
            cc1101.BandBin(434.20, -96.0, -96.0, -96.0, -96.0, 1),
        ]
        hit = cc1101.detect_new_peaks(bins, baseline, margin_db=15.0, min_dbm=-85.0)
        self.assertIsNotNone(hit)
        self.assertAlmostEqual(hit.freq_mhz, 433.92)

    def test_detect_new_peaks_ignores_below_min_dbm(self):
        baseline = [-102.0]
        bins = [cc1101.BandBin(433.92, -86.0, -86.0, -86.0, -86.0, 1)]
        self.assertIsNone(cc1101.detect_new_peaks(bins, baseline, margin_db=15.0, min_dbm=-85.0))

    def test_make_capture_filename_embeds_decoded_protocol(self):
        burst = encode_ev1527(0x0FBA61)
        fname = zsub._make_capture_filename(433.92, [burst])
        self.assertTrue(fname.startswith("433920khz_"))
        self.assertTrue(fname.endswith("_EV1527_0FBA61.sub"))

        raw_name = zsub._make_capture_filename(433.92, [[100, -200] * 10])
        self.assertTrue(raw_name.endswith(".sub"))
        self.assertNotIn("EV1527", raw_name)

    def test_scan_all_bands_and_report(self):
        from test_cc1101 import FakeCC1101Transport

        tr = FakeCC1101Transport(peak_freq_mhz=433.92)
        with cc1101.CC1101(tr, sleep_fn=lambda _: None) as radio:
            results = cc1101.scan_all_bands(radio, sweeps=1, dwell_ms=0.0, step_scale=4.0)
        self.assertEqual([r[0] for r in results], ["300-348", "387-464", "779-928"])
        report = cc1101.format_all_bands_report(results, width=20, max_rows_per_band=6, top_n=5)
        self.assertIn("ALL-BAND SCAN", report)
        self.assertIn("Band 300-348 MHz", report)
        self.assertIn("Band 387-464 MHz", report)
        self.assertIn("Band 779-928 MHz", report)
        self.assertIn("Top 3 signals per band", report)
        self.assertIn("Peak      Avg    Min     +SNR   Hint", report)
        self.assertIn("300-348", report)
        self.assertIn("387-464", report)
        self.assertIn("779-928", report)
        self.assertIn("attenuated", report)
        self.assertEqual(cc1101._signal_hint(312.0), "26 MHz XTAL (x12)")
        self.assertEqual(cc1101._signal_hint(873.0), "Cellular B5 DL")


if __name__ == "__main__":
    unittest.main()
