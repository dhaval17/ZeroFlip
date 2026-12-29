#!/usr/bin/env python3
"""ZeroFlip 2.4 GHz CLI for the nRF24L01+ PA+LNA module (passive/diagnostic).

    ./zeroflip_nrf24.py status
    ./zeroflip_nrf24.py scan --sweeps 40
    ./zeroflip_nrf24.py scan --watch --sweeps 20
    ./zeroflip_nrf24.py listen --channel 76 --address E7:E7:E7:E7:E7 --rate 2m
    ./zeroflip_nrf24.py self-test
"""

from __future__ import annotations

import argparse
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import nrf24  # noqa: E402


def _open_radio(args: argparse.Namespace) -> nrf24.NRF24:
    transport = nrf24.SpiGpioTransport(
        bus=args.spi_bus,
        dev=args.spi_dev,
        max_speed_hz=args.spi_hz,
        ce_pin=args.ce_pin,
        gpio_chip=args.gpio_chip,
    )
    return nrf24.NRF24(transport)


def cmd_status(args: argparse.Namespace) -> int:
    spidev_path = f"/dev/spidev{args.spi_bus}.{args.spi_dev}"
    if not os.path.exists(spidev_path):
        print(f"{spidev_path} not found. Enable SPI (dtparam=spi=on) and reboot.", file=sys.stderr)
        return 1
    try:
        with _open_radio(args) as radio:
            res = radio.probe()
    except Exception as exc:
        print(f"Failed to probe nRF24L01+: {exc}", file=sys.stderr)
        return 1

    print(f"  SPI device : {spidev_path} @ {args.spi_hz} Hz")
    print(f"  CE pin     : GPIO{args.ce_pin} ({args.gpio_chip})")
    print(f"  STATUS     : 0x{res.status:02X}")
    print(f"  Detected   : {'YES' if res.detected else 'NO'}")
    if res.detected:
        print(f"  Variant    : {'nRF24L01+' if res.is_plus else 'nRF24L01 (non-plus)'}")
    print(
        f"  RF_CH test : wrote 0x{res.rf_ch_wrote:02X}, read 0x{res.rf_ch_read:02X} "
        f"({'OK' if res.rf_ch_test_ok else 'FAIL'})"
    )
    print()
    for name, val in res.registers.items():
        hex_str = " ".join(f"0x{b:02X}" for b in val)
        print(f"  {name:11s}: {hex_str}")
    return 0 if res.detected else 1


def cmd_scan(args: argparse.Namespace) -> int:
    try:
        with _open_radio(args) as radio:
            probe = radio.probe()
            if not probe.detected:
                print("nRF24L01+ not detected over SPI. Run `status` to diagnose.", file=sys.stderr)
                return 1
            if args.csv:
                hits = radio.scan_spectrum(sweeps=args.sweeps, dwell_us=args.dwell_us)
                print("channel,freq_mhz,hits,sweeps")
                for ch, count in enumerate(hits):
                    print(f"{ch},{2400 + ch},{count},{args.sweeps}")
                return 0

            bin_size = args.bin if args.bin is not None else (4 if args.watch else 2)
            rounds = 0
            total_sweeps = 0
            cumulative = [0] * nrf24.NUM_CHANNELS
            try:
                while True:
                    hits = radio.scan_spectrum(sweeps=args.sweeps, dwell_us=args.dwell_us)
                    rounds += 1
                    total_sweeps += args.sweeps
                    for i, count in enumerate(hits):
                        cumulative[i] += count
                    if args.watch:
                        if sys.stdout.isatty():
                            sys.stdout.write("\033[H\033[J")
                        print(
                            nrf24.format_spectrum_chart(
                                cumulative,
                                total_sweeps,
                                width=args.width,
                                recent_hits=hits,
                                bin_size=bin_size,
                                round_num=rounds,
                            ),
                            flush=True,
                        )
                        if args.rounds and rounds >= args.rounds:
                            break
                        time.sleep(0.1)
                    else:
                        print(
                            nrf24.format_spectrum_chart(
                                hits,
                                args.sweeps,
                                width=args.width,
                                bin_size=bin_size,
                            ),
                            flush=True,
                        )
                        break
            except KeyboardInterrupt:
                print("\nStopped.")
    except Exception as exc:
        print(f"Scan error: {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_listen(args: argparse.Namespace) -> int:
    try:
        addr = nrf24.parse_address(args.address)
    except nrf24.NRF24Error as exc:
        print(str(exc), file=sys.stderr)
        return 2

    try:
        with _open_radio(args) as radio:
            probe = radio.probe()
            if not probe.detected:
                print("nRF24L01+ not detected over SPI. Run `status` to diagnose.", file=sys.stderr)
                return 1
            radio.configure_rx(
                channel=args.channel,
                address=addr,
                data_rate=args.rate,
                payload_size=args.payload_size,
                dynamic=args.dynamic,
                crc=args.crc,
            )
            print(
                f"Listening passively on ch {args.channel} ({2400 + args.channel} MHz), "
                f"rate={args.rate}, addr={addr.hex(':').upper()}, "
                f"{'dynamic' if args.dynamic else f'{args.payload_size}B fixed'}, crc={args.crc}B "
                "(EN_AA=0, no TX). Ctrl-C to stop."
            )
            deadline = time.monotonic() + args.seconds if args.seconds > 0 else None
            count = 0
            try:
                while deadline is None or time.monotonic() < deadline:
                    pkt = radio.read_rx_packet(dynamic=args.dynamic, payload_size=args.payload_size)
                    if pkt is None:
                        time.sleep(0.005)
                        continue
                    pipe, payload = pkt
                    count += 1
                    ascii_view = "".join(chr(b) if 32 <= b < 127 else "." for b in payload)
                    print(
                        f"  {time.strftime('%H:%M:%S')}  p{pipe} ({len(payload):2d}B)  "
                        f"{payload.hex(' ')}  |{ascii_view}|",
                        flush=True,
                    )
            except KeyboardInterrupt:
                print("\nStopped.")
            finally:
                radio.power_down()
            print(f"\nCaptured {count} packet(s).")
    except Exception as exc:
        print(f"Listen error: {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_tx(args: argparse.Namespace) -> int:
    try:
        addr = nrf24.parse_address(args.address)
    except nrf24.NRF24Error as exc:
        print(str(exc), file=sys.stderr)
        return 2

    if args.count < 1 or args.count > 20:
        print("--count must be 1..20 (bounded test packets only).", file=sys.stderr)
        return 2
    if args.interval < 0.1:
        print("--interval must be >= 0.1 seconds.", file=sys.stderr)
        return 2

    if args.hex:
        try:
            payload = bytes.fromhex(args.hex.replace(":", "").replace(" ", ""))
        except ValueError as exc:
            print(f"Invalid --hex payload: {exc}", file=sys.stderr)
            return 2
    else:
        payload = args.message.encode("utf-8")

    if not 1 <= len(payload) <= 32:
        print(f"Payload must be 1..32 bytes (got {len(payload)}).", file=sys.stderr)
        return 2

    auto_ack = not args.no_ack
    try:
        with _open_radio(args) as radio:
            probe = radio.probe()
            if not probe.detected:
                print("nRF24L01+ not detected over SPI. Run `status` to diagnose.", file=sys.stderr)
                return 1
            print(
                f"Sending {args.count} ESB test packet(s) on ch {args.channel} "
                f"({2400 + args.channel} MHz), rate={args.rate}, power={args.power}, "
                f"addr={addr.hex(':').upper()}, len={len(payload)}B, "
                f"auto_ack={'on' if auto_ack else 'off'}."
            )
            print("Reminder: keep the SMA antenna screwed on and 10-100 uF cap fitted.\n")
            brownouts = 0
            acked = 0
            for idx in range(1, args.count + 1):
                res = radio.transmit(
                    payload,
                    channel=args.channel,
                    address=addr,
                    data_rate=args.rate,
                    power=args.power,
                    retries=args.retries,
                    crc=args.crc,
                    auto_ack=auto_ack,
                    dynamic=not args.fixed,
                )
                if res.brownout:
                    brownouts += 1
                    outcome = "BROWNOUT (CONFIG/RF_CH reset — check 3.3V & cap!)"
                elif res.acked:
                    acked += 1
                    outcome = "TX_DS (ACK received)" if auto_ack else "TX_DS (sent, no-ACK mode)"
                elif res.max_rt:
                    outcome = "MAX_RT (no peer ACK — expected without a 2nd receiver)"
                elif res.timed_out:
                    outcome = "TIMEOUT"
                else:
                    outcome = f"STATUS=0x{res.status:02X}"
                print(
                    f"  [{idx}/{args.count}] {outcome}  "
                    f"status=0x{res.status:02X} arc={res.retransmits} plos={res.lost_total}"
                )
                if idx < args.count:
                    time.sleep(args.interval)
            radio.power_down()
            print(
                f"\nDone: {acked}/{args.count} TX_DS, "
                f"{brownouts} brownout(s) detected."
            )
            return 1 if brownouts else 0
    except Exception as exc:
        print(f"TX error: {exc}", file=sys.stderr)
        return 1


def cmd_peer_test(args: argparse.Namespace) -> int:
    """Two-way ESB verification against the ProMicro nRF52840 USB bridge."""
    try:
        import serial  # optional dependency, only needed for peer-test
    except ImportError:
        print("pyserial not installed (sudo apt install python3-serial).", file=sys.stderr)
        return 1

    if not os.path.exists(args.port):
        print(f"ESB bridge port {args.port} not found.", file=sys.stderr)
        return 1
    try:
        addr = nrf24.parse_address(args.address)
    except nrf24.NRF24Error as exc:
        print(str(exc), file=sys.stderr)
        return 2

    def drain(ser, wait: float = 0.2) -> list[str]:
        time.sleep(wait)
        out: list[str] = []
        while ser.in_waiting:
            line = ser.readline().decode("utf-8", "replace").strip()
            if line:
                out.append(line)
        return out

    try:
        ser = serial.Serial(args.port, 115200, timeout=0.2)
    except Exception as exc:
        print(f"Cannot open {args.port}: {exc}", file=sys.stderr)
        return 1

    try:
        time.sleep(0.2)
        ser.reset_input_buffer()
        ser.write(b"PING\n")
        if not any("PONG" in l for l in drain(ser, 0.3)):
            print(f"No PONG from {args.port} — is esb_bridge.ino flashed?", file=sys.stderr)
            return 1
        ser.write(f"CH {args.channel}\nRATE {args.rate if args.rate != '250k' else '1m'}\nACK 1\n".encode())
        drain(ser, 0.2)

        with _open_radio(args) as radio:
            pr = radio.probe()
            if not pr.detected:
                print("nRF24L01+ not detected over SPI.", file=sys.stderr)
                return 1
            rate = args.rate if args.rate != "250k" else "1m"
            print(f"=== Direction 1: nRF24 TX ({args.power}) -> ProMicro RX + ACK (ch {args.channel}, {rate}) ===")
            ser.reset_input_buffer()
            msg = args.message.encode("utf-8")
            res = radio.transmit(
                msg,
                channel=args.channel,
                address=addr,
                data_rate=rate,
                power=args.power,
                retries=args.retries,
                auto_ack=True,
                dynamic=True,
            )
            rx_lines = drain(ser, 0.25)
            print(
                f"  nRF24: acked={res.acked} max_rt={res.max_rt} "
                f"arc={res.retransmits} status=0x{res.status:02X} brownout={res.brownout}"
            )
            for line in rx_lines:
                print(f"  ProMicro: {line}")

            print(f"\n=== Direction 2: ProMicro TX -> nRF24 RX (ch {args.channel}, {rate}) ===")
            radio.configure_rx(channel=args.channel, address=addr, data_rate=rate, dynamic=True, crc=2)
            time.sleep(0.02)
            ser.write(f"TX {args.message}\n".encode())
            deadline = time.monotonic() + 0.8
            got = None
            while time.monotonic() < deadline:
                pkt = radio.read_rx_packet(dynamic=True)
                if pkt is not None:
                    got = pkt
                    break
                time.sleep(0.002)
            print(f"  nRF24 received: {got}")
            for line in drain(ser, 0.1):
                print(f"  ProMicro: {line}")
            radio.power_down()

            ok = bool((res.acked or any(l.startswith("RX ") for l in rx_lines)) and got is not None and got[1] == msg and not res.brownout)
            print(f"\nTwo-way ESB test: {'PASSED' if ok else 'INCOMPLETE / FAILED'}")
            return 0 if ok else 1
    finally:
        ser.close()


def cmd_self_test(_args: argparse.Namespace) -> int:
    """In-memory register, spectrum-scan, and RX FIFO test (no hardware)."""
    class FakeTransport:
        def __init__(self) -> None:
            self.regs = {
                nrf24.REG_CONFIG: [0x08],
                nrf24.REG_EN_AA: [0x3F],
                nrf24.REG_EN_RXADDR: [0x03],
                nrf24.REG_SETUP_AW: [0x03],
                nrf24.REG_SETUP_RETR: [0x03],
                nrf24.REG_RF_CH: [0x02],
                nrf24.REG_RF_SETUP: [0x0F],
                nrf24.REG_STATUS: [0x0E],
                nrf24.REG_RPD: [0x00],
                nrf24.REG_RX_ADDR_P0: [0xE7] * 5,
                nrf24.REG_TX_ADDR: [0xE7] * 5,
                nrf24.REG_FIFO_STATUS: [0x11],
                nrf24.REG_DYNPD: [0x00],
                nrf24.REG_FEATURE: [0x00],
            }
            self.rx_queue: list[bytes] = [b"hello"]

        def xfer(self, data: list[int]) -> list[int]:
            cmd = data[0]
            st = 0x40 if self.rx_queue else 0x0E
            if cmd == nrf24.CMD_NOP:
                return [st]
            if cmd == nrf24.CMD_FLUSH_RX:
                self.rx_queue.clear()
                return [st]
            if cmd == nrf24.CMD_R_RX_PAYLOAD:
                pkt = self.rx_queue.pop(0) if self.rx_queue else b"\x00" * (len(data) - 1)
                return [st] + list(pkt.ljust(len(data) - 1, b"\x00")[: len(data) - 1])
            reg = cmd & 0x1F
            if (cmd & 0xE0) == nrf24.CMD_W_REGISTER:
                self.regs[reg] = list(data[1:])
                return [st]
            cur = self.regs.get(reg, [0x00])
            if reg == nrf24.REG_RPD:
                cur = [1 if self.regs[nrf24.REG_RF_CH][0] in (2, 26, 80) else 0]
            out = cur[: len(data) - 1]
            out += [0x00] * (len(data) - 1 - len(out))
            return [st] + out

        def set_ce(self, high: bool) -> None:
            pass

        def close(self) -> None:
            pass

    radio = nrf24.NRF24(FakeTransport(), sleep_fn=lambda _: None)
    probe = radio.probe()
    assert probe.detected and probe.is_plus and probe.rf_ch_test_ok
    hits = radio.scan_spectrum(sweeps=5, dwell_us=0)
    assert hits[2] == 5 and hits[26] == 5 and hits[80] == 5 and hits[10] == 0
    pkt = radio.read_rx_packet(payload_size=5)
    assert pkt == (0, b"hello")
    print("nRF24 self-test PASSED (probe, plus-detect, RPD scan, RX FIFO).")
    return 0


def _add_hw_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--spi-bus", type=int, default=nrf24.DEFAULT_SPI_BUS)
    p.add_argument("--spi-dev", type=int, default=nrf24.DEFAULT_SPI_DEV)
    p.add_argument("--spi-hz", type=int, default=nrf24.DEFAULT_SPI_HZ)
    p.add_argument("--ce-pin", type=int, default=nrf24.DEFAULT_CE_PIN)
    p.add_argument("--gpio-chip", default=nrf24.DEFAULT_GPIO_CHIP)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="ZeroFlip 2.4 GHz radio tool (nRF24L01+ PA+LNA, passive/diagnostic)."
    )
    subs = parser.add_subparsers(dest="command")

    st = subs.add_parser("status", help="probe SPI0 and dump nRF24L01+ registers")
    _add_hw_args(st)
    st.set_defaults(func=cmd_status)

    sc = subs.add_parser("scan", help="passive 2.4 GHz RPD spectrum scan (ch 0-125)")
    _add_hw_args(sc)
    sc.add_argument("-n", "--sweeps", type=int, default=20, help="sweeps per round (default 20)")
    sc.add_argument("--dwell-us", type=int, default=1000, help="RX dwell per channel in us (default 1000)")
    sc.add_argument("--width", type=int, default=36, help="ASCII bar width (default 36)")
    sc.add_argument("--bin", type=int, choices=(1, 2, 4), default=None,
                    help="MHz per row (default: 4 for --watch, 2 for one-shot)")
    sc.add_argument("--watch", action="store_true", help="live cumulative view until Ctrl-C")
    sc.add_argument("--rounds", type=int, default=0, help="stop after N rounds with --watch (0=forever)")
    sc.add_argument("--csv", action="store_true", help="emit CSV instead of ASCII chart")
    sc.set_defaults(func=cmd_scan)

    li = subs.add_parser("listen", help="passive ESB packet listener (auto-ACK off)")
    _add_hw_args(li)
    li.add_argument("-c", "--channel", type=int, default=76, help="RF channel 0..125 (default 76)")
    li.add_argument("-a", "--address", default="E7:E7:E7:E7:E7", help="3-5 byte hex address")
    li.add_argument("-r", "--rate", choices=("250k", "1m", "2m"), default="2m")
    li.add_argument("-p", "--payload-size", type=int, default=32, help="fixed payload size (1..32)")
    li.add_argument("--dynamic", action="store_true", help="use dynamic payload length (DPL)")
    li.add_argument("--crc", type=int, choices=(0, 1, 2), default=2, help="CRC bytes (0, 1, or 2)")
    li.add_argument("-s", "--seconds", type=float, default=0.0, help="stop after N seconds (0=forever)")
    li.set_defaults(func=cmd_listen)

    tx = subs.add_parser("tx", help="send bounded ESB test packet(s) (attach antenna & cap)")
    _add_hw_args(tx)
    tx.add_argument("-c", "--channel", type=int, default=76, help="RF channel 0..125 (default 76)")
    tx.add_argument("-a", "--address", default="E7:E7:E7:E7:E7", help="3-5 byte hex address")
    tx.add_argument("-r", "--rate", choices=("250k", "1m", "2m"), default="2m")
    tx.add_argument("-p", "--power", choices=("min", "low", "high", "max"), default="min",
                    help="TX power level (default: min = -18 dBm)")
    tx.add_argument("-m", "--message", default="ZeroFlip TX test", help="UTF-8 payload (1..32B)")
    tx.add_argument("--hex", default=None, help="hex payload instead of --message")
    tx.add_argument("-n", "--count", type=int, default=1, help="packets to send (1..20, default 1)")
    tx.add_argument("--interval", type=float, default=0.5, help="seconds between packets (>= 0.1)")
    tx.add_argument("--retries", type=int, default=3, help="auto-retransmit count 0..15 (default 3)")
    tx.add_argument("--crc", type=int, choices=(0, 1, 2), default=2, help="CRC bytes (0, 1, or 2)")
    tx.add_argument("--no-ack", action="store_true", help="disable auto-ACK (fire-and-forget)")
    tx.add_argument("--fixed", action="store_true", help="disable dynamic payload length (EN_DPL=0)")
    tx.set_defaults(func=cmd_tx)

    pt = subs.add_parser("peer-test", help="two-way ESB test vs ProMicro nRF52840 bridge")
    _add_hw_args(pt)
    pt.add_argument("--port", default="/dev/ttyACM0", help="ProMicro USB serial port")
    pt.add_argument("-c", "--channel", type=int, default=76, help="RF channel 0..125 (default 76)")
    pt.add_argument("-a", "--address", default="E7:E7:E7:E7:E7", help="5-byte hex address")
    pt.add_argument("-r", "--rate", choices=("1m", "2m"), default="2m")
    pt.add_argument("-p", "--power", choices=("min", "low", "high", "max"), default="min")
    pt.add_argument("-m", "--message", default="ZeroFlip ESB", help="test message (1..32B)")
    pt.add_argument("--retries", type=int, default=5)
    pt.set_defaults(func=cmd_peer_test)

    selftest = subs.add_parser("self-test", help="in-memory driver test (no hardware)")
    selftest.set_defaults(func=cmd_self_test)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 2
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
