# ZeroFlip 2.4 GHz (nRF24L01+ PA+LNA)

2.4 GHz spectrum scanner, Enhanced ShockBurst (ESB) packet listener, and
bounded ESB test transmitter using an **nRF24L01+ PA+LNA** transceiver wired
to SPI0 (`/dev/spidev0.0`) and `GPIO25` (`CE`). Works on both the **Raspberry
Pi 3 B+** and **Raspberry Pi Zero 2 W** (identical 40-pin J8 header).

> **Learning / diagnostic use only.** `listen` keeps `EN_AA=0` (never
> transmits), and `tx` sends bounded test packets (`--count 1..20`, default
> `--power min`). No jamming or continuous-carrier TX modes.

## Wiring (power the Pi off first)

![nRF24L01+ PA+LNA SPI0 wiring diagram](../docs/images/nrf24-spi-wiring.png)

| nRF24L01+ pin | Pi physical pin | GPIO / Function | Notes |
| --- | --- | --- | --- |
| **1 — GND** (square pad) | **Pin 20** (or 25) | `GND` | Cap `−` here |
| **2 — VCC** | **Pin 17** | `3V3` | **3.3 V ONLY — never 5 V** (cap `+` here) |
| **3 — CE** | **Pin 22** | `GPIO25` | Chip Enable |
| **4 — CSN** | **Pin 24** | `GPIO8` (`CE0`) | SPI0 CS0 (`/dev/spidev0.0`) |
| **5 — SCK** | **Pin 23** | `GPIO11` (`SCLK`) | SPI0 Clock |
| **6 — MOSI** | **Pin 19** | `GPIO10` (`MOSI`) | SPI0 MOSI |
| **7 — MISO** | **Pin 21** | `GPIO9` (`MISO`) | SPI0 MISO |
| **8 — IRQ** *(optional)* | **Pin 18** | `GPIO24` | Leave disconnected (polling mode) |

- **Decoupling capacitor:** A **10–100 µF** electrolytic capacitor across `#2 VCC (+)` and `#1 GND (−)` is strongly recommended for reliable power during RF bursts (optional for initial SPI checks and passive RX on a Pi 3 B+).
- **SMA antenna:** Always screw on the antenna before any future transmit tests.
- Leaves `GPIO2`/`3` (NFC I2C), `GPIO14`/`15` (RFID UART), and `GPIO17`/`18` (IR) free.

## What It Supports

- **Chip probe & register dump** (`status`): verifies SPI0 read/write via a non-destructive `RF_CH` loopback, checks `nRF24L01+` vs non-plus (`RF_DR_LOW` bit latch), and prints key registers.
- **2.4 GHz spectrum scanner** (`scan`): sweeps all 126 channels (`2400–2525 MHz`) using the hardware `RPD` (Received Power Detector, `>= -64 dBm`) with **Wi-Fi ch 1 / 6 / 11** and **BLE advertising ch 37 / 38 / 39** markers, plus `--watch` and `--csv` output.
- **Passive ESB packet listener** (`listen`): listens on a chosen channel, address, data rate (`250k` / `1m` / `2m`), CRC width, and fixed or dynamic payload size with `EN_AA=0`.
- **Bounded ESB test transmitter** (`tx`): sends 1–20 test packets (`EN_DPL=1` by default, `--fixed` opt-out, `--no-ack` option, power `min`/`low`/`high`/`max`), reports `TX_DS` / `MAX_RT` / `OBSERVE_TX` (`arc`, `plos`), and checks for 3.3 V rail brownouts after each burst.
- **ProMicro nRF52840 ESB peer** ([`esb_bridge/esb_bridge.ino`](esb_bridge/esb_bridge.ino)): optional USB-serial bridge firmware (`115200` baud) using `NRF_RADIO` + SoftDevice S140 v6.1.1 to test real two-way ESB TX/RX and auto-ACKs against the nRF24L01+ PA+LNA.
- **GPIO backend**: uses `libgpiod` v2 (`gpiod >= 2.0`), with fallbacks for `libgpiod` v1 and `RPi.GPIO`.

## Verified Hardware Results (Pi 3 B+ Rev 1.3)

- **Spectrum scan (`RPD >= -64 dBm`):** captured BLE advertising on `2402` (`BLE 37`), `2426` (`BLE 38`), and `2480 MHz` (`BLE 39`), plus Wi-Fi ch 11 (`2444–2463 MHz`); `2484–2525 MHz` silent.
- **TX power / capacitor test (100 µF across `VCC`/`GND`):** `0 brownout(s) detected` across `min` and `max` PA+LNA power levels.
- **Two-way ESB link (`nRF24L01+ PA+LNA` ↔ `ProMicro nRF52840` on ch 76, `2m`):**
  - `ProMicro TX → nRF24 RX`: `'FromNRF52840'` and `'Ping2'` received verbatim.
  - `nRF24 TX (EN_DPL=1) → ProMicro RX`: `rx=6`, `crc_err` unchanged (`0` new errors), `ack_tx=6`, and **`TX_DS (ACK received)`** confirmed on the nRF24L01+.

## What It Does Not Do

- **No continuous analog RSSI values:** the nRF24L01+ only reports a 1-bit carrier-detect flag (`RPD`, roughly `>= -64 dBm`), so activity is measured as *hit percentage across N sweeps*.
- **No Wi-Fi or Bluetooth packet decoding:** it sees raw RF energy from Wi-Fi/BLE/microwave ovens, not protocol frames (use [`bluetooth/`](../bluetooth/) for BLE).
- **No transmit / jamming features.**

## CLI & Tests

```bash
./zeroflip_nrf24.py status
./zeroflip_nrf24.py scan --sweeps 40
./zeroflip_nrf24.py scan --watch --sweeps 20
./zeroflip_nrf24.py scan --sweeps 30 --csv > sweep.csv
./zeroflip_nrf24.py listen --channel 76 --address E7:E7:E7:E7:E7 --rate 2m
./zeroflip_nrf24.py tx --channel 76 --power min --count 3 --message "HelloNRF52"
./zeroflip_nrf24.py tx --channel 76 --power min --no-ack --count 1
./zeroflip_nrf24.py peer-test --port /dev/ttyACM0 --channel 76 --power min
./zeroflip_nrf24.py self-test
cd nrf24 && python3 -m unittest discover -s tests -v
```
