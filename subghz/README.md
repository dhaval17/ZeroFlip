# ZeroFlip Sub-GHz (CC1101 / Ebyte E07-M1101D-SMA)

Sub-GHz spectrum scanner, calibrated RSSI meter, Flipper Zero `.sub` RAW
capture/inspector (with EV1527 / PT2262 24-bit OOK decoding), and bounded OOK
replay using an **Ebyte E07-M1101D-SMA** (TI **CC1101**) wired to SPI0 `CE1`
(`/dev/spidev0.1`), `GDO0` (`GPIO23`), and optional `GDO2` (`GPIO22`).
Coexists cleanly with the `nRF24L01+` on `CE0` (`/dev/spidev0.0`).

> **Transmit only on frequencies and devices you own or are allowed to test.**
> `tx-raw` requires explicit `--confirm-tx` (or menu confirmation), caps
> repeats at `1..100`, and defaults to `mid` power (~0 dBm). Screw on a
> **433 MHz SMA antenna** before transmitting.

## Hardware Note

Although the CC1101 IC covers `300–348`, `387–464`, and `779–928 MHz`, the
**Ebyte E07-M1101D-SMA** RF matching network is tuned for **433 MHz** (rated
**387–464 MHz**). This module enforces that band by default (`--out-of-band`
overrides for other silicon bands with reduced RF performance).

## Wiring (power the Pi off first)

![Ebyte E07-M1101D-SMA (CC1101) to Raspberry Pi Zero 2 W SPI0 CE1 wiring diagram](../docs/images/cc1101-pi-zero-2w-wiring.png)

| E07-M1101D-SMA pin | Pi physical pin | GPIO / Function | Notes |
| --- | --- | --- | --- |
| **1 — GND** | **Pin 25** | `GND` | Dedicated ground next to `CE1` |
| **2 — VCC** | **Pin 17** | `3V3` | **3.3 V ONLY — never 5 V** |
| **3 — GDO0** | **Pin 16** | `GPIO23` | Async serial RX/TX pulse data |
| **4 — CSN** | **Pin 26** | `GPIO7` (`CE1`) | SPI0 CS1 (`/dev/spidev0.1`) |
| **5 — SCK** | **Pin 23** | `GPIO11` (`SCLK`) | Shared SPI0 Clock |
| **6 — MOSI** | **Pin 19** | `GPIO10` (`MOSI`) | Shared SPI0 MOSI |
| **7 — MISO** (`GDO1`) | **Pin 21** | `GPIO9` (`MISO`) | Shared SPI0 MISO |
| **8 — GDO2** *(optional)* | **Pin 15** | `GPIO22` | Optional status / IRQ |

Follow the silkscreen labels printed on your PCB (some revisions add extra
`GND` pins 9/10).

## What It Supports

- **Chip probe & GPIO verification** (`status`): verifies `PARTNUM=0x00`,
  `VERSION=0x14`, `MARCSTATE`, `FREQ0` R/W loopback, `GDO0`/`GDO2` toggle
  tests via `IOCFG` (`0x2F`/`0x6F`), and `CLK_XOSC/192` oscillator activity.
- **Calibrated RSSI meter** (`rssi`): live dBm bar meter on any frequency
  (`AM650`, `AM270`, `FM238`, `FM476`), plus `--csv`.
- **Spectrum scanner** (`scan`, `scan-all`): sweeps `430–438 MHz` (default
  `100 kHz` step), the full E07 band (`--wide`, `387–464 MHz` @ `500 kHz`), or
  **all three CC1101 silicon bands** (`scan-all`: `300–348`, `387–464`, and
  `779–928 MHz`, with top-10 ranked peaks) using automatic low/high VCO core
  switching (`FSCAL2`), dynamic `CHANBW`, `--watch`, and `--csv`.
- **Flipper Zero `.sub` RAW capture & inspector** (`rx-raw`, `inspect`, `list`):
  uses **`libgpiod` v2 kernel edge timestamps** (`Edge.BOTH` on `GDO0`) with
  RSSI squelch gating, glitch filtering, `5 ms` burst splitting (matches
  EV1527 `~10.35 ms` sync gaps), multi-protocol decoding (**EV1527**, **PT2262**
  tri-state, **HT12E**, **Came-12/24**, **NiceFLO-12/24**), pulse-width
  histograms, ASCII waveforms (`--wave`), anomaly diff, numbered preview
  picker, clean RAW & Flipper `Protocol: Princeton` export, and rename/delete.
- **Discovery & RF monitoring** (`analyze`, `watch`):
  spur-suppressed **Frequency Analyzer** (auto-calibrates per-bin baseline so
  steady local spurs are ignored) and auto-squelch **Watch & Auto-Save** mode
  (`floor + margin_db`, auto-names `.sub` files with decoded protocol/code).
  `rx-raw` and `watch` support `AM650`, `AM270`, `FM238`, and `FM476`.
- **Bounded OOK replay** (`tx-raw`): replays a saved `.sub` file (or a single
  clean `--burst N`) by keying `GDO0` in async TX mode with hybrid sleep/spin
  microsecond timing (`--confirm-tx` required, `--repeats 1..100`, power
  `low`/`mid`/`high`/`max`).
- **Built-in signal composer** (`compose` / menu **12**): builds custom
  `ev1527`, `pt2262` (tri-state `0/1/F`), `ht12e`, `came12`/`24`,
  `nice12`/`24`, `bits-pwm`, `bits-ook`, `bits-manchester`, or `raw` timing
  signals, previews the ASCII waveform, saves Flipper RAW or `Protocol:
  Princeton` `.sub` files, and optionally transmits with `--confirm-tx`.

## Verified Hardware Results (Pi Zero 2 W Rev 1.0)

- **Probe & continuity:** `PARTNUM=0x00`, `VERSION=0x14`, `FREQ0` loopback
  PASS, `GDO0`/`GDO2` toggle PASS, `XTAL clock` healthy (`377` transitions /
  `30 ms`).
- **Spectrum scan:** after fixing `FSCAL2` VCO core switching below `420 MHz`,
  `387–464 MHz` median noise floor is **`-97.0 dBm`** (quiet channels
  **`-99.5 dBm`**).
- **Live doorbell capture & replay (CMT2150L, `26.2982 MHz` XTAL, `433.92 MHz`):**
  peaked at **`-14.0 dBm`**, captured cleanly to
  `captures/433920khz_20270101-195437.sub` (`1899` timings), decoded
  **`37/38` frames** identically as **EV1527/PT2262 `0x0FBA61`**
  (`addr=0x0FBA6`, `btn=0x1`, `TE=333–334 µs`), and **`tx-raw` replay rang the
  doorbell chime**.

## CLI & Tests

```bash
./zeroflip_subghz.py status
./zeroflip_subghz.py rssi --freq 433.92 --watch
./zeroflip_subghz.py scan --start 430 --stop 438 --step 100 --sweeps 5
./zeroflip_subghz.py scan --wide --sweeps 2
./zeroflip_subghz.py scan-all --sweeps 2
./zeroflip_subghz.py rx-raw --freq 433.92 --seconds 10 --squelch-dbm -75
./zeroflip_subghz.py inspect captures/433920khz_20270101-195437.sub --wave 1
./zeroflip_subghz.py analyze
./zeroflip_subghz.py watch
./zeroflip_subghz.py tx-raw captures/doorbell.sub --burst 1 --repeats 6 --power mid --confirm-tx
./zeroflip_subghz.py compose --protocol ev1527 --value 0x123456 --save captures/custom.sub
cd subghz && python3 -m unittest discover -s tests -v
```
