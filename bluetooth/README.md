# ZeroFlip Bluetooth

Listen to what the air around you is advertising, using the Pi's own radio.

This is not the BadBLE bridge. BadBLE is a second board pretending to be a
keyboard; this is the Pi's built-in Bluetooth, listening rather than pretending.
They are independent — the bridge shows up in a scan like anything else.

## What it hears, and what it does not

**Advertisements.** Devices broadcast these to the room so that anything can
find them: a name, the services on offer, a manufacturer's private blob. Every
phone, speaker, watch and tag nearby is doing this constantly. That is what a
scan collects.

**Not connections.** Once two devices connect, their traffic hops across 37
channels on a schedule only they know, and the Pi's radio cannot follow it. The
chip has no monitor mode — no option here changes that, and no setting will.
For real packet capture you need a dedicated sniffer; [`TODO.md`](../TODO.md)
lists the hardware worth buying.

What it *can* capture is Bluetooth traffic **this Pi is part of**, through
`Capture HCI traffic to a pcap`. That comes from the host-controller interface,
so it is already decrypted and parsed — something a radio sniffer cannot give
you — but it is this device's own conversations only.

## Which radio

There are two, and `Radio` in the menu chooses between them. The choice is
remembered, and the menu title shows which is in use.

| | The Pi's own | The nice!nano |
| --- | --- | --- |
| Aerial | shared with Wi-Fi | its own |
| Effect on SSH | a long scan slows it | none |
| Needs | nothing | the BadBLE board plugged in, USB port in host mode |
| While BadBLE has a host | fine | refuses to scan |

**Both decode to the same thing.** The board sends back raw advertising bytes
and the Pi decodes them with the same code it uses for its own radio, so a scan
looks identical whichever did the listening. They see the same room: the same
devices turn up on both, give or take what was transmitting at the time.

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

Three pieces, split so that most of the code can be tested without a radio:

| File | Does |
| --- | --- |
| [`advertising.py`](advertising.py) | Decodes advertising bytes: records, flags, names, services, beacons |
| [`hciscan.py`](hciscan.py) | Talks to the Pi's controller over a raw HCI socket |
| [`nanoscan.py`](nanoscan.py) | Drives a scan on the nice!nano, over its serial |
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

## Authorized use only

Advertisements are broadcast to anyone in range, and listening to them is
passive. But a record of which devices were where, and when, is personal
information about the people carrying them. Keep scans to places and devices
you have reason to be looking at, and do not build a log of other people's
movements.
