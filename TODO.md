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

- The built-in radio can scan **advertisements only**. The CYW43438 has no
  Bluetooth monitor mode, so it cannot sniff established connections.
- **Environment:** `hci0` present (UART, currently down); BlueZ 5.82;
  `python3-dbus` and `gi` available; stdlib `socket.AF_BLUETOOTH` / `BTPROTO_HCI`
  work — so raw HCI with no dependencies.
- **Build:** pure AD-structure parser + thin HCI socket reader, passive scan by
  default; then beacon/company-ID decoding, classic BR/EDR inquiry, RSSI tracking.
  GATT enumeration would need BlueZ rather than raw HCI.
- **Caveat:** Wi-Fi and Bluetooth share the chip and antenna, so scanning degrades
  any SSH session running over Wi-Fi.
- Worth adding regardless: `btmon -w` HCI capture to pcap — no extra hardware, and
  it gives decrypted, parsed traffic for connections the Pi is party to.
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

- Test the `windows` and `macos` BadUSB target profiles and adjust their `DELAY`
  values if needed.

## Not yet planned

NFC (PN532), 125 kHz RFID (RDM6300 + T5577 for cloning), Sub-GHz (CC1101),
iButton (1-Wire), OLED HAT + battery.
