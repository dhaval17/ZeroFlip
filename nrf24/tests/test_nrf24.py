"""Unit tests for the nRF24L01+ driver and CLI (no hardware required)."""

import contextlib
import io
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import nrf24                    # noqa: E402
import zeroflip_nrf24 as znrf   # noqa: E402


class FakeNRF24Transport:
    def __init__(self, *, is_plus=True, active_channels=(), packets=(), tx_status=0x2E, observe_tx=0x03):
        self.is_plus = is_plus
        self.active_channels = set(active_channels)
        self.rx_queue = list(packets)
        self.tx_payloads: list[bytes] = []
        self.tx_status = tx_status
        self.observe_tx = observe_tx
        self.ce_history: list[bool] = []
        self.closed = False
        self.regs = {
            nrf24.REG_CONFIG: [0x08],
            nrf24.REG_EN_AA: [0x3F],
            nrf24.REG_EN_RXADDR: [0x03],
            nrf24.REG_SETUP_AW: [0x03],
            nrf24.REG_SETUP_RETR: [0x03],
            nrf24.REG_RF_CH: [0x02],
            nrf24.REG_RF_SETUP: [0x0F if is_plus else 0x07],
            nrf24.REG_STATUS: [0x0E],
            nrf24.REG_RPD: [0x00],
            nrf24.REG_RX_ADDR_P0: [0xE7] * 5,
            nrf24.REG_TX_ADDR: [0xE7] * 5,
            nrf24.REG_FIFO_STATUS: [0x11],
            nrf24.REG_DYNPD: [0x00],
            nrf24.REG_FEATURE: [0x00],
        }

    def xfer(self, data: list[int]) -> list[int]:
        cmd = data[0]
        st = 0x40 if self.rx_queue else 0x0E
        if cmd == nrf24.CMD_W_TX_PAYLOAD:
            self.tx_payloads.append(bytes(data[1:]))
            self.regs[nrf24.REG_STATUS] = [self.tx_status]
            return [st]
        if cmd == nrf24.CMD_NOP:
            return [self.regs[nrf24.REG_STATUS][0] if self.tx_payloads else st]
        if cmd == nrf24.CMD_FLUSH_RX:
            self.rx_queue.clear()
            return [st]
        if cmd == nrf24.CMD_FLUSH_TX:
            return [st]
        if cmd == nrf24.CMD_R_RX_PL_WID:
            w = len(self.rx_queue[0]) if self.rx_queue else 0
            return [st, w]
        if cmd == nrf24.CMD_R_RX_PAYLOAD:
            pkt = self.rx_queue.pop(0) if self.rx_queue else b""
            padded = list(pkt.ljust(len(data) - 1, b"\x00")[: len(data) - 1])
            return [st] + padded
        reg = cmd & 0x1F
        if (cmd & 0xE0) == nrf24.CMD_W_REGISTER:
            vals = list(data[1:])
            if reg == nrf24.REG_RF_SETUP and not self.is_plus:
                vals = [vals[0] & ~nrf24.RF_DR_LOW]
            if reg != nrf24.REG_STATUS:
                self.regs[reg] = vals
            return [st]
        cur = self.regs.get(reg, [0x00])
        if reg == nrf24.REG_RPD:
            cur = [1 if self.regs[nrf24.REG_RF_CH][0] in self.active_channels else 0]
        if reg == nrf24.REG_OBSERVE_TX:
            cur = [self.observe_tx]
        out = cur[: len(data) - 1]
        out += [0x00] * (len(data) - 1 - len(out))
        return [st] + out

    def set_ce(self, high: bool) -> None:
        self.ce_history.append(high)

    def close(self) -> None:
        self.closed = True


class NRF24Tests(unittest.TestCase):

    def test_probe_detects_plus_and_restores_rf_ch(self):
        tr = FakeNRF24Transport(is_plus=True)
        with nrf24.NRF24(tr, sleep_fn=lambda _: None) as radio:
            res = radio.probe()
        self.assertTrue(res.detected)
        self.assertTrue(res.is_plus)
        self.assertTrue(res.rf_ch_test_ok)
        self.assertEqual(tr.regs[nrf24.REG_RF_CH], [0x02])
        self.assertTrue(tr.closed)

    def test_probe_detects_non_plus_variant(self):
        tr = FakeNRF24Transport(is_plus=False)
        radio = nrf24.NRF24(tr, sleep_fn=lambda _: None)
        res = radio.probe()
        self.assertTrue(res.detected)
        self.assertFalse(res.is_plus)

    def test_probe_handles_unconnected_0xff_bus(self):
        class DeadTransport:
            def xfer(self, data):
                return [0xFF] * len(data)
            def set_ce(self, high):
                pass
            def close(self):
                pass

        res = nrf24.NRF24(DeadTransport(), sleep_fn=lambda _: None).probe()
        self.assertFalse(res.detected)
        self.assertFalse(res.is_plus)

    def test_spectrum_scan_counts_hits_and_restores_regs(self):
        tr = FakeNRF24Transport(active_channels=(2, 26, 80))
        radio = nrf24.NRF24(tr, sleep_fn=lambda _: None)
        hits = radio.scan_spectrum(sweeps=10, dwell_us=0)
        self.assertEqual(len(hits), nrf24.NUM_CHANNELS)
        self.assertEqual(hits[2], 10)
        self.assertEqual(hits[26], 10)
        self.assertEqual(hits[80], 10)
        self.assertEqual(hits[50], 0)
        self.assertEqual(tr.regs[nrf24.REG_CONFIG], [0x08])
        self.assertEqual(tr.regs[nrf24.REG_EN_AA], [0x3F])
        self.assertEqual(tr.regs[nrf24.REG_RF_CH], [0x02])

    def test_format_spectrum_chart_includes_wifi_and_ble_markers(self):
        hits = [0] * nrf24.NUM_CHANNELS
        hits[2] = 10
        hits[37] = 5
        hits[80] = 8
        chart = nrf24.format_spectrum_chart(hits, sweeps=10, width=20)
        self.assertIn("BLE 37", chart)
        self.assertIn("BLE 39", chart)
        self.assertIn("WiFi ch 1", chart)
        self.assertIn("WiFi ch 6", chart)
        self.assertIn("WiFi ch 11", chart)
        self.assertIn("Peak: 10/10", chart)
        self.assertIn("Top active: 2402 MHz BLE 37 (10)", chart)

    def test_format_spectrum_chart_watch_cumulative_mode(self):
        cum = [0] * nrf24.NUM_CHANNELS
        cum[26] = 4
        cum[52] = 2
        recent = [0] * nrf24.NUM_CHANNELS
        recent[52] = 1
        chart = nrf24.format_spectrum_chart(cum, sweeps=20, width=20, recent_hits=recent, bin_size=4, round_num=2)
        self.assertIn("round 2", chart)
        self.assertIn("Total hits: 6", chart)
        self.assertIn("*  2/20", chart)
        self.assertIn("  4/20", chart)
        # 4-MHz bin mode produces 32 rows (2400..2524).
        data_rows = [line for line in chart.splitlines() if " MHz ch" in line]
        self.assertEqual(len(data_rows), 32)

    def test_configure_rx_disables_auto_ack_and_reverses_address(self):
        tr = FakeNRF24Transport(packets=[b"abc12"])
        radio = nrf24.NRF24(tr, sleep_fn=lambda _: None)
        radio.configure_rx(channel=76, address=bytes.fromhex("A1B2C3D4E5"), data_rate="250k", payload_size=5)
        self.assertEqual(tr.regs[nrf24.REG_EN_AA], [0x00])
        self.assertEqual(tr.regs[nrf24.REG_RF_CH], [76])
        self.assertEqual(tr.regs[nrf24.REG_RX_ADDR_P0], [0xE5, 0xD4, 0xC3, 0xB2, 0xA1])
        self.assertTrue(tr.regs[nrf24.REG_RF_SETUP][0] & nrf24.RF_DR_LOW)
        self.assertTrue(tr.regs[nrf24.REG_CONFIG][0] & (nrf24.CFG_PWR_UP | nrf24.CFG_PRIM_RX))
        self.assertTrue(tr.ce_history[-1])

    def test_read_rx_packet_fixed_and_dynamic(self):
        tr = FakeNRF24Transport(packets=[b"hi!"])
        radio = nrf24.NRF24(tr, sleep_fn=lambda _: None)
        self.assertEqual(radio.read_rx_packet(dynamic=True), (0, b"hi!"))
        self.assertIsNone(radio.read_rx_packet(dynamic=True))

    def test_parse_address_accepts_colons_and_rejects_bad_length(self):
        self.assertEqual(nrf24.parse_address("E7:E7:E7:E7:E7"), b"\xe7" * 5)
        self.assertEqual(nrf24.parse_address("0x112233"), b"\x11\x22\x33")
        with self.assertRaises(nrf24.NRF24Error):
            nrf24.parse_address("11:22")

    def test_transmit_acked_and_max_rt(self):
        tr = FakeNRF24Transport(tx_status=nrf24.ST_TX_DS | 0x0E, observe_tx=0x01)
        radio = nrf24.NRF24(tr, sleep_fn=lambda _: None)
        res = radio.transmit(b"ping", channel=76, power="min", retries=3)
        self.assertTrue(res.acked)
        self.assertFalse(res.max_rt)
        self.assertFalse(res.brownout)
        self.assertEqual(res.retransmits, 1)
        self.assertEqual(tr.tx_payloads, [b"ping"])
        self.assertEqual(tr.regs[nrf24.REG_RF_SETUP], [0x08])  # 2m + min (-18 dBm)
        self.assertEqual(tr.regs[nrf24.REG_RF_CH], [76])

        tr2 = FakeNRF24Transport(tx_status=nrf24.ST_MAX_RT | 0x0E, observe_tx=0x13)
        radio2 = nrf24.NRF24(tr2, sleep_fn=lambda _: None)
        res2 = radio2.transmit(b"ping", channel=76, power="max", retries=3)
        self.assertFalse(res2.acked)
        self.assertTrue(res2.max_rt)
        self.assertEqual(res2.lost_total, 1)
        self.assertEqual(res2.retransmits, 3)
        self.assertEqual(tr2.regs[nrf24.REG_RF_SETUP], [0x0E])  # 2m + max (0 dBm)

    def test_cli_self_test(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = znrf.main(["self-test"])
        self.assertEqual(rc, 0)
        self.assertIn("PASSED", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
