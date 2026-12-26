# ZeroFlip

A pocket multi-tool for radio, RFID, NFC, infrared and hardware hacking, built on a
**Raspberry Pi Zero 2 W**. ZeroFlip aims to cover the features of the Flipper Zero with
off-the-shelf add-on modules, and to use more of what a full Linux board can do.

> Status: early. The CLI launcher, the BadUSB, BadBLE and Infrared modules
> work; other modules are planned.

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
itself to the menu. The first module is [BadUSB](badusb/); [BadBLE](badble/)
does the same job over Bluetooth, through a bridge board.

## Feature map

| Flipper Zero feature | ZeroFlip hardware | Linux / software route |
| --- | --- | --- |
| Sub-GHz radio (300–928 MHz) | CC1101 module on SPI | spidev, custom driver |
| 125 kHz RFID (EM4100, HID Prox) | 125 kHz reader module (e.g. RDM6300 on UART), T5577 writer for cloning | pyserial / custom driver |
| NFC (13.56 MHz, ISO 14443 A/B, MIFARE, NTAG) | PN532 on I2C or SPI | libnfc |
| Infrared send and receive | IR receiver (TSOP38238) and IR LED with transistor driver | `gpio-ir` / `gpio-ir-tx` overlays, `ir-ctl` |
| iButton (1-Wire) | 1-Wire contact pads on a GPIO pin | `w1-gpio` overlay |
| GPIO, UART, SPI, I2C tools | Pi 40-pin header | libgpiod, spidev, i2c-dev |
| BadUSB (keystroke injection) | Micro-USB data port in gadget mode | `dwc2` + `libcomposite` HID gadget |
| BadBLE (keystroke injection over Bluetooth) | nRF52840 board (nice!nano) on the USB port in host mode | CircuitPython bridge + `adafruit_ble` HID |
| U2F / FIDO security key | Micro-USB data port in gadget mode | HID gadget with a FIDO stack |
| Bluetooth LE | Onboard radio | BlueZ |
| Wi-Fi (an add-on board on the Flipper) | Onboard 2.4 GHz radio | iw, wpa_supplicant |
| 128×64 screen with D-pad and back button | 1.3" SH1106 OLED HAT with joystick and keys | luma.oled, gpiod |
| Battery | LiPo with a charger/UPS board (e.g. PiSugar) | — |

The parts each module is built from are listed in [Tools.md](Tools.md).

## Goals

- One menu-driven app on the small screen, usable without a keyboard or network.
- Each feature is its own module, so the device works with only the parts you have fitted.
- Read and write Flipper Zero file formats (`.sub`, `.ir`, `.nfc`, `.rfid`, `.ibtn`) where
  practical, so captures can be moved between devices.
- Fast boot to the app on Raspberry Pi OS Lite.

## Roadmap

Researched plans and parts for the next modules are in [TODO.md](TODO.md).

1. Base: OS image, display and buttons, menu framework, settings.
2. Infrared: learn, save and replay remotes.
3. GPIO tools and the USB gadget (BadUSB), plus BadBLE over a bridge board.
4. NFC with PN532.
5. 125 kHz RFID.
6. Sub-GHz with CC1101.
7. iButton, Bluetooth LE, Wi-Fi tools.
8. Enclosure and battery.

## Legal

Transmit, clone and emulate only on bands and devices you own or are allowed to test.
Radio rules differ by country; you are responsible for staying within yours.

ZeroFlip is an independent project and is not affiliated with Flipper Devices Inc.

Raspberry Pi is a trademark of Raspberry Pi Ltd, who likewise neither endorse nor
are affiliated with this project.

## License

MIT. See [LICENSE](LICENSE).
