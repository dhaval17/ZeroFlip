# ZeroFlip NFC

Read and inspect 13.56 MHz ISO 14443A NFC cards, tags, and contactless EMV
metadata using the red **`HW-147C V0.0.1` (`Si512`)** module over I2C (or
SPI), powered by the pure-Python `si512` driver vendored from
[`hw147c-si512-rpi`](https://github.com/dhaval17/hw147c-si512-rpi).

## Why Standard PN532 Libraries Failed

The red `HW-147C V0.0.1` board is widely sold as a **"PN532 NFC V3"**, which
is why earlier attempts looking for `0x24` got no reply:

| | HW-147C (`Si512`) | Genuine NXP `PN532` |
| --- | --- | --- |
| I2C address | **`0x28`** | `0x24` |
| Register ID | `VersionReg (0x37) = 0x82` | Firmware command protocol |
| Quirk | Boots in passive target mode; needs `ControlReg = 0x10` (`Initiator`) | High-level commands |

`nfc/si512/` sets `ControlReg = 0x10` automatically.

## Hardware & Wiring (I2C — Recommended)

![A red HW-147C V0.0.1 (Si512) NFC module showing the 8-pin header labelled
RST, IRQ, GND, VCC, SS, MOSI, MISO, SCK, the 4-pin header labelled GND, VCC,
SCL, SDA, and DIP switch SW1 with mode table HSU 0 0, I2C 1 0, SPI 0 1](../docs/images/hw147c-si512.jpg)

Set DIP switch **`SW1`** on the HW-147C to **`1 = ON`**, **`2 = OFF`** (match
the silkscreened `I2C 1 0` table next to `SW1`), and use the 4-pin header
labelled `GND, VCC, SCL, SDA` (always match printed PCB labels and power from
**3.3 V**, never 5 V):

| HW-147C Pin | Raspberry Pi Pin | Function |
| --- | --- | --- |
| `VCC` | **Pin 1** (`3.3V`) | Power |
| `GND` | **Pin 6** (`GND`) | Ground |
| `SDA` | **Pin 3** (`GPIO 2 / SDA1`) | I2C Data |
| `SCL` | **Pin 5** (`GPIO 3 / SCL1`) | I2C Clock |

![HW-147C Si512 I2C wiring diagram: SW1 set to 1=ON 2=OFF, GND to pin 6, VCC to
pin 1 (3.3V), SCL to pin 5 (GPIO 3 / SCL1), SDA to pin 3 (GPIO 2 /
SDA1)](../docs/images/nfc-i2c-wiring.png)

*(The diagram is drawn against a Pi 3 B+ header; the 40-pin header pinout is
identical on the Pi Zero 2 W. No pin conflict with RFID on GPIO15 or Infrared
on GPIO17/18.)*

### Alternative: SPI Wiring

Set DIP switch **`SW1`** to **`1 = OFF`**, **`2 = ON`** (`SPI 0 1`) and use
the 8-pin header (`SCK, MISO, MOSI, SS, VCC, GND, IRQ, RST`). `IRQ` is not
needed for polling; `RST` is optional.

![HW-147C Si512 SPI wiring diagram: SW1 set to 1=OFF 2=ON, SCK to pin 23, MISO
to pin 21, MOSI to pin 19, SS to pin 24, VCC to pin 1 (3.3V), GND to pin 6,
optional RST to pin 22](../docs/images/nfc-spi-wiring.png)

*(SPI framing is unit-tested in `si512`; physical SPI wiring has not yet been
verified on hardware.)*

## Setup

1. **NFC → Enable I2C** (adds `dtparam=i2c_arm=on` to `config.txt` with a
   timestamped backup, then offers to reboot).
2. Install the I2C dependency:
   ```bash
   sudo apt install -y i2c-tools python3-smbus2
   ```
   *(Optional for SPI mode: `python3-spidev`.)*
3. Confirm the chip appears at **`0x28`**:
   ```bash
   i2cdetect -y 1
   ```
   If you see `0x24` instead, you have a genuine NXP PN532 and should use
   `libnfc` / `adafruit-circuitpython-pn532`.

## Using It

From the ZeroFlip menu (**NFC**), or directly:

```bash
./zeroflip_nfc.py info                         # hardware self-test
./zeroflip_nfc.py scan                         # live UID/ATQA/SAK scan
./zeroflip_nfc.py read --save badge            # save to cards/badge.nfc
./zeroflip_nfc.py dump-mifare --save lab-card  # dump all 16 sectors / 64 blocks
./zeroflip_nfc.py read-ntag                    # read NTAG21x / Ultralight pages 4..15
./zeroflip_nfc.py emv                          # masked PAN/Track 2 by default
./zeroflip_nfc.py emv --tlv                    # include redacted BER-TLV dump
./zeroflip_nfc.py list
./zeroflip_nfc.py show lab-card
```

Optional bus flags on hardware commands: `--mode i2c|spi`, `--bus N`,
`--address 0x28`, `--device 0`, `--gain 33|38|43|48`, `--wake-all`.

## Saved Cards & Privacy

- Saved cards go in `nfc/cards/` as Flipper Zero `.nfc` (Version 4) files.
  Git ignores both `*.nfc` and `nfc/cards/` because card dumps can contain
  keys or credentials.
- `emv` **masks PAN and redacts Track 2 / PAN tags by default**. Pass
  `--unmasked` only locally on your own cards.
- Contactless EMV cannot read CVV2/CVC2, PINs, or private keys.

## How It Works

| File | Does |
| --- | --- |
| [`si512/`](si512/) | Pure-Python Si512 I2C/SPI driver, ISO-DEP, BER-TLV, and EMV reader (vendored from `hw147c-si512-rpi`) |
| [`nfcfile.py`](nfcfile.py) | Reads and writes Flipper Zero `.nfc` (Version 4) files |
| [`zeroflip_nfc.py`](zeroflip_nfc.py) | CLI commands (`info`, `scan`, `read`, `dump-mifare`, `read-ntag`, `emv`, `list`, `show`) |
| [`module.sh`](module.sh) | Menu integration and one-time I2C enablement |

## Tests

```bash
cd nfc && python3 -m unittest discover -s tests -v
```

No hardware required.

## Authorized Use Only

Read and inspect only cards, fobs, and tags you own or have permission to test.
