# ZeroFlip TODO

Modules that are researched but not built. Each entry records what we already
settled on, so the work does not have to be redone.

## Infrared — next up

Ready to start; nothing to install.

- **Already on the Pi:** `ir-ctl`, plus overlays `gpio-ir.dtbo`, `gpio-ir-tx.dtbo`,
  `pwm-ir-tx.dtbo`. `lircd` is not needed — rc-core + `ir-ctl` is the modern path.
- **Hardware:** TSOP38238/TSOP1838 receiver; 940 nm IR LED + NPN
  (2N2222/BC547) + 1 kΩ base and ~68 Ω LED resistors. Avoid bare KY-005
  transmitters — GPIO-driven, only a few cm of range.
- **Wiring:** RX — TSOP `OUT` → GPIO17 (pin 11), `VCC` → 3V3 (pin 1), `GND` → pin 6.
  TX — GPIO18 (pin 12) → 1 kΩ → NPN base, emitter → GND, collector → IR LED → 68 Ω → 5V.
  GPIO18 is PWM0, so `pwm-ir-tx` can generate the 38 kHz carrier in hardware; the
  Pi Zero 2 W has no analogue audio, so the PWM peripheral is free.
- **Enable:** `dtoverlay=gpio-ir,gpio_pin=17` and `dtoverlay=pwm-ir-tx,gpio_pin=18`
  under `[all]`, then reboot — same menu pattern as BadUSB's gadget mode.
- **Build:** `irproto.py` pure decode/encode (NEC, NEC-ext, RC5, RC6, Sony SIRC
  12/15/20, Samsung, Kaseikyo) + `irfile.py` for Flipper `.ir` files (raw and
  parsed) + `zeroflip_ir.py` wrapping `ir-ctl` + `module.sh`. Stage 1 (decoder and
  file format, with tests) needs no hardware.

## Bluetooth scanner

**Shipped** — see [`bluetooth/`](bluetooth/README.md). Built as planned: a pure
AD-structure parser and a thin raw-HCI reader, passive by default, with
beacon and company-id decoding, RSSI tracking, and `btmon -w` capture to pcap.
No dependencies. Confirmed against the air on the Pi.

Still to do, in rough order of value:

- **Classic BR/EDR inquiry.** A different HCI command set (Inquiry, Extended
  Inquiry Response) and a different set of devices — LE scanning will never
  show a classic-only headset.
- **GATT enumeration.** Connect to a device and list its services and
  characteristics. Needs BlueZ over D-Bus rather than raw HCI, so it is a
  second way of talking to the radio rather than more of the same.
- **Saving scans.** Nothing is written down; a scan exists only on screen.
  Worth a file format, but see the privacy note in the module README first.
- **More company ids and service UUIDs.** The tables name what turns up in a
  room; the full lists are thousands long and change constantly, so growing
  them is a judgement about what is worth recognising, not a data import.

- The built-in radio can scan **advertisements only**. The CYW43438 has no
  Bluetooth monitor mode, so it cannot sniff established connections. This is
  the reason for the sniffer hardware below.
- **Caveat:** Wi-Fi and Bluetooth share the chip and antenna, so scanning degrades
  any SSH session running over Wi-Fi.
- **External sniffer**, for real packet capture — run it from a laptop, not the Pi,
  whose only USB data port is in peripheral mode for BadUSB:
  - Official Nordic **nRF52840 Dongle**. Flashes nRF Sniffer over USB, no J-Link.
  - The EBYTE E104-BT5032U is nRF52**832** (no Coded PHY) and needs a J-Link to reflash.
  - Ubertooth One only if Classic BR/EDR is needed.
  - TI CC1352/CC2652 + Sniffle is the strongest.

## Security key (FIDO U2F)

Deferred — the largest software item.

- **Caveat:** keys would live on the SD card, not in a secure element, so this is a
  learning/development authenticator, not something to protect real accounts with.
- Pi has `cryptography` 43.0.0. The gadget gains a second HID function (`hid.usb1`)
  using the FIDO usage page (`0xF1D0`/`0x01`) with 64-byte reports.
- **Work:** CTAPHID framing (INIT/PING/MSG/ERROR/KEEPALIVE), then U2F APDUs
  (VERSION/REGISTER/AUTHENTICATE), P-256 keys and stateless key handles.
- **Open decision:** user presence — approve in the CLI (works headless today) vs a
  GPIO button (better, needs the OLED HAT).

## Smaller items

- Test the `windows` BadUSB target profile and adjust its `DELAY` values if needed.

## Not yet planned

NFC (PN532), 125 kHz RFID (RDM6300 + T5577 for cloning), Sub-GHz (CC1101),
iButton (1-Wire), OLED HAT + battery.
