# ZeroFlip

A pocket multi-tool for radio, Bluetooth, RFID, NFC, infrared and hardware hacking,
built on a **Raspberry Pi Zero 2 W**. ZeroFlip aims to cover the features of the
Flipper Zero with off-the-shelf add-on modules, and to use more of what a full
Linux board can do.

> Status: early. The CLI launcher and five modules work — BadUSB, BadBLE,
> Infrared, Bluetooth and RFID. The rest are planned; see the feature map below
> for what exists and what does not.

## Running it

ZeroFlip is driven over SSH — no screen required. Connect to the Pi, go to this
repo, and start the launcher:

```bash
ssh pi@<your-pi>
cd ZeroFlip
./zeroflip.sh
```

The launcher needs root (for the USB gadget, GPIO, etc.), so it re-runs itself
under `sudo` automatically. It shows the ZeroFlip interface and a menu of
modules; type a module's number to open it, or `q` to quit.

Modules register themselves from `*/module.sh`, so each new feature folder adds
itself to the menu:

- [BadUSB](badusb/) — keystroke injection down a USB cable, the first module.
- [BadBLE](badble/) — the same job over Bluetooth, through a bridge board.
- [Infrared](ir/) — learn and replay remotes. Written, but nothing is soldered
  yet, so it has never met its hardware.
- [Bluetooth](bluetooth/) — listen to what is advertising nearby, with the Pi's
  own radio, the BadBLE board, or a board running sniffer firmware.
- [RFID](rfid/) — read 125 kHz EM4100 cards and fobs, and save them as Flipper
  files.
- [NFC](nfc/) — read and inspect 13.56 MHz NFC cards (HW-147C / Si512 over
  I2C), including MIFARE Classic dumps, NTAG pages, masked EMV metadata, and
  Flipper `.nfc` files.
- [U2F](u2f/) — software FIDO2 (CTAP2.0 passkeys, resident keys, ClientPIN
  Protocol 1) + U2F (CTAP1) dev security key over USB HID (learning/dev only —
  keys live on the SD card).
- [2.4 GHz](nrf24/) — 2.4 GHz spectrum scanner (`RPD`, 126 channels, live
  cumulative watch view), passive Enhanced ShockBurst (ESB) listener, bounded
  `tx` test, and optional ProMicro nRF52840 two-way ESB peer bridge.
- [Sub-GHz](subghz/) — CC1101 (`E07-M1101D-SMA`) Sub-GHz scanner (`387–464 MHz`
  with automatic VCO core switching), calibrated RSSI meter, Flipper Zero `.sub`
  RAW capture/inspector (`libgpiod` v2 timestamps + EV1527/PT2262 decode), and
  bounded OOK replay.

Each module's folder has a README of its own covering how it works and what it
cannot do.

## Feature map

### Achieved

Modules that ship and appear in the menu.

| Flipper Zero feature | ZeroFlip hardware | Linux / software route |
| --- | --- | --- |
| BadUSB (keystroke injection) | Micro-USB data port in gadget mode | `dwc2` + `libcomposite` HID gadget |
| BadBLE (keystroke injection over Bluetooth) | nRF52840 board (nice!nano) on the USB port in host mode | CircuitPython bridge + `adafruit_ble` HID |
| Infrared send and receive | IR receiver (TSOP38238) and IR LED with transistor driver | `gpio-ir` / `gpio-ir-tx` overlays, `ir-ctl` |
| Bluetooth LE advertising | Onboard radio, the nice!nano, or an nRF52840 board running nRF Sniffer firmware | raw HCI socket, or the sniffer's serial protocol |
| 125 kHz RFID: read and save EM4100 cards | RDM6300 module on the serial port | pyserial |
| NFC (13.56 MHz ISO 14443A, MIFARE Classic, NTAG, EMV) | HW-147C (`Si512`) module over I2C (`0x28`) | vendored pure-Python `si512` driver (`smbus2`) |
| U2F / FIDO2 security key (CTAP2.0 passkeys + CTAP1) | Micro-USB data port in gadget mode | `dwc2` + `libcomposite` FIDO HID (`0xF1D0`), canonical CBOR, `cryptography` |
| 2.4 GHz radio (spectrum scan, ESB listen & bounded TX test) | nRF24L01+ PA+LNA module on SPI0 (`GPIO25` CE) + optional ProMicro nRF52840 peer | `spidev`, `libgpiod` v2 (`RPD`, `EN_AA=0` RX, `EN_DPL=1` TX, `esb_bridge.ino`) |
| Sub-GHz radio (433 MHz scan, Flipper `.sub` RAW capture & bounded OOK replay) | Ebyte E07-M1101D-SMA (CC1101) on SPI0 `CE1` (`GPIO23` GDO0, `GPIO22` GDO2) | `spidev`, `libgpiod` v2 edge timestamps, pure-Python `cc1101` + `subfile` (EV1527/PT2262) |
| Following a Bluetooth LE connection | nRF52840 board running nRF Sniffer firmware | SLIP serial protocol; decodes `CONNECT_IND`, `SCAN_REQ`, channel/RSSI and unencrypted LL/L2CAP/ATT/SMP payloads |

Four caveats worth knowing before counting on any of it:

- **Infrared is written but has never met its hardware.** Nothing is soldered
  yet, so the overlays stay out of the boot config and no `/dev/lirc*` exists.
  The module is there; it has not been exercised against a real remote.
- **BadUSB and BadBLE cannot both be live.** The Pi has one usable USB port and
  its direction is a boot-time setting, so switching between them costs a
  reboot. Each module's menu offers the switch.
- **Only the sniffer board hears connections.** The Pi's own radio has no
  monitor mode, so it cannot follow traffic between other devices; a board
  running sniffer firmware can, showing connection parameters, channel hops,
  signal strength, scan requests, and unencrypted payloads. It listens on one
  advertising channel at a time (so a connection is often missed on a single
  try), and it cannot decrypt: once encryption starts, only packet sizes are
  left.
- **RFID reads one kind of card and writes none.** The RDM6300 hears EM4100
  only: not HID Prox, and not NFC, which is another radio altogether.

### What's left to do

| Flipper Zero feature | ZeroFlip hardware | Linux / software route |
| --- | --- | --- |
| 125 kHz RFID: other card types (HID Prox and others), writing, emulating | A 125 kHz front end that can also transmit, and T5577 cards to write to | custom driver |
| NFC: genuine PN532 boards, writing, emulation | PN532 (`0x24`) or HW-147C (`Si512`) write support | libnfc / `si512` |

Until the screen is fitted the menu runs over SSH or a console, which is how
everything above has been driven so far.

The parts each shipped module is built from are listed in
[Tools.md](Tools.md); the research and parts for the rest are in
[TODO.md](TODO.md).

## Goals

- One menu-driven app on the small screen, usable without a keyboard or network.
- Each feature is its own module, so the device works with only the parts you have fitted.
- Read and write Flipper Zero file formats (`.sub`, `.ir`, `.nfc`, `.rfid`, `.ibtn`) where
  practical, so captures can be moved between devices.
- Fast boot to the app on Raspberry Pi OS Lite.

## Roadmap

Researched plans and parts for the next modules are in [TODO.md](TODO.md).

The order has not held in practice: steps 2 and 3, and the reading half of
step 5, shipped while step 1's screen is still outstanding, which is why the
menu runs over SSH. The feature map above is what actually exists; this is the
intended sequence, not progress.

1. Base: OS image, display and buttons, menu framework, settings.
2. Infrared: learn, save and replay remotes.
3. GPIO tools and the USB gadget (BadUSB), plus BadBLE over a bridge board.
4. NFC with PN532.
5. 125 kHz RFID.
6. Sub-GHz with CC1101.
7. iButton and Wi-Fi tools.
8. Enclosure and battery.

## Legal

Transmit, clone and emulate only on bands and devices you own or are allowed to test.
Radio rules differ by country; you are responsible for staying within yours.

ZeroFlip is an independent project and is not affiliated with Flipper Devices Inc.

Raspberry Pi is a trademark of Raspberry Pi Ltd, who likewise neither endorse nor
are affiliated with this project.

## License

MIT. See [LICENSE](LICENSE).
