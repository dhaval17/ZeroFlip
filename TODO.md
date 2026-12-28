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
- **Sniffer firmware on the nice!nano** — **shipped for advertising**, see
  [`bluetooth/`](bluetooth/README.md). Nordic's nRF Sniffer flashes over USB
  with no J-Link and turns the board into a bare receiver; ZeroFlip reads it as
  a third radio. It needs no laptop: the Pi's USB port in host mode drives it,
  the same way it drives the bridge.
  - **Following a connection shipped too.** `REQ_FOLLOW` locks the board onto
    one device and the data-channel packets are decoded down to link-layer
    control, L2CAP, attributes and pairing.
  - **Unresolved: which way each packet went.** The protocol description puts
    the direction in bit 1 of a data packet's flags. On this firmware that bit
    was set on every packet captured, keep-alives from both ends included, so
    it cannot be the direction as described. ZeroFlip reads the bit and
    reports nothing from it. Worth settling against a capture where both ends
    are known, or against Wireshark's view of the same traffic.
  - **Also unresolved: the connect event.** `EVENT_CONNECT` (id 0x05) never
    arrives; the `CONNECT_IND` advertising packet is what ZeroFlip treats as
    the start of a connection, which works but means a connection is missed
    when that one packet is.
  - **Still to do: decrypting.** Once a connection turns encryption on, only
    sizes and directions remain. The firmware takes a key with
    `SET_TEMPORARY_KEY` (id 0x0C) for legacy pairing; ZeroFlip never sends
    one, so nothing is decrypted. Worth having for testing your own devices.
  - **Still to do: writing captures to a pcap**, so Wireshark can dissect
    what ZeroFlip only summarises. The frames already arrive in the shape
    Wireshark's `nordic_ble` dissector expects, plus a board-id byte.
  - **Still to do: extended advertising.** `ADV_EXT_IND` puts its payload
    somewhere else; ZeroFlip skips those rather than decoding them wrongly.
  - **The catch:** the firmware replaces CircuitPython, so that board is not
    BadBLE's keyboard until it is flashed back. A second board, or the dongle
    below, avoids the swap.
- **Dedicated sniffers**, if a reflashed nice!nano is not enough:
  - Official Nordic **nRF52840 Dongle**. Same firmware, better aerial, and it
    leaves the nice!nano free to be a keyboard.
  - The EBYTE E104-BT5032U is nRF52**832** (no Coded PHY) and needs a J-Link to reflash.
  - Ubertooth One only if Classic BR/EDR is needed.
  - TI CC1352/CC2652 + Sniffle is the strongest.

## 125 kHz RFID

**Reading shipped** — see [`rfid/`](rfid/README.md). An RDM6300 on the serial
port, with Bluetooth left on. Confirmed with a real card.

Still to do:

- **Writing cards.** An EM4100 card cannot be rewritten; copies go on a
  **T5577**, which can be set to behave like one. The RDM6300 has no way to
  write, so this needs a second module that transmits. Not chosen yet.
- **Other card types and emulation.** HID Prox and Indala need the raw signal,
  which the RDM6300 does not give out: it decodes EM4100 itself and stays
  silent for the rest.
- **Try a saved file on a real Flipper.** The format follows Flipper's
  documentation, but no file has made the trip.
- **Deleting and renaming saved cards** from the menu.

## NFC (PN532) — started, no answer from the chip yet

One evening with a red "PN532 V3" board, over I2C and then UART. It never gave a
valid reply, and it was **not shown to be faulty**: the contact on its pins kept
dropping out, which spoiled most of the tests. No code was kept.

- **Solder the header first**, and prove the wires before blaming the chip. The
  first attempts were made with wires pushed into bare holes and mean nothing.
- **Mode switches** (1 = ON): UART `0 0`, I2C `1 0`, SPI `0 1`. Change them with
  the power off.
- **I2C** is the simplest to check: `i2cdetect -y 1` should show `0x24`.
- **UART** is 115200 baud on the pins marked SDA (its TXD) and SCL (its RXD).
  The RFID reader has that port now, so NFC should use I2C or SPI.
- **SPI** has not had a fair test: it was only tried before the header was
  soldered.
- **First question to ask it:** GetFirmwareVersion, `00 00 FF 02 FE D4 02 2A 00`.
  Over UART it needs waking first, with `55 55` and some zeros, then a
  SAMConfiguration command.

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

Sub-GHz (CC1101), iButton (1-Wire), OLED HAT + battery.
