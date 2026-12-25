# ZeroFlip Infrared

Learn and replay infrared remotes, the way the Flipper Zero's IR app does. It
uses the Linux kernel's own IR support (`gpio-ir` to receive, `pwm-ir-tx` to
transmit, driven by `ir-ctl`), so no daemon and nothing to compile.

Signals are stored in Flipper Zero `.ir` files, so captures move between a
ZeroFlip and a real Flipper.

## Hardware

Cheap, and most of it is probably in a drawer already:

| Part | Role |
| --- | --- |
| TSOP38238 / TSOP1838 | 38 kHz receiver, 3 pins |
| 940 nm IR LED + NPN (2N2222/BC547) + 1 kΩ and ~68 Ω resistors | transmitter with real range |

Avoid the bare KY-005 transmitter modules: they drive the LED straight from a
GPIO pin at a few milliamps, so range is a few centimetres. The transistor lets
the LED pull real current.

**Wiring**

- **Receive:** TSOP `OUT` → GPIO17 (pin 11), `VCC` → 3V3 (pin 1), `GND` → pin 6.
- **Transmit:** GPIO18 (pin 12) → 1 kΩ → transistor base; emitter → GND;
  collector → IR LED → 68 Ω → 5V.

GPIO18 is PWM0, so `pwm-ir-tx` generates the 38 kHz carrier in hardware. The Pi
Zero 2 W has no analogue audio, so the PWM peripheral is free.

## Setup

**Infrared → Enable IR in boot config** adds the overlays under an `[all]`
section (with a backup) and offers to reboot — the same pattern as BadUSB's
gadget mode:

```
dtoverlay=gpio-ir,gpio_pin=17
dtoverlay=pwm-ir-tx,gpio_pin=18
```

After a reboot a `/dev/lirc*` device appears; **IR status** shows it.

## Using it

From the menu:

- **Browse / inspect a remote** — list a `.ir` file's signals and show one with
  its decoded protocol and raw timings. Needs no hardware.
- **Monitor signals live** — a scope view: every signal that arrives is
  decoded and drawn as a square wave as it happens, and **nothing is written to
  disk**. For when you want to know whether a remote is talking, and what it is
  saying, without starting a capture file. A held button collapses onto one line
  with a repeat count rather than scrolling away. Ctrl-C stops it.
- **Observe & save signals** — watch the air for a few seconds and save
  everything that comes in. Hold or tap buttons on a remote; each distinct
  signal is decoded and saved to a `.ir` file. A held button that repeats is
  saved once, and a signal already in the file is not duplicated.
- **Learn one named button** — the targeted version: press a single button once
  and save it under a name you choose.
- **Send a signal** — transmit one from a `.ir` file through the IR LED.

The reader splits the incoming stream into separate button presses on the long
idle gap between frames (over 12 ms by default; the gaps *within* a frame are at
most ~4.5 ms), decodes each, and keeps the distinct ones. A signal it cannot
name is kept as a **raw** capture so it still replays.

From a shell:

```bash
./zeroflip_ir.py list  remotes/demo.ir
./zeroflip_ir.py show  remotes/demo.ir NEC_Power
./zeroflip_ir.py monitor                                 # watch live, save nothing
./zeroflip_ir.py monitor --width 80                      # wider wave, resolves NEC
./zeroflip_ir.py read  sony-tv --duration 10             # observe & save (needs hardware)
./zeroflip_ir.py learn sony-tv Power                     # one button (needs hardware)
./zeroflip_ir.py send  remotes/demo.ir NEC_Power          # needs hardware
./zeroflip_ir.py send  remotes/demo.ir NEC_Power -n       # print, don't transmit
```

`read` and `learn` take a bare remote name and put it in `remotes/` with a
`.ir` suffix, so `sony-tv` writes `remotes/sony-tv.ir`. Give a path with a
slash in it to write somewhere else deliberately.

## Protocols

Decoded and encoded today — the pulse-distance and pulse-width families, which
cover most TVs, set-top boxes and audio gear:

| Protocol | Notes |
| --- | --- |
| NEC | the most common; 8-bit address + command, both inversion-checked |
| NEC extended | 16-bit address, no address inversion |
| Samsung32 | NEC-like, 4.5 ms header |
| Sony SIRC | 12-bit, and the 15- and 20-bit variants |

A capture whose protocol is not recognised is kept as a **raw** signal, so it
can still be replayed exactly even if ZeroFlip cannot name it.

**Not done yet:** the Manchester-coded protocols (RC5, RC6) and Kaseikyo. They
decode differently — a received RC5 frame has no leading mark, so the capture
needs special handling — and are left for a later pass rather than decoded
wrongly. `decode()` returns `None` for them, and a raw capture still works.

## Layout

```
ir/
  irproto.py       decode/encode (pure Python, testable)
  irfile.py        Flipper .ir read/write
  irscope.py       live-monitor rendering (pure Python, testable)
  zeroflip_ir.py   list / show / send / learn / monitor (wraps ir-ctl)
  module.sh        menu, and the boot-config enable action
  remotes/         .ir files (demo.ir ships; yours stay on the device)
  tests/           unit tests, no hardware needed
```

## Tests

```bash
cd ir && python3 -m unittest discover -s tests -v
```
