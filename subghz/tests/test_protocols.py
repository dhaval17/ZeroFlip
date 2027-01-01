"""Unit tests for multi-protocol OOK decoders, histogram, waveform, anomalies & exports."""

import contextlib
import io
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import protocols                   # noqa: E402
import subfile                     # noqa: E402
import zeroflip_subghz as zsub     # noqa: E402


def encode_hl_1to3(code: int, n_bits: int, te_us: int = 334, sync_low_us: int = 10350) -> list[int]:
    out: list[int] = []
    for shift in range(n_bits - 1, -1, -1):
        if (code >> shift) & 1:
            out.extend([3 * te_us, -te_us])
        else:
            out.extend([te_us, -3 * te_us])
    out.extend([te_us, -sync_low_us])
    return out


def encode_lh_1to2(code: int, n_bits: int, te_us: int = 320, *, pilot_high: bool = True) -> list[int]:
    out: list[int] = []
    if pilot_high:
        out.append(te_us)
    for shift in range(n_bits - 1, -1, -1):
        if (code >> shift) & 1:
            out.extend([-2 * te_us, te_us])
        else:
            out.extend([-te_us, 2 * te_us])
    return out


class ProtocolAndInspectTests(unittest.TestCase):

    def test_pt2262_tristate_and_ev1527_decode(self):
        # 00 11 01 10 -> 0 1 F ?
        self.assertEqual(protocols.pt2262_tristate(0b00110110, 8), "01F?")
        frame = encode_hl_1to3(0x0FBA61, 24, te_us=334)[:49]
        decs = protocols.decode_burst_all(frame)
        self.assertEqual([d.protocol for d in decs], ["EV1527", "PT2262"])
        self.assertEqual(decs[0].hex_str, "0x0FBA61")
        self.assertIn("addr=0x0FBA6", decs[0].detail)
        self.assertIn("tri=", decs[1].detail)

    def test_ht12e_12bit_decode(self):
        frame = encode_hl_1to3(0xA5C, 12, te_us=350)[:25]
        dec = protocols.decode_burst_primary(frame)
        self.assertIsNotNone(dec)
        self.assertEqual(dec.protocol, "HT12E")
        self.assertEqual(dec.code, 0xA5C)
        self.assertIn("addr=0xA5", dec.detail)

    def test_came_12bit_and_24bit_decode(self):
        f12 = encode_lh_1to2(0xABC, 12, te_us=320)
        d12 = protocols.decode_burst_primary(f12)
        self.assertIsNotNone(d12)
        self.assertEqual(d12.protocol, "Came-12")
        self.assertEqual(d12.code, 0xABC)

        f24 = encode_lh_1to2(0x123456, 24, te_us=320, pilot_high=False)
        d24 = protocols.decode_burst_primary(f24)
        self.assertIsNotNone(d24)
        self.assertEqual(d24.protocol, "Came-24")
        self.assertEqual(d24.code, 0x123456)

    def test_nice_flo_12bit_decode(self):
        frame = encode_lh_1to2(0x5A3, 12, te_us=700)
        dec = protocols.decode_burst_primary(frame)
        self.assertIsNotNone(dec)
        self.assertEqual(dec.protocol, "NiceFLO-12")
        self.assertEqual(dec.code, 0x5A3)

    def test_format_princeton_sub(self):
        txt = protocols.format_princeton_sub(433_920_000, "FuriHalSubGhzPresetOok650Async", 0x0FBA61, 333.7)
        self.assertIn("Filetype: Flipper SubGhz Key File", txt)
        self.assertIn("Protocol: Princeton", txt)
        self.assertIn("Bit: 24", txt)
        self.assertIn("Key: 00 00 00 00 00 0F BA 61", txt)
        self.assertIn("TE: 334", txt)

    def test_pulse_histogram_labels_short_long_sync(self):
        raw = encode_hl_1to3(0x0FBA61, 24, te_us=334, sync_low_us=10350) * 3
        hist = "\n".join(subfile.format_pulse_histogram(raw))
        self.assertIn("short", hist)
        self.assertIn("long", hist)
        self.assertIn("sync", hist)

    def test_anomalies_flags_truncated_and_flipped_bit(self):
        good = encode_hl_1to3(0x0FBA61, 24, te_us=334)[:49]
        flipped = encode_hl_1to3(0x0FBA60, 24, te_us=334)[:49]
        trunc = good[:47]
        out = "\n".join(subfile.format_anomalies([good, good, good, flipped, trunc]))
        self.assertIn("Burst # 4", out)
        self.assertIn("0x0FBA60 != 0x0FBA61", out)
        self.assertIn("Burst # 5", out)
        self.assertIn("truncated (47/49 pulses)", out)

    def test_waveform_and_preview_and_exports(self):
        raw = encode_hl_1to3(0x0FBA61, 24, te_us=334, sync_low_us=10350) * 3
        raw = raw[:-2]  # truncate last frame
        sf = subfile.SubFile(frequency_hz=433_920_000, preset="AM650", raw_data=raw)
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "src.sub")
            clean_out = os.path.join(td, "clean.sub")
            princ_out = os.path.join(td, "princ.sub")
            sf.save(src)

            prev = subfile.preview_sub_file(src)
            self.assertIn("433.92 MHz", prev)
            self.assertIn("EV1527 0x0FBA61", prev)

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = zsub.main([
                    "inspect", src,
                    "--wave", "1",
                    "--export-clean", clean_out,
                    "--export-burst", "1",
                    "--export-repeats", "2",
                    "--export-princeton", princ_out,
                ])
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertIn("Pulse-width histogram:", out)
            self.assertIn("Waveform — Burst #1", out)
            self.assertIn("0000 1111 1011 1010 0110 0001", out)
            self.assertIn("Anomalies", out)

            clean_sf = subfile.load_sub_file(clean_out)
            self.assertEqual(len(subfile.split_bursts(clean_sf.raw_data)), 2)

            with open(princ_out, encoding="utf-8") as fh:
                ptxt = fh.read()
            self.assertIn("Protocol: Princeton", ptxt)
            self.assertIn("00 00 00 00 00 0F BA 61", ptxt)


if __name__ == "__main__":
    unittest.main()
