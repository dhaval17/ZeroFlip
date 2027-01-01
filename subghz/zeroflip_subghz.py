#!/usr/bin/env python3
"""ZeroFlip Sub-GHz CLI for the CC1101 (Ebyte E07-M1101D-SMA) module.

Step 2 (passive/diagnostic):
    ./zeroflip_subghz.py status
    ./zeroflip_subghz.py rssi --freq 433.92 --watch
    ./zeroflip_subghz.py scan --start 430 --stop 438 --step 100 --sweeps 5
    ./zeroflip_subghz.py scan --wide --sweeps 3
    ./zeroflip_subghz.py self-test
"""

from __future__ import annotations

import argparse
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import cc1101     # noqa: E402
import protocols  # noqa: E402
import subfile    # noqa: E402

CAPTURES_DIR = os.path.join(HERE, "captures")


def _open_radio(args: argparse.Namespace, *, with_gpios: bool = True) -> cc1101.CC1101:
    gdo0 = args.gdo0_pin if with_gpios else None
    gdo2 = args.gdo2_pin if with_gpios else None
    transport = cc1101.SpiGpioTransport(
        bus=args.spi_bus,
        dev=args.spi_dev,
        max_speed_hz=args.spi_hz,
        gdo0_pin=gdo0,
        gdo2_pin=gdo2,
        gpio_chip=args.gpio_chip,
    )
    return cc1101.CC1101(
        transport,
        gdo0_pin=gdo0,
        gdo2_pin=gdo2,
        rssi_offset_db=args.rssi_offset,
    )


def _yn(val: bool | None) -> str:
    if val is None:
        return "SKIPPED"
    return "PASS" if val else "FAIL"


def cmd_status(args: argparse.Namespace) -> int:
    spidev_path = f"/dev/spidev{args.spi_bus}.{args.spi_dev}"
    if not os.path.exists(spidev_path):
        print(f"{spidev_path} not found. Enable SPI (dtparam=spi=on) and reboot.", file=sys.stderr)
        return 1
    try:
        with _open_radio(args, with_gpios=not args.no_gpio) as radio:
            res = radio.probe(test_gpios=not args.no_gpio)
    except Exception as exc:
        print(f"Failed to probe CC1101: {exc}", file=sys.stderr)
        return 1

    mname = cc1101.MARCSTATE_NAMES.get(res.marcstate, "UNKNOWN")
    print(f"  SPI device : {spidev_path} @ {args.spi_hz} Hz")
    print(f"  GDO0 / GDO2: GPIO{args.gdo0_pin} / GPIO{args.gdo2_pin} ({args.gpio_chip})")
    print(f"  STATUS     : 0x{res.status:02X}")
    print(f"  PARTNUM    : 0x{res.partnum:02X}  (expect 0x00)")
    print(f"  VERSION    : 0x{res.version:02X}  (expect 0x14 or 0x04)")
    print(f"  MARCSTATE  : 0x{res.marcstate:02X}  ({mname})")
    print(f"  Detected   : {'YES' if res.detected else 'NO'}")
    print(f"  Reset freq : {res.default_freq_hz / 1e6:.3f} MHz  (@ 26 MHz XTAL)")
    print(
        f"  FREQ0 test : wrote 0x{res.freq0_wrote:02X}, read 0x{res.freq0_read:02X} "
        f"({'OK' if res.freq0_test_ok else 'FAIL'})"
    )
    if not args.no_gpio:
        print(f"  GDO0 check : {_yn(res.gdo0_test_ok)}")
        print(f"  GDO2 check : {_yn(res.gdo2_test_ok)}")
        if res.crystal_toggles is not None:
            ok_clk = "OK" if res.crystal_toggles > 0 else "NO SIGNAL"
            print(f"  XTAL clock : {res.crystal_toggles} transitions / 30 ms ({ok_clk})")
    print()
    for name, val in res.registers.items():
        print(f"  {name:10s}: 0x{val:02X}")
    return 0 if res.detected else 1


def cmd_rssi(args: argparse.Namespace) -> int:
    freq_hz = args.freq * 1e6
    try:
        cc1101.validate_frequency_hz(freq_hz, allow_out_of_band=args.out_of_band)
        with _open_radio(args, with_gpios=False) as radio:
            probe = radio.probe(test_gpios=False)
            if not probe.detected:
                print("CC1101 not detected over SPI. Run `status` to diagnose.", file=sys.stderr)
                return 1
            radio.apply_preset(args.preset)
            actual_hz = radio.set_frequency_hz(freq_hz, allow_out_of_band=args.out_of_band)
            radio.enter_rx(settle_ms=args.dwell_ms)

            if args.csv:
                print("elapsed_s,freq_mhz,min_dbm,avg_dbm,max_dbm")
            else:
                print(
                    f"RSSI on {actual_hz / 1e6:.3f} MHz  preset={args.preset.upper()}  "
                    f"(passive RX; Ctrl-C to stop)"
                )

            t0 = time.monotonic()
            deadline = t0 + args.seconds if args.seconds > 0 else None
            global_peak = -999.0
            global_min = 999.0
            try:
                while True:
                    lo, avg, hi = radio.measure_rssi(
                        actual_hz,
                        samples=args.samples,
                        dwell_ms=0.0,
                        configure=False,
                    )
                    global_peak = max(global_peak, hi)
                    global_min = min(global_min, lo)
                    if args.csv:
                        print(
                            f"{time.monotonic() - t0:.3f},{actual_hz / 1e6:.3f},"
                            f"{lo:.1f},{avg:.1f},{hi:.1f}",
                            flush=True,
                        )
                    else:
                        line = cc1101.format_rssi_meter(
                            actual_hz / 1e6,
                            avg,
                            global_peak,
                            global_min,
                            width=args.width,
                        )
                        if args.watch and sys.stdout.isatty():
                            sys.stdout.write("\r" + line)
                            sys.stdout.flush()
                        else:
                            print(line, flush=True)
                    if not args.watch:
                        break
                    if deadline is not None and time.monotonic() >= deadline:
                        break
                    time.sleep(args.interval)
                if args.watch and sys.stdout.isatty() and not args.csv:
                    print()
            except KeyboardInterrupt:
                print("\nStopped.")
            finally:
                radio.idle()
    except Exception as exc:
        print(f"RSSI error: {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_scan(args: argparse.Namespace) -> int:
    start_mhz = 387.0 if args.wide else args.start
    stop_mhz = 464.0 if args.wide else args.stop
    step_khz = 500.0 if args.wide and args.step is None else (args.step if args.step is not None else 100.0)
    try:
        with _open_radio(args, with_gpios=False) as radio:
            probe = radio.probe(test_gpios=False)
            if not probe.detected:
                print("CC1101 not detected over SPI. Run `status` to diagnose.", file=sys.stderr)
                return 1

            if args.csv:
                bins = radio.scan_band(
                    start_mhz=start_mhz,
                    stop_mhz=stop_mhz,
                    step_khz=step_khz,
                    sweeps=args.sweeps,
                    dwell_ms=args.dwell_ms,
                    bw_khz=args.bw_khz,
                    allow_out_of_band=args.out_of_band,
                )
                print("freq_mhz,avg_dbm,peak_dbm,min_dbm,samples")
                for b in bins:
                    print(f"{b.freq_mhz:.3f},{b.avg_dbm:.1f},{b.peak_dbm:.1f},{b.min_dbm:.1f},{b.samples}")
                return 0

            rounds = 0
            total_sweeps = 0
            agg: list[cc1101.BandBin] | None = None
            try:
                while True:
                    cur = radio.scan_band(
                        start_mhz=start_mhz,
                        stop_mhz=stop_mhz,
                        step_khz=step_khz,
                        sweeps=args.sweeps,
                        dwell_ms=args.dwell_ms,
                        bw_khz=args.bw_khz,
                        allow_out_of_band=args.out_of_band,
                    )
                    rounds += 1
                    total_sweeps += args.sweeps
                    if agg is None:
                        agg = list(cur)
                    else:
                        new_agg = []
                        for prev, b in zip(agg, cur):
                            n = prev.samples + b.samples
                            avg = (prev.avg_dbm * prev.samples + b.avg_dbm * b.samples) / n
                            new_agg.append(
                                cc1101.BandBin(
                                    freq_mhz=b.freq_mhz,
                                    avg_dbm=avg,
                                    peak_dbm=max(prev.peak_dbm, b.peak_dbm),
                                    min_dbm=min(prev.min_dbm, b.min_dbm),
                                    last_dbm=b.last_dbm,
                                    samples=n,
                                )
                            )
                        agg = new_agg

                    if args.watch and sys.stdout.isatty():
                        sys.stdout.write("\033[H\033[J")
                    print(
                        cc1101.format_spectrum_chart(
                            agg,
                            width=args.width,
                            max_rows=args.max_rows,
                            round_num=rounds if args.watch else None,
                            total_sweeps=total_sweeps,
                        ),
                        flush=True,
                    )
                    if not args.watch:
                        break
                    if args.rounds and rounds >= args.rounds:
                        break
                    time.sleep(0.1)
            except KeyboardInterrupt:
                print("\nStopped.")
    except Exception as exc:
        print(f"Scan error: {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_rx_raw(args: argparse.Namespace) -> int:
    freq_hz = args.freq * 1e6
    try:
        cc1101.validate_frequency_hz(freq_hz, allow_out_of_band=args.out_of_band)
        squelch = None if args.no_squelch else args.squelch_dbm
        print(
            f"Listening for RAW OOK/ASK pulses on {args.freq:.3f} MHz "
            f"(preset={args.preset.upper()}, {args.seconds:.1f}s, "
            f"squelch={'OFF' if squelch is None else f'{squelch:.0f} dBm'})..."
        )
        print("Press your remote button now (Ctrl-C to stop early).", flush=True)
        with _open_radio(args, with_gpios=False) as radio:
            probe = radio.probe(test_gpios=False)
            if not probe.detected:
                print("CC1101 not detected over SPI. Run `status` to diagnose.", file=sys.stderr)
                return 1
            pulses, noise_dbm, peak_dbm = cc1101.capture_gdo0_raw(
                radio,
                freq_hz,
                preset=args.preset,
                duration_s=args.seconds,
                gpio_chip=args.gpio_chip,
                gdo0_pin=args.gdo0_pin,
                rssi_squelch_dbm=squelch,
                allow_out_of_band=args.out_of_band,
            )
    except KeyboardInterrupt:
        print("\nStopped.")
        return 130
    except Exception as exc:
        print(f"RX capture error: {exc}", file=sys.stderr)
        return 1

    print(f"RSSI: baseline {noise_dbm:.1f} dBm  •  peak {peak_dbm:.1f} dBm  •  raw edges: {len(pulses)}")
    cleaned = subfile.filter_glitches(pulses, min_us=args.glitch_us)
    bursts = subfile.split_bursts(cleaned, gap_us=args.gap_us, min_pulses=args.min_pulses)
    if not bursts:
        print("No valid bursts detected (try pressing closer, lowering --squelch-dbm, or --no-squelch).")
        return 0

    print(f"Detected {len(bursts)} burst(s) after {args.glitch_us} us glitch filter:")
    for line in subfile.format_consensus(bursts):
        print(line)
    for line in subfile.summarize_bursts(bursts):
        print(line)

    # Build a Flipper-compatible RAW_Data stream preserving clean silence gaps.
    raw_out: list[int] = []
    for idx, b in enumerate(bursts):
        if idx > 0:
            raw_out.append(-max(args.gap_us, 10_000))
        raw_out.extend(b)

    if args.save == "":
        return 0
    if args.save is None:
        os.makedirs(CAPTURES_DIR, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        out_path = os.path.join(CAPTURES_DIR, f"{int(round(args.freq * 1000))}khz_{stamp}.sub")
    else:
        out_path = args.save

    sf = subfile.SubFile(frequency_hz=int(round(freq_hz)), preset=args.preset.upper(), raw_data=raw_out)
    sf.save(out_path)
    print(f"Saved Flipper .sub file: {out_path} ({len(raw_out)} timings)")
    return 0


def cmd_inspect(args: argparse.Namespace) -> int:
    try:
        sf = subfile.load_sub_file(args.path)
    except Exception as exc:
        print(f"Could not read {args.path}: {exc}", file=sys.stderr)
        return 1
    print(f"  File      : {args.path}")
    print(f"  Filetype  : {sf.filetype} (v{sf.version})")
    print(f"  Frequency : {sf.frequency_hz / 1e6:.3f} MHz ({sf.frequency_hz} Hz)")
    print(f"  Preset    : {sf.preset} ({sf.short_preset})")
    print(f"  Timings   : {len(sf.raw_data)}")
    cleaned = subfile.filter_glitches(sf.raw_data, min_us=args.glitch_us)
    bursts = subfile.split_bursts(cleaned, gap_us=args.gap_us, min_pulses=args.min_pulses)
    print(f"  Bursts    : {len(bursts)}")
    print()
    for line in subfile.format_pulse_histogram(cleaned):
        print(line)
    print()
    for line in subfile.format_consensus(bursts):
        print(line)
    for line in subfile.format_anomalies(bursts):
        print(line)
    print()
    for line in subfile.summarize_bursts(bursts):
        print(line)

    if args.wave is not None:
        if not bursts:
            print("\n  No bursts available for waveform view.")
        elif not (1 <= args.wave <= len(bursts)):
            print(f"\n  --wave {args.wave} out of range (1..{len(bursts)}).", file=sys.stderr)
            return 2
        else:
            print()
            for line in subfile.format_waveform(bursts[args.wave - 1], burst_num=args.wave):
                print(line)

    if args.export_clean:
        out_path, count = subfile.export_clean_raw_sub(
            sf,
            args.export_clean,
            bursts,
            burst_index=args.export_burst,
            repeats=args.export_repeats,
        )
        print(f"\n  Exported clean RAW .sub: {out_path} ({count} frame(s))")

    if args.export_princeton:
        decs = [
            d for b in bursts
            if (d := protocols.decode_burst_primary(b)) is not None and d.protocol == "EV1527"
        ]
        if not decs:
            print("\n  No EV1527/Princeton frame found to export.", file=sys.stderr)
            return 1
        # Use consensus code & average TE.
        counts: dict[int, list[float]] = {}
        for d in decs:
            counts.setdefault(d.code, []).append(d.te_us)
        best_code, tes = max(counts.items(), key=lambda kv: len(kv[1]))
        avg_te = sum(tes) / len(tes)
        text = protocols.format_princeton_sub(
            sf.frequency_hz,
            sf.preset,
            best_code,
            avg_te,
        )
        os.makedirs(os.path.dirname(os.path.abspath(args.export_princeton)), exist_ok=True)
        with open(args.export_princeton, "w", encoding="utf-8") as fh:
            fh.write(text)
        print(
            f"\n  Exported Flipper Princeton .sub: {args.export_princeton} "
            f"(0x{best_code:06X}, TE={round(avg_te)} us)"
        )
    return 0


def cmd_tx_raw(args: argparse.Namespace) -> int:
    if not args.confirm_tx:
        print(
            "Refusing to transmit without --confirm-tx. "
            "Ensure a 433 MHz SMA antenna is attached and you own/are authorized to test the target device.",
            file=sys.stderr,
        )
        return 2
    try:
        sf = subfile.load_sub_file(args.path)
    except Exception as exc:
        print(f"Could not read {args.path}: {exc}", file=sys.stderr)
        return 1

    freq_hz = (args.freq * 1e6) if args.freq is not None else float(sf.frequency_hz)
    preset = (args.preset or sf.short_preset).upper()
    if preset not in ("AM650", "AM270"):
        print(f"Unsupported TX preset '{preset}' (only AM650/AM270 OOK supported).", file=sys.stderr)
        return 2

    pulses = sf.raw_data
    if args.burst is not None:
        cleaned = subfile.filter_glitches(sf.raw_data, min_us=args.glitch_us)
        bursts = subfile.split_bursts(cleaned, gap_us=args.gap_us, min_pulses=args.min_pulses)
        if not (1 <= args.burst <= len(bursts)):
            print(f"--burst {args.burst} out of range (file has {len(bursts)} burst(s)).", file=sys.stderr)
            return 2
        pulses = bursts[args.burst - 1]

    try:
        cc1101.validate_frequency_hz(freq_hz, allow_out_of_band=args.out_of_band)
        print(
            f"Transmitting {args.path} on {freq_hz / 1e6:.3f} MHz  "
            f"preset={preset}  power={args.power}  repeats={args.repeats}  "
            f"pulses={len(pulses)}"
            + (f"  (burst #{args.burst})" if args.burst is not None else "  (full file)")
        )
        with _open_radio(args, with_gpios=False) as radio:
            probe = radio.probe(test_gpios=False)
            if not probe.detected:
                print("CC1101 not detected over SPI. Run `status` to diagnose.", file=sys.stderr)
                return 1
            sent = cc1101.transmit_raw_ook(
                radio,
                freq_hz,
                pulses,
                preset=preset,
                power=args.power,
                repeats=args.repeats,
                repeat_gap_us=args.repeat_gap_us,
                gpio_chip=args.gpio_chip,
                gdo0_pin=args.gdo0_pin,
                allow_out_of_band=args.out_of_band,
            )
    except Exception as exc:
        print(f"TX error: {exc}", file=sys.stderr)
        return 1
    print(f"Done: sent {sent} pulse segments.")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    if not os.path.isdir(CAPTURES_DIR):
        print("No captures yet.")
        return 0
    files = sorted(f for f in os.listdir(CAPTURES_DIR) if f.endswith(".sub"))
    if not files:
        print("No .sub captures yet.")
        return 0
    for idx, f in enumerate(files, 1):
        p = os.path.join(CAPTURES_DIR, f)
        if args.plain:
            print(p)
        elif args.preview:
            info = subfile.preview_sub_file(p)
            print(f"  {idx:2d}) {f}  {info}")
        else:
            size = os.path.getsize(p)
            print(f"  {f}  ({size} bytes)")
    return 0


def _make_capture_filename(freq_mhz: float, bursts: list[list[int]]) -> str:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    base = f"{int(round(freq_mhz * 1000))}khz_{stamp}"
    counts: dict[str, int] = {}
    for b in bursts:
        d = protocols.decode_burst_primary(b)
        if d is not None:
            tag = f"{d.protocol}_{d.hex_str[2:]}"
            counts[tag] = counts.get(tag, 0) + 1
    if counts:
        top_tag = max(counts.items(), key=lambda kv: kv[1])[0]
        return f"{base}_{top_tag}.sub"
    return f"{base}.sub"


def cmd_scan_all(args: argparse.Namespace) -> int:
    try:
        with _open_radio(args, with_gpios=False) as radio:
            probe = radio.probe(test_gpios=False)
            if not probe.detected:
                print("CC1101 not detected over SPI. Run `status` to diagnose.", file=sys.stderr)
                return 1

            if args.csv:
                res = cc1101.scan_all_bands(
                    radio,
                    sweeps=args.sweeps,
                    dwell_ms=args.dwell_ms,
                    step_scale=args.step_scale,
                )
                print("band,freq_mhz,avg_dbm,peak_dbm,min_dbm,samples")
                for bname, _, bins in res:
                    for b in bins:
                        print(f"{bname},{b.freq_mhz:.3f},{b.avg_dbm:.1f},{b.peak_dbm:.1f},{b.min_dbm:.1f},{b.samples}")
                return 0

            rounds = 0
            total_sweeps = 0
            agg: list[tuple[str, str, list[cc1101.BandBin]]] | None = None
            try:
                while True:
                    cur = cc1101.scan_all_bands(
                        radio,
                        sweeps=args.sweeps,
                        dwell_ms=args.dwell_ms,
                        step_scale=args.step_scale,
                    )
                    rounds += 1
                    total_sweeps += args.sweeps
                    if agg is None:
                        agg = cur
                    else:
                        merged = []
                        for (bname, note, prev_bins), (_, _, cur_bins) in zip(agg, cur):
                            new_bins = []
                            for prev, b in zip(prev_bins, cur_bins):
                                n = prev.samples + b.samples
                                avg = (prev.avg_dbm * prev.samples + b.avg_dbm * b.samples) / n
                                new_bins.append(
                                    cc1101.BandBin(
                                        freq_mhz=b.freq_mhz,
                                        avg_dbm=avg,
                                        peak_dbm=max(prev.peak_dbm, b.peak_dbm),
                                        min_dbm=min(prev.min_dbm, b.min_dbm),
                                        last_dbm=b.last_dbm,
                                        samples=n,
                                    )
                                )
                            merged.append((bname, note, new_bins))
                        agg = merged

                    max_rows = args.max_rows if args.max_rows is not None else (5 if args.watch else 8)
                    top_n = args.top if args.top is not None else (5 if args.watch else 8)
                    if args.watch and sys.stdout.isatty():
                        sys.stdout.write("\033[H\033[J")
                    print(
                        cc1101.format_all_bands_report(
                            agg,
                            width=args.width,
                            max_rows_per_band=max_rows,
                            top_n=top_n,
                            round_num=rounds if args.watch else None,
                            total_sweeps=total_sweeps,
                        ),
                        flush=True,
                    )
                    if not args.watch:
                        break
                    if args.rounds and rounds >= args.rounds:
                        break
                    time.sleep(0.1)
            except KeyboardInterrupt:
                print("\nStopped.")
    except Exception as exc:
        print(f"Scan-all error: {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_analyzer(args: argparse.Namespace) -> int:
    start_mhz = 387.0 if args.wide else args.start
    stop_mhz = 464.0 if args.wide else args.stop
    step_khz = (500.0 if args.wide else 50.0) if args.step is None else args.step
    try:
        with _open_radio(args, with_gpios=False) as radio:
            probe = radio.probe(test_gpios=False)
            if not probe.detected:
                print("CC1101 not detected over SPI. Run `status` to diagnose.", file=sys.stderr)
                return 1

            print(
                f"Frequency Analyzer  {start_mhz:.2f}–{stop_mhz:.2f} MHz "
                f"(step {step_khz:.0f} kHz, +{args.margin_db:.0f} dB over baseline, "
                f"min {args.min_dbm:.0f} dBm). Ctrl-C to stop.",
                flush=True,
            )
            if args.csv:
                print("time,freq_mhz,peak_dbm,baseline_dbm,snr_db")

            def _on_base(cal_bins, baseline):
                if args.csv:
                    return
                suppressed = sum(1 for b in baseline if b >= args.min_dbm)
                med = sorted(baseline)[len(baseline) // 2]
                print(
                    f"Calibrated {len(cal_bins)} bins (median floor {med:.1f} dBm, "
                    f"{suppressed} steady spur bin(s) suppressed). Listening...",
                    flush=True,
                )

            def _on_hit(hit: cc1101.FreqHit):
                if args.csv:
                    print(
                        f"{hit.timestamp},{hit.freq_mhz:.3f},{hit.peak_dbm:.1f},"
                        f"{hit.baseline_dbm:.1f},{hit.snr_db:.1f}",
                        flush=True,
                    )
                else:
                    print(
                        f"  [{hit.timestamp}]  {hit.freq_mhz:7.3f} MHz   "
                        f"peak {hit.peak_dbm:6.1f} dBm   "
                        f"(floor {hit.baseline_dbm:6.1f}, +{hit.snr_db:4.1f} dB)",
                        flush=True,
                    )

            try:
                hits = cc1101.run_frequency_analyzer(
                    radio,
                    start_mhz=start_mhz,
                    stop_mhz=stop_mhz,
                    step_khz=step_khz,
                    baseline_sweeps=args.cal_sweeps,
                    margin_db=args.margin_db,
                    min_dbm=args.min_dbm,
                    dwell_ms=args.dwell_ms,
                    seconds=args.seconds,
                    use_baseline=not args.no_baseline,
                    allow_out_of_band=args.out_of_band,
                    on_baseline=_on_base,
                    on_hit=_on_hit,
                )
            except KeyboardInterrupt:
                print("\nStopped.")
                return 0
            if not args.csv:
                print(f"Done: {len(hits)} hit(s) detected.")
    except Exception as exc:
        print(f"Analyzer error: {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_watch(args: argparse.Namespace) -> int:
    freq_hz = args.freq * 1e6
    try:
        cc1101.validate_frequency_hz(freq_hz, allow_out_of_band=args.out_of_band)
        with _open_radio(args, with_gpios=False) as radio:
            probe = radio.probe(test_gpios=False)
            if not probe.detected:
                print("CC1101 not detected over SPI. Run `status` to diagnose.", file=sys.stderr)
                return 1

            os.makedirs(CAPTURES_DIR, exist_ok=True)
            saved_count = 0

            def _on_armed(noise_dbm: float, thresh_dbm: float):
                mode = "manual" if args.squelch_dbm is not None else f"auto +{args.margin_db:.0f} dB"
                print(
                    f"Watching {args.freq:.3f} MHz  preset={args.preset.upper()}  "
                    f"floor={noise_dbm:.1f} dBm  trigger={thresh_dbm:.1f} dBm ({mode}).  "
                    "Ctrl-C to stop.",
                    flush=True,
                )

            def _on_capture(pulses: list[int], noise_dbm: float, peak_dbm: float):
                nonlocal saved_count
                cleaned = subfile.filter_glitches(pulses, min_us=args.glitch_us)
                bursts = subfile.split_bursts(cleaned, gap_us=args.gap_us, min_pulses=args.min_pulses)
                if not bursts:
                    return
                saved_count += 1
                raw_out: list[int] = []
                for idx, b in enumerate(bursts):
                    if idx > 0:
                        raw_out.append(-max(args.gap_us, 10_000))
                    raw_out.extend(b)

                fname = _make_capture_filename(args.freq, bursts)
                out_path = os.path.join(CAPTURES_DIR, fname)
                if os.path.exists(out_path):
                    stem, ext = os.path.splitext(fname)
                    out_path = os.path.join(CAPTURES_DIR, f"{stem}_{saved_count}{ext}")
                sf = subfile.SubFile(
                    frequency_hz=int(round(freq_hz)),
                    preset=args.preset.upper(),
                    raw_data=raw_out,
                )
                sf.save(out_path)
                cons = subfile.format_consensus(bursts)
                summary = cons[1].strip() if len(cons) > 1 else "undecoded RAW"
                print(
                    f"\n  [{time.strftime('%H:%M:%S')}]  Capture #{saved_count}: "
                    f"peak {peak_dbm:.1f} dBm  •  {len(bursts)} burst(s)  •  {summary}\n"
                    f"    Saved: {out_path}",
                    flush=True,
                )

            try:
                cc1101.watch_gdo0_bursts(
                    radio,
                    freq_hz,
                    preset=args.preset,
                    margin_db=args.margin_db,
                    squelch_dbm=args.squelch_dbm,
                    idle_commit_s=args.idle_s,
                    seconds=args.seconds,
                    gpio_chip=args.gpio_chip,
                    gdo0_pin=args.gdo0_pin,
                    allow_out_of_band=args.out_of_band,
                    on_armed=_on_armed,
                    on_capture=_on_capture,
                )
            except KeyboardInterrupt:
                print("\nStopped.")
            print(f"Watch session ended: {saved_count} capture(s) saved.")
    except Exception as exc:
        print(f"Watch error: {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_compose(args: argparse.Namespace) -> int:
    if args.tx and not args.confirm_tx:
        print(
            "Refusing to transmit without --confirm-tx. "
            "Ensure a 433 MHz SMA antenna is attached and you own/are authorized to test the target device.",
            file=sys.stderr,
        )
        return 2

    freq_hz = args.freq * 1e6
    try:
        cc1101.validate_frequency_hz(freq_hz, allow_out_of_band=args.out_of_band)
        pulses, te_used, princ_code, label = protocols.encode_custom_signal(
            args.protocol,
            args.value,
            te_us=args.te,
            sync_low_us=args.sync_us,
        )
    except Exception as exc:
        print(f"Compose error: {exc}", file=sys.stderr)
        return 2

    print(
        f"  Composed  : {label}  ({len(pulses)} pulses, {args.freq:.3f} MHz, "
        f"preset={args.preset.upper()}" + (f", TE={te_used} us" if te_used else "") + ")"
    )
    print()
    # Show waveform using positive/negative timing preview (drop trailing long sync only for compact view).
    wave_src = pulses
    if len(wave_src) > 2 and wave_src[-1] < 0 and te_used and abs(wave_src[-1]) >= te_used * 6:
        wave_src = wave_src[:-1]
    for line in subfile.format_waveform(wave_src, burst_num=1):
        print(line)

    if args.save:
        sf = subfile.SubFile(
            frequency_hz=int(round(freq_hz)),
            preset=args.preset.upper(),
            raw_data=pulses,
        )
        out_path = sf.save(args.save)
        print(f"\n  Saved Flipper RAW .sub: {out_path} ({len(pulses)} timings)")

    if args.save_princeton:
        if princ_code is None or te_used is None:
            print(
                "\n  --save-princeton is only available for 24-bit ev1527/pt2262 signals.",
                file=sys.stderr,
            )
            return 2
        preset_name = subfile.PRESET_TO_FLIPPER.get(args.preset.upper(), args.preset)
        text = protocols.format_princeton_sub(int(round(freq_hz)), preset_name, princ_code, te_used)
        os.makedirs(os.path.dirname(os.path.abspath(args.save_princeton)), exist_ok=True)
        with open(args.save_princeton, "w", encoding="utf-8") as fh:
            fh.write(text)
        print(f"  Saved Flipper Princeton .sub: {args.save_princeton}")

    if args.tx:
        try:
            with _open_radio(args, with_gpios=False) as radio:
                probe = radio.probe(test_gpios=False)
                if not probe.detected:
                    print("CC1101 not detected over SPI. Run `status` to diagnose.", file=sys.stderr)
                    return 1
                sent = cc1101.transmit_raw_ook(
                    radio,
                    freq_hz,
                    pulses,
                    preset=args.preset,
                    power=args.power,
                    repeats=args.repeats,
                    repeat_gap_us=args.repeat_gap_us,
                    gpio_chip=args.gpio_chip,
                    gdo0_pin=args.gdo0_pin,
                    allow_out_of_band=args.out_of_band,
                )
        except Exception as exc:
            print(f"TX error: {exc}", file=sys.stderr)
            return 1
        print(f"\n  Transmitted: {sent} pulse segments ({args.repeats} repeat(s), power={args.power}).")
    return 0


def cmd_self_test(_: argparse.Namespace) -> int:
    # Pure offline checks — safe with no hardware connected.
    f2, f1, f0 = cc1101.freq_hz_to_regs(433_920_000)
    assert (f2, f1, f0) == (0x10, 0xB0, 0x71), f"unexpected 433.92 regs: {(f2, f1, f0)}"
    assert abs(cc1101.regs_to_freq_hz(0x1E, 0xC4, 0xEC) - 800_000_000) < 500
    assert cc1101.raw_to_rssi_dbm(0x00) == -74.0
    assert cc1101.raw_to_rssi_dbm(0xD8) == -94.0  # -40/2 - 74
    hi, bw = cc1101.select_chanbw(100.0)
    assert hi == 0xC0 and 100.0 <= bw <= 105.0, f"unexpected chanbw for 100 kHz: {hex(hi)} ({bw:.1f})"
    print("self-test PASSED (freq math, RSSI conversion, CHANBW selection)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="ZeroFlip Sub-GHz CLI (CC1101 / E07-M1101D-SMA)")
    p.add_argument("--spi-bus", type=int, default=cc1101.DEFAULT_SPI_BUS)
    p.add_argument("--spi-dev", type=int, default=cc1101.DEFAULT_SPI_DEV)
    p.add_argument("--spi-hz", type=int, default=cc1101.DEFAULT_SPI_HZ)
    p.add_argument("--gdo0-pin", type=int, default=cc1101.DEFAULT_GDO0_PIN)
    p.add_argument("--gdo2-pin", type=int, default=cc1101.DEFAULT_GDO2_PIN)
    p.add_argument("--gpio-chip", default=cc1101.DEFAULT_GPIO_CHIP)
    p.add_argument("--rssi-offset", type=float, default=cc1101.DEFAULT_RSSI_OFFSET_DB)

    sub = p.add_subparsers(dest="cmd", required=True)

    st = sub.add_parser("status", help="Probe CC1101, dump registers, and check GDO0/GDO2")
    st.add_argument("--no-gpio", action="store_true", help="Skip GDO0/GDO2 toggle tests")
    st.set_defaults(func=cmd_status)

    rs = sub.add_parser("rssi", help="Measure calibrated RSSI (dBm) on one frequency")
    rs.add_argument("--freq", type=float, default=433.92, help="Frequency in MHz (default 433.92)")
    rs.add_argument("--preset", default="AM650", choices=list(cc1101.PRESETS.keys()))
    rs.add_argument("--samples", type=int, default=8, help="RSSI reads averaged per update")
    rs.add_argument("--dwell-ms", type=float, default=2.0, help="Initial RX settle ms")
    rs.add_argument("--interval", type=float, default=0.1, help="Seconds between --watch updates")
    rs.add_argument("--seconds", type=float, default=0.0, help="Stop after N seconds (0=forever)")
    rs.add_argument("--width", type=int, default=38)
    rs.add_argument("--watch", action="store_true", help="Live continuously updating meter")
    rs.add_argument("--csv", action="store_true")
    rs.add_argument("--out-of-band", action="store_true", help="Allow freqs outside 387-464 MHz")
    rs.set_defaults(func=cmd_rssi)

    sc = sub.add_parser("scan", help="Sweep a Sub-GHz band and plot calibrated dBm")
    sc.add_argument("--start", type=float, default=430.0, help="Start MHz (default 430.0)")
    sc.add_argument("--stop", type=float, default=438.0, help="Stop MHz (default 438.0)")
    sc.add_argument("--step", type=float, default=None, help="Step kHz (default 100, or 500 with --wide)")
    sc.add_argument("--wide", action="store_true", help="Scan full E07 band 387-464 MHz @ 500 kHz")
    sc.add_argument("--bw-khz", type=float, default=None, help="Override RX filter BW in kHz")
    sc.add_argument("--sweeps", type=int, default=3, help="Sweeps per update (default 3)")
    sc.add_argument("--dwell-ms", type=float, default=2.0, help="Settle ms per frequency step")
    sc.add_argument("--width", type=int, default=36)
    sc.add_argument("--max-rows", type=int, default=36)
    sc.add_argument("--watch", action="store_true", help="Live cumulative watch view")
    sc.add_argument("--rounds", type=int, default=0, help="Stop --watch after N rounds (0=forever)")
    sc.add_argument("--csv", action="store_true")
    sc.add_argument("--out-of-band", action="store_true", help="Allow freqs outside 387-464 MHz")
    sc.set_defaults(func=cmd_scan)

    rx = sub.add_parser("rx-raw", help="Capture RAW OOK/ASK pulses on GDO0 and save a Flipper .sub file")
    rx.add_argument("--freq", type=float, default=433.92, help="Frequency in MHz (default 433.92)")
    rx.add_argument("--preset", default="AM650", choices=["AM650", "AM270", "FM238", "FM476"])
    rx.add_argument("--seconds", type=float, default=8.0, help="Capture window in seconds")
    rx.add_argument("--squelch-dbm", type=float, default=-75.0, help="Only record edges when RSSI >= dBm")
    rx.add_argument("--no-squelch", action="store_true", help="Disable RSSI squelch gating")
    rx.add_argument("--glitch-us", type=int, default=80, help="Filter glitches shorter than N us")
    rx.add_argument("--gap-us", type=int, default=5_000, help="Burst split silence gap in us (default 5000)")
    rx.add_argument("--min-pulses", type=int, default=20, help="Minimum pulses per burst")
    rx.add_argument("--save", default=None, help="Output .sub path (default: captures/<freq>_<ts>.sub; '' disables)")
    rx.add_argument("--out-of-band", action="store_true")
    rx.set_defaults(func=cmd_rx_raw)

    ins = sub.add_parser("inspect", help="Inspect a Flipper .sub RAW file (histogram, decoders, anomalies, waveform)")
    ins.add_argument("path")
    ins.add_argument("--glitch-us", type=int, default=60)
    ins.add_argument("--gap-us", type=int, default=5_000)
    ins.add_argument("--min-pulses", type=int, default=16)
    ins.add_argument("--wave", type=int, nargs="?", const=1, default=None, help="Show ASCII waveform for burst #N (default 1)")
    ins.add_argument("--export-clean", default=None, help="Write trimmed clean RAW .sub to path")
    ins.add_argument("--export-burst", type=int, default=None, help="Burst #N to export with --export-clean")
    ins.add_argument("--export-repeats", type=int, default=1, help="Repeat count for --export-clean")
    ins.add_argument("--export-princeton", default=None, help="Write Flipper Protocol: Princeton .sub to path")
    ins.set_defaults(func=cmd_inspect)

    tx = sub.add_parser("tx-raw", help="Replay a saved Flipper .sub OOK file (bounded, explicit --confirm-tx)")
    tx.add_argument("path")
    tx.add_argument("--freq", type=float, default=None, help="Override frequency in MHz (default: file header)")
    tx.add_argument("--preset", default=None, choices=["AM650", "AM270"], help="Override OOK preset")
    tx.add_argument("--power", default="mid", choices=list(cc1101.TX_POWER_OOK_433.keys()))
    tx.add_argument("--repeats", type=int, default=1, help=f"Number of repeats (1-{cc1101.MAX_TX_REPEATS}, default 1)")
    tx.add_argument("--repeat-gap-us", type=int, default=10_350, help="Silence gap between repeats (us)")
    tx.add_argument("--burst", type=int, default=None, help="Replay only burst #N (1-indexed) instead of full file")
    tx.add_argument("--glitch-us", type=int, default=60)
    tx.add_argument("--gap-us", type=int, default=5_000)
    tx.add_argument("--min-pulses", type=int, default=16)
    tx.add_argument("--confirm-tx", action="store_true", help="Required flag confirming antenna & authorization")
    tx.add_argument("--out-of-band", action="store_true")
    tx.set_defaults(func=cmd_tx_raw)

    ls = sub.add_parser("list", help="List saved .sub captures")
    ls.add_argument("--preview", action="store_true", help="Numbered list with decoded metadata previews")
    ls.add_argument("--plain", action="store_true", help="One absolute path per line (for menu scripts)")
    ls.set_defaults(func=cmd_list)

    sa = sub.add_parser("scan-all", help="Sweep ALL 3 CC1101 bands (300-348, 387-464, 779-928 MHz)")
    sa.add_argument("--sweeps", type=int, default=2, help="Sweeps per update (default 2)")
    sa.add_argument("--dwell-ms", type=float, default=1.5, help="Settle ms per step (default 1.5)")
    sa.add_argument("--step-scale", type=float, default=1.0, help="Step multiplier (0.5 = 2x finer, default 1.0)")
    sa.add_argument("--width", type=int, default=28)
    sa.add_argument("--max-rows", type=int, default=None, help="Max rows per band (default 5 watch / 8 one-shot)")
    sa.add_argument("--top", type=int, default=None, help="Top peaks across all bands (default 5 watch / 8 one-shot)")
    sa.add_argument("--watch", action="store_true", help="Live cumulative watch across all 3 bands")
    sa.add_argument("--rounds", type=int, default=0, help="Stop --watch after N rounds (0=forever)")
    sa.add_argument("--csv", action="store_true")
    sa.set_defaults(func=cmd_scan_all)

    az = sub.add_parser("analyze", help="Frequency Analyzer with automatic spur suppression")
    az.add_argument("--start", type=float, default=432.5, help="Start MHz (default 432.5)")
    az.add_argument("--stop", type=float, default=435.5, help="Stop MHz (default 435.5)")
    az.add_argument("--step", type=float, default=None, help="Step kHz (default 50, or 500 with --wide)")
    az.add_argument("--wide", action="store_true", help="Analyze full E07 band 387-464 MHz @ 500 kHz")
    az.add_argument("--cal-sweeps", type=int, default=3, help="Baseline calibration sweeps (default 3)")
    az.add_argument("--margin-db", type=float, default=15.0, help="Trigger dB above per-bin baseline (default 15)")
    az.add_argument("--min-dbm", type=float, default=-85.0, help="Minimum absolute peak dBm (default -85)")
    az.add_argument("--dwell-ms", type=float, default=1.5, help="Settle ms per step")
    az.add_argument("--seconds", type=float, default=0.0, help="Stop after N seconds (0=forever)")
    az.add_argument("--no-baseline", action="store_true", help="Disable spur baseline suppression")
    az.add_argument("--csv", action="store_true")
    az.add_argument("--out-of-band", action="store_true")
    az.set_defaults(func=cmd_analyzer)

    wa = sub.add_parser("watch", help="Auto-squelch listener that auto-saves each press to .sub")
    wa.add_argument("--freq", type=float, default=433.92, help="Frequency in MHz (default 433.92)")
    wa.add_argument("--preset", default="AM650", choices=["AM650", "AM270", "FM238", "FM476"])
    wa.add_argument("--margin-db", type=float, default=15.0, help="Auto-squelch dB above floor (default 15)")
    wa.add_argument("--squelch-dbm", type=float, default=None, help="Manual squelch dBm (overrides auto)")
    wa.add_argument("--idle-s", type=float, default=0.35, help="Quiet seconds to commit a capture (default 0.35)")
    wa.add_argument("--seconds", type=float, default=0.0, help="Stop after N seconds (0=forever)")
    wa.add_argument("--glitch-us", type=int, default=80)
    wa.add_argument("--gap-us", type=int, default=5_000)
    wa.add_argument("--min-pulses", type=int, default=20)
    wa.add_argument("--out-of-band", action="store_true")
    wa.set_defaults(func=cmd_watch)

    co = sub.add_parser("compose", help="Compose a custom OOK signal, preview waveform, save .sub, or send")
    co.add_argument("--protocol", required=True, choices=list(protocols.COMPOSER_PROTOCOLS))
    co.add_argument("--value", required=True, help="Hex code, 12-char PT2262 (0/1/F), binary bits, or signed us list")
    co.add_argument("--freq", type=float, default=433.92, help="Frequency in MHz (default 433.92)")
    co.add_argument("--preset", default="AM650", choices=["AM650", "AM270"])
    co.add_argument("--te", type=int, default=None, help="Base pulse element TE in us (protocol default if omitted)")
    co.add_argument("--sync-us", type=int, default=None, help="Trailing LOW sync gap in us")
    co.add_argument("--save", default=None, help="Save Flipper RAW .sub to path")
    co.add_argument("--save-princeton", default=None, help="Save Flipper Protocol: Princeton .sub (ev1527/pt2262)")
    co.add_argument("--tx", action="store_true", help="Transmit composed signal (requires --confirm-tx)")
    co.add_argument("--power", default="mid", choices=list(cc1101.TX_POWER_OOK_433.keys()))
    co.add_argument("--repeats", type=int, default=6, help=f"TX repeats (1-{cc1101.MAX_TX_REPEATS}, default 6)")
    co.add_argument("--repeat-gap-us", type=int, default=10_350, help="Gap between TX repeats (us)")
    co.add_argument("--confirm-tx", action="store_true", help="Required flag confirming antenna & authorization")
    co.add_argument("--out-of-band", action="store_true")
    co.set_defaults(func=cmd_compose)

    sf = sub.add_parser("self-test", help="Run offline sanity checks")
    sf.set_defaults(func=cmd_self_test)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
