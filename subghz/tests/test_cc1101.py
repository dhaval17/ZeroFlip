"""Unit tests for the CC1101 driver and CLI (no hardware required)."""

import contextlib
import io
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cc1101                     # noqa: E402
import zeroflip_subghz as zsub    # noqa: E402


class FakeCC1101Transport:
    def __init__(self, *, partnum=0x00, version=0x14, peak_freq_mhz=None, rssi_noise=0xC0, rssi_peak=0x28):
        self.partnum = partnum
        self.version = version
        self.peak_freq_mhz = peak_freq_mhz
        self.rssi_noise = rssi_noise  # -32 - 74 = -106 dBm
        self.rssi_peak = rssi_peak    # +20 - 74 = -54 dBm
        self.strobes: list[int] = []
        self.closed = False
        self.regs = {
            cc1101.REG_IOCFG2: 0x29,
            cc1101.REG_IOCFG0: 0x3F,
            cc1101.REG_FREQ2: 0x1E,
            cc1101.REG_FREQ1: 0xC4,
            cc1101.REG_FREQ0: 0xEC,
            cc1101.REG_MDMCFG4: 0x8C,
            cc1101.REG_MDMCFG2: 0x02,
            cc1101.REG_MCSM0: 0x04,
            cc1101.REG_PKTCTRL0: 0x05,
            cc1101.REG_AGCCTRL2: 0x03,
            cc1101.REG_CHANNR: 0x00,
        }
        self._clk_tick = 0

    def _cur_freq_mhz(self) -> float:
        return cc1101.regs_to_freq_hz(
            self.regs[cc1101.REG_FREQ2],
            self.regs[cc1101.REG_FREQ1],
            self.regs[cc1101.REG_FREQ0],
        ) / 1e6

    def xfer(self, data: list[int]) -> list[int]:
        hdr = data[0]
        addr = hdr & 0x3F
        if len(data) == 1:
            self.strobes.append(addr)
            if addr == cc1101.STROBE_SRES:
                self.regs[cc1101.REG_IOCFG2] = 0x29
                self.regs[cc1101.REG_IOCFG0] = 0x3F
                self.regs[cc1101.REG_FREQ2] = 0x1E
                self.regs[cc1101.REG_FREQ1] = 0xC4
                self.regs[cc1101.REG_FREQ0] = 0xEC
                return [0x0F]
            return [0x00]
        if (hdr & 0xC0) == cc1101.SPI_READ_STATUS:
            if addr == cc1101.STAT_PARTNUM:
                return [0x00, self.partnum]
            if addr == cc1101.STAT_VERSION:
                return [0x00, self.version]
            if addr == cc1101.STAT_MARCSTATE:
                return [0x00, 0x01]
            if addr == cc1101.STAT_RSSI:
                if self.peak_freq_mhz is not None and abs(self._cur_freq_mhz() - self.peak_freq_mhz) < 0.06:
                    return [0x00, self.rssi_peak]
                return [0x00, self.rssi_noise]
            return [0x00, 0x00]
        if hdr & cc1101.SPI_READ:
            return [0x00, self.regs.get(addr, 0x00)]
        self.regs[addr] = data[1]
        return [0x00, 0x00]

    def read_gpio(self, pin: int) -> int | None:
        reg = cc1101.REG_IOCFG0 if pin == cc1101.DEFAULT_GDO0_PIN else cc1101.REG_IOCFG2
        cfg = self.regs.get(reg, 0x2E)
        if cfg == cc1101.IOCFG_HW0:
            return 0
        if cfg == cc1101.IOCFG_HW1:
            return 1
        if cfg == cc1101.IOCFG_CLK_XOSC_192:
            self._clk_tick ^= 1
            return self._clk_tick
        return 0

    def close(self) -> None:
        self.closed = True


class CC1101Tests(unittest.TestCase):

    def test_freq_roundtrip_and_band_guard(self):
        f2, f1, f0 = cc1101.freq_hz_to_regs(433_920_000)
        self.assertEqual((f2, f1, f0), (0x10, 0xB0, 0x71))
        self.assertAlmostEqual(cc1101.regs_to_freq_hz(0x1E, 0xC4, 0xEC), 800_000_000, delta=500)
        cc1101.validate_frequency_hz(433_920_000)
        with self.assertRaises(cc1101.CC1101Error):
            cc1101.validate_frequency_hz(868_000_000)
        cc1101.validate_frequency_hz(868_000_000, allow_out_of_band=True)
        with self.assertRaises(cc1101.CC1101Error):
            cc1101.validate_frequency_hz(600_000_000, allow_out_of_band=True)

    def test_rssi_conversion_twos_complement(self):
        self.assertAlmostEqual(cc1101.raw_to_rssi_dbm(0x00), -74.0)
        self.assertAlmostEqual(cc1101.raw_to_rssi_dbm(0x7F), 127 / 2.0 - 74.0)
        self.assertAlmostEqual(cc1101.raw_to_rssi_dbm(0x80), -128 / 2.0 - 74.0)
        self.assertAlmostEqual(cc1101.raw_to_rssi_dbm(0xC0), -106.0)
        self.assertAlmostEqual(cc1101.raw_to_rssi_dbm(0xFF), -74.5)

    def test_stx_requires_explicit_opt_in(self):
        tr = FakeCC1101Transport()
        with cc1101.CC1101(tr, sleep_fn=lambda _: None) as radio:
            with self.assertRaises(cc1101.CC1101Error):
                radio.strobe(cc1101.STROBE_STX)
            radio.strobe(cc1101.STROBE_STX, allow_tx=True)
            self.assertIn(cc1101.STROBE_STX, tr.strobes)

    def test_tx_raw_refuses_without_confirm_flag(self):
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            rc = zsub.main(["tx-raw", "nonexistent.sub"])
        self.assertEqual(rc, 2)
        self.assertIn("--confirm-tx", buf.getvalue())
        self.assertEqual(cc1101.MAX_TX_REPEATS, 100)

    def test_probe_detects_chip_and_verifies_gpios(self):
        tr = FakeCC1101Transport()
        ticks = [0.0]

        def fake_mono():
            ticks[0] += 0.005
            return ticks[0]

        with cc1101.CC1101(tr, sleep_fn=lambda _: None, monotonic_fn=fake_mono) as radio:
            res = radio.probe(test_gpios=True)
        self.assertTrue(res.detected)
        self.assertEqual(res.partnum, 0x00)
        self.assertEqual(res.version, 0x14)
        self.assertTrue(res.freq0_test_ok)
        self.assertTrue(res.gdo0_test_ok)
        self.assertTrue(res.gdo2_test_ok)
        self.assertGreater(res.crystal_toggles, 0)
        self.assertEqual(tr.regs[cc1101.REG_FREQ0], 0xEC)
        self.assertTrue(tr.closed)

    def test_probe_rejects_unconnected_bus(self):
        class DeadTransport:
            def xfer(self, data):
                return [0xFF] * len(data)
            def read_gpio(self, pin):
                return 0
            def close(self):
                pass

        res = cc1101.CC1101(DeadTransport(), sleep_fn=lambda _: None).probe()
        self.assertFalse(res.detected)

    def test_scan_band_finds_peak_and_restores_registers(self):
        tr = FakeCC1101Transport(peak_freq_mhz=433.92)
        with cc1101.CC1101(tr, sleep_fn=lambda _: None) as radio:
            bins = radio.scan_band(433.5, 434.5, 100.0, sweeps=3, dwell_ms=0.0)
        self.assertEqual(len(bins), 11)
        best = max(bins, key=lambda b: b.peak_dbm)
        self.assertAlmostEqual(best.freq_mhz, 433.9, delta=0.05)
        self.assertAlmostEqual(best.peak_dbm, -54.0, delta=0.1)
        self.assertNotIn(cc1101.STROBE_STX, tr.strobes)
        # Original reset FREQ & MDMCFG4 restored.
        self.assertEqual(tr.regs[cc1101.REG_FREQ2], 0x1E)
        self.assertEqual(tr.regs[cc1101.REG_FREQ1], 0xC4)
        self.assertEqual(tr.regs[cc1101.REG_FREQ0], 0xEC)
        self.assertEqual(tr.regs[cc1101.REG_MDMCFG4], 0x8C)

    def test_recommended_fscal2_selects_low_and_high_vco(self):
        self.assertEqual(cc1101.recommended_fscal2(390_000_000), 0x0A)
        self.assertEqual(cc1101.recommended_fscal2(415_000_000), 0x0A)
        self.assertEqual(cc1101.recommended_fscal2(420_000_000), 0x2A)
        self.assertEqual(cc1101.recommended_fscal2(433_920_000), 0x2A)
        self.assertEqual(cc1101.recommended_fscal2(868_000_000), 0x2A)

    def test_format_spectrum_chart_and_rssi_meter(self):
        bins = [
            cc1101.BandBin(433.80, -106.0, -104.0, -108.0, -106.0, 3),
            cc1101.BandBin(433.92, -72.0, -54.0, -90.0, -68.0, 3),
            cc1101.BandBin(434.00, -105.0, -103.0, -107.0, -105.0, 3),
        ]
        chart = cc1101.format_spectrum_chart(bins, width=20, total_sweeps=3)
        self.assertIn("ISM 433.92", chart)
        self.assertIn("Peak: -54.0 dBm", chart)
        meter = cc1101.format_rssi_meter(433.92, -78.0, -54.0, -106.0, width=20)
        self.assertIn("433.920 MHz", meter)
        self.assertIn("-78.0 dBm", meter)

    def test_events_to_pulses(self):
        edges = [
            (1_000_000, True),
            (1_350_000, False),
            (2_400_000, True),
            (2_750_000, False),
        ]
        self.assertEqual(cc1101.events_to_pulses(edges), [350, -1050, 350])

    def test_cli_self_test(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = zsub.main(["self-test"])
        self.assertEqual(rc, 0)
        self.assertIn("PASSED", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
