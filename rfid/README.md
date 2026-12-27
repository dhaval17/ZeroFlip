# ZeroFlip RFID

Read 125 kHz EM4100 cards and fobs with an RDM6300 module, and keep them as
Flipper Zero `.rfid` files.

## What it reads, and what it does not

**EM4100 cards.** Also sold as EM4102 and TK4100: the plain white cards and
coin-shaped fobs used on a great many doors, gates and lockers. Each holds a
five-byte number and nothing else, and sends it to any reader that powers it
up.

**Not other 125 kHz cards.** HID Prox, Indala and the rest use the same
frequency but a different signal, and the RDM6300 stays silent for them.

**Not NFC.** Bank cards, phones, most transit cards and anything MIFARE work at
13.56 MHz. That is a different radio, and a separate module still to come — see
[`TODO.md`](../TODO.md).

**Reading only.** The RDM6300 cannot write a card or pretend to be one.

## Hardware

| Part | Role |
| --- | --- |
| RDM6300 (also sold as RDM630) with its coil | Powers the card, reads it, and sends the number over a serial line |
| 125 kHz EM4100 card or fob | Something to read; readers are often sold without one |

**Wiring**, with the Pi unplugged:

| RDM6300 | Pi |
| --- | --- |
| `5V` | pin 4 |
| `GND` | pin 9 |
| `TX` | pin 10 (GPIO15) |
| `RX` | leave unconnected |

With the chips facing you and the five-pin header at the top right, its pins
read, from left to right: `5V`, `GND`, one unused, `RX`, `TX`. The coil goes on
the two-pin header marked for the antenna, either way round.

**Measure TX before connecting it.** The module runs on 5 V, and a Pi's pins
take 3.3 V at most. The one this was built with puts out about 3.3 V and needs
nothing in between, but these boards come from many makers. Power the module
with TX unconnected and measure between TX and GND: if it reads more than
3.3 V or so, put a voltage divider or a level shifter in the wire.

**Check `5V` and `GND` twice.** The wrong way round can destroy the module.

**Keep the coil away from metal**, which shortens a range that is only a few
centimetres to begin with.

## Setup

**RFID → Enable the reader** makes two changes to how the Pi starts, after
asking, with a backup of each file next to it:

- `enable_uart=1` in `config.txt` switches on the serial port on GPIO15.
- The `console=serial0,…` entry comes out of `cmdline.txt`. Raspberry Pi OS
  often uses that same port as a login console, which would take the card's
  bytes for somebody typing.

Then it offers to reboot. **If you log in to the Pi through a serial cable,
that stops working.** SSH, and a screen and keyboard, are not affected.

**Bluetooth is not affected either.** The Pi has two serial ports, a good one
and a simple one, and Bluetooth keeps the good one. Many guides have you turn
Bluetooth off to free it (`disable-bt`); at 9600 baud there is no need.

pyserial is the only dependency: `apt install python3-serial`.

**Reader status** shows whether all of that is in place. It cannot tell whether
the module is wired up, because the module says nothing until it sees a card.

## Using it

From the menu:

- **Read a card** — shows the number and saves nothing.
- **Read a card and save it** — asks for a name first, and asks again before
  replacing a card that already has it.
- **List saved cards** — needs no hardware.

Ctrl-C while it waits for a card goes back to the menu.

Or directly:

```bash
./zeroflip_rfid.py read                  # wait for one card, 30 seconds
./zeroflip_rfid.py read --save office    # and keep it as cards/office.rfid
./zeroflip_rfid.py watch                 # every card, as it is presented
./zeroflip_rfid.py list
./zeroflip_rfid.py show office
```

The menu runs as root, so cards saved from it belong to root: add `sudo` to
replace or delete one from the shell.

## Reading the results

```
  EM4100  0123456789  printed as 0591751049 or 069,26505  (8 good messages)
```

One number, written three ways. The first is all five bytes. Cards usually
carry one or both of the others, which leave out the first byte: the last four
bytes in decimal, or a facility code and a card number. Comparing with the
print on the card is the quickest check that a read is right.

**Good messages** is how often the card was heard in half a second. Every
message carries a checksum, and one that does not add up is dropped rather than
repaired.

## When nothing is read

The command says which of two things happened:

- **Nothing arrived.** Most often it is the wrong kind of card. After that,
  the coil's plug, then the wire from TX to pin 10.
- **Bytes arrived, but no complete message.** The card moved, or a wire on TX
  or GND is loose. A wire only pushed into an unsoldered hole will do this.

## Saved cards

Files go in `cards/` in Flipper's own format, one card each:

```
Filetype: Flipper RFID key
Version: 1
Key type: EM4100
Data: 01 23 45 67 89
```

They are written to Flipper's published format, but have not been opened on a
real Flipper yet. Files copied over from one can be listed here, other key
types included.

**A saved card is a copy of a key.** An EM4100 card has no secret beyond its
number, so whoever has the file has what they need to make another. Git ignores
`cards/` and every `.rfid` file for that reason.

## How it works

| File | Does |
| --- | --- |
| [`em4100.py`](em4100.py) | Finds valid messages in a stream of bytes, and the numbers in them |
| [`rdm6300.py`](rdm6300.py) | Opens the serial port and fetches the bytes |
| [`rfidfile.py`](rfidfile.py) | Reads and writes `.rfid` files |
| [`zeroflip_rfid.py`](zeroflip_rfid.py) | The commands |
| [`module.sh`](module.sh) | The menu, and the boot config changes |

**One card is many messages.** The module repeats a card's number about 15
times a second for as long as it is there. `watch` counts a card as presented
again once it has been quiet for 0.75 seconds. That is a compromise: a card
being brought up to the coil can drop out for nearly that long, and quick taps
come only slightly further apart, so now and then a hesitant card counts twice.
Reading and saving do not depend on it.

## Tests

```bash
cd rfid && python3 -m unittest discover -s tests -v
```

They need no reader and no Pi. The boot config changes are tested on copies.

## Authorized use only

Read cards that are yours, or that you have been asked to test. A card can be
read without its owner noticing, and its number may be all that opens their
door.
