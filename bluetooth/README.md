# ZeroFlip Bluetooth

Listen to what the air around you is advertising, with any of three radios:
the Pi's own, the BadBLE bridge board, or a board running sniffer firmware.

This is not the BadBLE bridge doing its usual job. BadBLE is a board pretending
to be a keyboard; this module listens rather than pretends. They are
independent — the bridge shows up in a scan like anything else.

## What it hears, and what it does not

**Advertisements.** Devices broadcast these to the room so that anything can
find them: a name, the services on offer, a manufacturer's private blob. Every
phone, speaker, watch and tag nearby is doing this constantly. That is what a
scan collects.

**Connections, but only with the sniffer board.** Once two devices connect,
their traffic hops across 37 channels on a schedule only they know. The Pi's
own radio cannot follow that: the chip has no monitor mode, and no setting
changes it. A board running sniffer firmware can, and **Follow into a
connection** does — with real limits, set out below.

What it *can* capture is Bluetooth traffic **this Pi is part of**, through
`Capture HCI traffic to a pcap`. That comes from the host-controller interface,
so it is already decrypted and parsed — something a radio sniffer cannot give
you — but it is this device's own conversations only.

## Which radio

There are three, and `Radio` in the menu chooses between them. The choice is
remembered, and the menu title shows which is in use.

| | The Pi's own | The nice!nano | A sniffer board |
| --- | --- | --- | --- |
| What it is | a Bluetooth stack | a Bluetooth stack | a bare receiver |
| Aerial | shared with Wi-Fi | its own | its own |
| Effect on SSH | a long scan slows it | none | none |
| Needs | nothing | the BadBLE board, USB port in host mode | an nRF52840 board flashed with nRF Sniffer, USB port in host mode |
| Can transmit | yes, on an active scan | yes, on an active scan | never |
| While BadBLE has a host | fine | refuses to scan | — |

**They all decode to the same thing.** Each hands over raw advertising bytes
and the same code reads them, so a scan looks the same whichever did the
listening. They see the same room, give or take what was transmitting at the
time.

### What the sniffer board adds

It is not a Bluetooth stack deciding what is worth reporting — it is a
receiver handing over everything it demodulates.

- **All three advertising channels, named.** A scan says how many packets
  arrived on 37, 38 and 39. The other two radios merge them.
- **What other devices say to each other.** Scan requests and the replies they
  draw out are visible, so a name carried only in a scan response can turn up
  without this Pi transmitting anything.
- **Packets that failed their checksum, counted.** A large share means a weak
  or crowded channel, which is worth telling apart from a quiet room.
- **What passes inside a connection.** The one thing a Bluetooth stack cannot
  give you, because a stack only hands over what is addressed to it.

### What it costs

- **It cannot transmit.** No active scan, no connecting, no keyboard. Asking
  for an active scan gets a passive one and a line saying so.
- **It is not the bridge any more.** The firmware replaces CircuitPython, so
  the same board cannot be BadBLE's keyboard until it is flashed back — and it
  moves from `/dev/ttyACM1` to `/dev/ttyACM0` when it does.
- **It often hears fewer devices than the Pi.** It listens on one channel at a
  time and a nice!nano's aerial is small; in one side-by-side test here the Pi
  found eleven devices where the board found three. Use it for what it can say
  about the packets it does catch, not for the longest list.

**The board cannot be a keyboard and a scanner at once.** One radio cannot give
a keyboard link its timing and chase advertisements at the same time, so the
firmware refuses to scan while a host is connected to BadBLE. Drop the host
first, or scan with the Pi.

It also stops advertising for the duration of a scan — the controller returns
BUSY otherwise, which reads as a firmware fault rather than as "it is already
shouting". The advert goes back up when the scan ends.

## Using it

From the menu, or directly:

```bash
sudo ./zeroflip_bt.py scan                 # 10 seconds, passive, Pi radio
sudo ./zeroflip_bt.py scan --radio nano    # listen with the bridge board
sudo ./zeroflip_bt.py scan -s 30 --active  # also ask devices for their names
sudo ./zeroflip_bt.py watch AA:BB:CC:DD:EE:FF
sudo ./zeroflip_bt.py info
sudo ./zeroflip_bt.py capture -s 30 -o /tmp/air.pcap
```

Root is needed for the raw HCI socket; the menu already runs as root.

A scan prints devices as it first hears them, then a table sorted by signal:

```
  ADDRESS           RSSI  SIGNAL SEEN  WHAT IT SAYS IT IS
  AA:BB:CC:DD:EE:FF  -28  ####      55 Magic Keyboard · keyboard · Human Interface Device
```

`SEEN` is how many packets arrived, which separates something sitting on the
desk from something that passed by once.

## Passive and active

**Passive is the default and it only receives.** Nothing is transmitted, so the
Pi is invisible while scanning.

**Active scanning sends a scan request** to each device it hears, which makes
many of them reply with a second packet — usually the one carrying the name. It
finds more, and it puts this radio on the air, where anything listening can see
it. The menu asks before doing it.

This is also why a device can appear nameless: plenty of them advertise their
services in one packet and their name only in the scan response, so a passive
scan never learns what they are called.

## Reading the results

**Random addresses are usually privacy addresses.** Phones and watches rotate
them every fifteen minutes or so, deliberately, so the same device looks like a
new one later. A scan that finds eleven Apple devices has probably not found
eleven Apple devices.

**RSSI is not distance.** It tracks it loosely, but a strong signal through open
air and a weak one through a wall say little about which is nearer. It is
useful for *change* — walk around while `Follow one device` runs and watch the
number move.

**A company name is a guess about the chip, not the product.** Manufacturer
data carries a company id, and plenty of products use another company's module.

The decoder knows iBeacon and Eddystone frames by sight, and names the handful
of company ids and service UUIDs that actually turn up. Anything it does not
recognise is shown as its number rather than guessed at.

## How it works

Six files, split so that most of the code can be tested without a radio:

| File | Does |
| --- | --- |
| [`advertising.py`](advertising.py) | Decodes advertising bytes: records, flags, names, services, beacons |
| [`hciscan.py`](hciscan.py) | Talks to the Pi's controller over a raw HCI socket |
| [`nanoscan.py`](nanoscan.py) | Drives a scan on the nice!nano, over its serial |
| [`snifferscan.py`](snifferscan.py) | Reads a sniffer board's SLIP-framed packets, `CONNECT_IND` and `SCAN_REQ` |
| [`connection.py`](connection.py) | Decodes link-layer, L2CAP, ATT/GATT, SMP and signalling payloads |
| [`zeroflip_bt.py`](zeroflip_bt.py) | The commands, and folding many packets into one device |

No dependencies. The standard library opens `AF_BLUETOOTH` sockets on its own,
so there is nothing to install and nothing to keep up to date.

A device is not one packet: its name may come in a scan response and its
services in the advertisement, so packets are folded together per address and
fields kept from the first packet that carried them.

## Two traps

**Wi-Fi and Bluetooth share one chip and one antenna** — on the Pi. A long scan
slows anything running over Wi-Fi, SSH sessions included. Scans are timed rather
than open-ended for that reason; if you are working over SSH, keep them short,
or switch the radio to the board, which has an aerial of its own.

**Lines can be lost coming back from the board.** Its serial writes are
non-blocking and it drops output rather than stalling, so a busy scan can lose
some. It reports how many it heard, and a scan says so when the two disagree
instead of quietly showing fewer devices.

**A refused command looks exactly like an empty room.** If the controller
rejects the scan, no advertisements arrive — which reads as "nothing nearby".
The scanner checks the controller's reply and says so instead.

## Following a connection

**Follow into a connection** in the menu, or `follow` from a shell, puts the
board on one device and reports what happens to it: its advertisements, the
moment something connects, each packet that then passes, and the end.

```bash
./zeroflip_bt.py follow AA:BB:CC:DD:EE:FF --radio sniffer
./zeroflip_bt.py follow AA:BB:CC:DD:EE:FF --radio sniffer --address-type public -s 120
./zeroflip_bt.py follow AA:BB:CC:DD:EE:FF --radio sniffer -s 120 --all
./zeroflip_bt.py follow AA:BB:CC:DD:EE:FF --radio sniffer --only-advertisements
```

```
  19:44:16  advertising   ch=37   -46 dBm  My Speaker
  19:44:17  scan request  ch=38   -58 dBm  from 11:22:33:44:55:66
  19:44:18  *** connected ***  ch=38   -58 dBm
            AA:11:22:33:44:55 -> AA:BB:CC:DD:EE:FF
            AA 0x50655b1e · interval 48.75 ms · timeout 420 ms · latency 0 · hop 13 · 37/37 ch
  19:44:18    ch=02   -45 dBm  feature response: enc, conn-param, ext-reject, periph-feat, ping, dle
  19:44:18    ch=17   -52 dBm  MTU request: 517
  19:44:18    ch=32   -55 dBm  read by group response: 0x0001..0x0007 0x1800 (Generic Access)
  19:44:19    ch=10   -47 dBm  read response: 4d 79 20 53 70 65 61 6b 65 72 "My Speaker"
  19:44:23    ch=05   -45 dBm  terminate: remote user terminated (0x13)

681 advertisements, 1 connection, 67 packets inside them
1 scan request targeting AA:BB:CC:DD:EE:FF.
61 of those were empty keep-alives, not shown.
Advertising channels: 37 (242), 38 (245), 39 (215).
Data channels hopped (33): 0 (2), 1 (3), 2 (3), ...
```

Each line shows the radio channel and signal strength so you can watch
frequency hopping directly. Decoded payloads cover link-layer control
(version, features, data length, PHY update, terminate reason), ATT/GATT
(MTU, errors with handle and reason, service/characteristic discovery, reads,
writes, notifications and indications as hex plus printable ASCII), SMP
pairing (IO capabilities, auth flags, key size, failure reason), and L2CAP
connection parameter updates.

*(The snippet above illustrates the output shape with placeholder addresses.)*

**Which way each packet went is not reported.** The published description of
the protocol puts the direction in a flag bit. On the firmware this was built
against, that bit was set on every packet captured — on the empty keep-alives
both ends send as much as on anything else — so it does not tell the two
apart. An arrow drawn from it would be wrong about half the time, so there is
no arrow. [`TODO.md`](../TODO.md) keeps the thread.

**Encryption ends the readable part.** Pairing happens in the clear and is
shown step by step; after encryption starts, everything above the link layer
is ciphertext. Each packet's size is still reported and nothing else is — a
name read out of encrypted bytes would be invention. ZeroFlip cannot decrypt:
the firmware will accept a key, but ZeroFlip does not give it one.

**It has to see the connection begin.** Where the pair hop next is agreed in
the packet that opens the connection (`CONNECT_IND`), and that packet is also
the only notice this firmware gives that a connection has started — it never
sends the event the protocol describes for it. One radio hears one advertising
channel at a time (37, 38 or 39), so a single attempt succeeds at best about
a third of the time and less in a noisy room; retry (disconnecting first if a
previous attempt stayed up) rather than waiting longer. Following a device
that is already connected shows nothing until it next advertises.

**Empty packets are most of a connection.** A connected pair trades
keep-alives many times a second whether or not either has anything to say.
They are counted and left out of the listing; `--all` puts them back.

**Only the one device is reported.** The serial port is opened exclusively so
two readers cannot corrupt each other's stream. On open, ZeroFlip waits for
USB CDC to settle (`1.5 s`) and drains stale scan-mode frames still queued in
the dongle after sending `REQ_FOLLOW` (`1.0 s`) — `reset_input_buffer()` only
clears what Linux has already read. Once cleared, the board's filter is
strict; ZeroFlip also checks addresses (including `CONNECT_IND` and
`SCAN_REQ`) in software so stray frames never pollute the output. A quiet
result means that address is not on the air — not that the room is empty.

**Following needs a much stronger signal than scanning does.** This is the
limit you will hit first. Scanning only has to demodulate a packet that
happens to arrive; following has to lock onto one device's timing and stay
with it across the channels. Measured here, same board, same room:

| | Scanning it | Following it |
| --- | --- | --- |
| A board on the next desk, -25 dBm | fine | 43 packets in 22 s |
| A speaker across the room, -60 dBm | 31 packets in 25 s | **nothing at all** |

A follow that stays silent on a device your scan lists every time is not a
bug and not the wrong address: it is too far away. Move the board nearer —
within a metre is a good target — before changing anything else.

**A private address may belong to nothing by now.** Phones and watches rotate
theirs every few minutes, so an address copied from an older scan often leads
nowhere.

## Authorized use only

**Following a connection is a step beyond listening.** An advertisement is
broadcast to the room; a connection is two devices talking to each other.
Follow devices you own, or have been asked to test. Intercepting other
people's communications is an offence in many places however easily it is
done, and being in the air is not a defence.

Advertisements are broadcast to anyone in range, and listening to them is
passive. But a record of which devices were where, and when, is personal
information about the people carrying them. Keep scans to places and devices
you have reason to be looking at, and do not build a log of other people's
movements.
