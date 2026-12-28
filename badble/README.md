# BadBLE — keyboard injection over Bluetooth

BadUSB types into whatever the Pi is **cabled** to. BadBLE types into whatever it
is **paired** with.

An nRF52840 board — a [nice!nano](https://nicekeyboards.com/nice-nano/) — hangs off
the Pi's USB port running CircuitPython. It advertises itself as a Bluetooth
keyboard called **ZeroFlip**, and relays the HID reports ZeroFlip hands it over a
USB serial link to whichever machine is paired with it.

> Authorized use only. Type only into machines you own or are explicitly allowed
> to test. Every live run is recorded in the shared send log.

## How it fits together

```
payload.txt ──> duckyscript.py ──> hid.build_report() ──> transport.py
                                                             │
                                   ┌─────────────────────────┴───────────────┐
                                   │                                         │
                          hid.HIDKeyboard                           blehid.BLEKeyboard
                          writes /dev/hidg0                          writes /dev/ttyACM1
                                   │                                         │
                             USB cable                             nice!nano ──BLE──> target
```

Everything above the transport is **shared with BadUSB** — the same payloads,
DuckyScript compiler, keymaps, target profiles, presets and send log. The two
transports present the same surface, so a payload written for BadUSB works here
unchanged. That is enforced by a test
([`badusb/tests/test_blehid.py`](../badusb/tests/test_blehid.py)), not just by
convention.

This module therefore owns only what is genuinely different: the board, its
firmware, the direction of the Pi's USB port, and the pairing. The engine lives
in [`../badusb/`](../badusb/):

| File | What it is |
| --- | --- |
| [`../badusb/transport.py`](../badusb/transport.py) | picks USB or Bluetooth; the only place that knows there is a choice |
| [`../badusb/blehid.py`](../badusb/blehid.py) | the Bluetooth transport, mirroring `hid.HIDKeyboard` |
| [`../badusb/bridgectl.py`](../badusb/bridgectl.py) | diagnostics: board, firmware, link, HID protocol mode |
| [`../badusb/bridge/code.py`](../badusb/bridge/code.py) | the firmware that runs **on the board** |
| [`../badusb/bridge/boot.py`](../badusb/bridge/boot.py) | enables the board's second USB serial, for report data |

## USB host mode — and why BadUSB and BadBLE cannot both be live

The Pi Zero has one usable USB port, and its direction is a boot-time setting:

- **peripheral** (`dr_mode=peripheral`) — the Pi *is* a device. BadUSB needs this.
- **host** (`dr_mode=host`) — the Pi drives devices. BadBLE needs this, to talk to
  the board.

So the two modules are mutually exclusive, and switching between them costs a
reboot. `BadBLE > Enable USB host mode` writes the overlay and offers the reboot;
`BadUSB > Enable USB gadget mode` switches back.

> **Do not disable an overlay in `config.txt` by prefixing a `#`.** On this Pi a
> comment naming the other mode was seen to override the real setting below it.
> Switching therefore removes the other mode's line; the timestamped backup next
> to the config keeps it.

You also need a USB OTG adapter to plug the board into the Pi's micro-USB port.

## Setting the board up

1. Flash **CircuitPython for `nice_nano`** onto the board (double-tap reset for
   the bootloader drive, drop the `.uf2` on it). Tested on CircuitPython 8.1.0.
2. Copy the `adafruit_ble` folder from the CircuitPython library bundle into
   `CIRCUITPY/lib/`. The bridge cannot run without it, and `Bridge status` says
   so plainly if it is missing.
3. `BadBLE > Deploy bridge firmware` copies `code.py` and `boot.py` across.
4. **Unplug the board and plug it back in**, or tap reset *once*. `boot.py` only runs at power-on, so the second
   serial — the data one the Pi sends reports over — does not exist until it has.

## It can scan, too

The board's radio is not only for pretending to be a keyboard. ZeroFlip's
Bluetooth module can scan with it instead of the Pi's own radio — useful
because the Pi shares one chip and aerial between Wi-Fi and Bluetooth, so
scanning there slows an SSH session and scanning here does not. See
[`bluetooth/README.md`](../bluetooth/README.md); the bridge firmware grows one
command for it.

It will not scan while a host is connected, and it stops advertising while a
scan runs. One radio cannot do two jobs at once, and a stuttering keyboard is a
worse trade than a refused scan.

**Flashing sniffer firmware takes the board away from BadBLE.** Nordic's nRF
Sniffer is the other thing an nRF52840 can usefully be, and the Bluetooth
module can scan with that too — but it replaces CircuitPython, so the board
stops being a keyboard and stops answering the bridge's commands until
CircuitPython is flashed back. It also changes address: CircuitPython offers
two serial ports and the sniffer firmware one, so the board turns up at
`/dev/ttyACM0` rather than `/dev/ttyACM1`.

## First run

The first time a nice!nano is plugged in, `badble/first_run.sh` walks the whole
setup and checks each part before the next:

```bash
sudo badble/first_run.sh
```

It checks the Pi's USB port is in host mode, that the board is enumerating and
not sitting in its bootloader, that `adafruit_ble` is on it, copies `code.py`
and `boot.py` if they differ, waits for the data serial after a reset, and
finishes by pinging the bridge. Safe to re-run: each step checks before it
acts, and a board that is already set up passes straight through without
writing anything.

It stops at the first thing only you can do — flashing CircuitPython, pressing
reset, rebooting after a boot-config change — and says what that is, rather
than guessing. It downloads nothing: the `adafruit_ble` bundle has to match the
CircuitPython on the board, and only you know which that is.

The steps it automates are all in the menu too; the script exists because
before any of this is set up, the menu is the harder way to find them.

## The REPL trap

CircuitPython stops `code.py` and drops to its REPL the instant *any* byte
arrives on the board's console serial (`/dev/ttyACM0`). "Press any key to enter
the REPL" means exactly that, and merely opening that port with a terminal is
enough to do it.

The board then stays enumerated, the serial ports stay present, and the bridge
answers nothing — it looks healthy and is not running. `Bridge status` reports
this as *no reply to a ping*, and `BadBLE > Restart the bridge` sends Ctrl-C then
Ctrl-D to put it back to work. Nothing else in ZeroFlip opens that port.

## Pairing

The bridge advertises as a keyboard named **ZeroFlip**. Pair from the *target*,
not from the Pi: the Pi talks to the board over USB, and the board is the thing
that speaks Bluetooth.

| Target | Where |
| --- | --- |
| Windows | Settings > Bluetooth & devices > Add device > Bluetooth > ZeroFlip |
| macOS | System Settings > Bluetooth > ZeroFlip |
| Linux | `bluetoothctl` → `scan on`, `pair <addr>`, `connect <addr>` |
| Android | Settings > Connected devices > Pair new device |

`BadBLE > Pair a target` prints this and then follows the link live, so a
pairing can be watched as it lands.

Pairing, and typing `demo_hello` in full, has been tested on Windows and on Linux
(the Pi's own Bluetooth). An iPhone paired, but typing into it was not tested;
macOS and Android are untried.

**One host at a time.** Whichever paired device connects first holds the bridge,
and nothing else can see it until that device lets go. Turn Bluetooth off on the
others, or use `Drop the connected host`.

**If Windows lists ZeroFlip but will not connect**, clear both sides and start again:

1. `BadBLE > Forget all pairings`.
2. In Device Manager, *View > Show hidden devices*, uninstall every ZeroFlip entry
   under Bluetooth and Keyboards. Remove it in Settings too if it is still there.
3. Restart Windows, then add ZeroFlip again. It may take a few tries: attempts
   that fail drop after 10 seconds.

## Playing a payload

```bash
cd badusb
python3 zeroflip_badusb.py --transport ble --target windows payloads/windows/demo_notepad_hello.txt
python3 livetype.py --transport ble --target windows     # type straight at it
```

Or from the menu: `BadBLE > Play a payload over Bluetooth`. It names the connected
host first, and refuses to send unless that host is taking keystrokes. The command
line does not check this, so run `python3 bridgectl.py check` first.

The board confirms each key press before the next is sent, which keeps the
player from closing the port on a queue the radio has not drained and stops it
when the target disappears. It is **not** proof of delivery: the bridge
confirms that it handed the report to the radio, not that the host acted on it.
A run that ends cleanly can still have typed the wrong thing. Set the **Target OS** first — it is shared with
BadUSB, so a payload built for macOS will use the wrong modifiers on Windows.

## HID protocol mode

A Bluetooth HID host picks one of two protocol modes. In **Report Protocol**
(`mode=1`) it watches the report characteristic; in **Boot Protocol** (`mode=0`)
it watches only the boot keyboard characteristic and ignores the other entirely.
A bridge that always wrote to the report characteristic would succeed locally and
send nothing — the quietest possible failure. `code.py` reads the mode and routes
accordingly, and `Bridge status` prints it, because "keystrokes vanish on one
particular host" otherwise looks like magic. No host tested so far has asked for
Boot Protocol, so that path is covered only by a simulated test.

## Connected is not listening

A host only receives keystrokes once it has subscribed to the keyboard report.
If it has not, CircuitPython drops each report **without an error**, so the
player finishes cleanly and nothing is typed. `python3 bridgectl.py check` (also
run by `Bridge status`) types nothing and answers two questions:

- **Which host is it?** Any bonded device in range can take the one slot, so the
  bridge reads the connected host's own name.
- **Is it subscribed?** It times all-zero reports: a subscribed write waits for
  the radio, a dropped one returns at once.

If it is not subscribed, remove "ZeroFlip" on that machine and pair it again.

## What the bridge claims to be

A host that recognises a product may treat it differently, so the advertised
identity is switchable from `BadBLE > Advertised identity`:

| Identity | Advertises as | PnP ID reported |
| --- | --- | --- |
| `zeroflip` (default) | ZeroFlip | none |
| `magic-keyboard` | Magic Keyboard | Apple, product `0x0267` |

The choice is a one-line file, `identity.txt`, on the board's CIRCUITPY drive —
the Pi writes it, because the board's filesystem is read-only to CircuitPython
while a host has the drive mounted. The firmware reads it at startup, falls back
to `zeroflip` if it says anything it does not know, and reports the live one as
`id=…` on the `Bridge status` diagnostics line.

The identity covers three things a host can see: the advertised name, the
appearance (already a keyboard), and the Device Information Service, whose PnP
ID names a vendor and product. `magic-keyboard` uses Apple's Bluetooth SIG
company id `0x004c` with product `0x0267`, which is what a real Magic Keyboard
reports. **These are Apple's identifiers, used here to see how a host reacts to
them; point it only at a device you are allowed to test.**

It is not a perfect disguise, and it is not meant to be:

- A real Magic Keyboard speaks Bluetooth **Classic** HID, while this board is
  BLE only. A host that cares can tell the two apart.
- CircuitPython publishes its own services (`adaf0001…`, `febb`) alongside the
  keyboard, which no Apple keyboard does. Removing those needs a custom build;
  CircuitPython 8.1.0 has no switch for it.
- Only the name and the Device Information fields change. Nothing imitates a
  Magic Keyboard's HID report descriptor or its Apple-specific behaviour.

Changing identity does not change the board's Bluetooth address, so an already
paired target may keep the bond and simply show the new name. If it does not,
remove it on the target and pair again.

## Link speed, and why it garbles text

A keyboard needs the host to talk to it often. The bridge asks for an 11.25 ms
connection interval as soon as a link comes up, and says `INTERVAL asked=…`.
The host decides, and may refuse outright, which is reported as
`INTERVAL refused …` and left alone — a slow link still types.

**The bridge deliberately does not read back what the host granted.** The
CircuitPython getter waits on the host with no timeout and nothing but a
Ctrl-C to break it, and the flag it waits on is raised when the *host* starts
an update too, so a connection dropping mid-negotiation leaves it raised for
good. Reading it then hangs the whole loop: no keystrokes, no advertising, no
reply to a ping, and a board that looks perfectly healthy in `lsusb`. That is
not hypothetical — adding the read did exactly this, and it took a Ctrl-C on
the console serial to get the board back.

What the host granted shows up instead in `python3 bridgectl.py check`, as the
time a report takes: single-digit milliseconds on a fast link, tens on a slow
one. A Windows laptop measured 58–96 ms before the request and 1.4–2.4 ms
after, which is a granted interval of about 30 ms.

A slow interval is not merely sluggish, it corrupts what gets typed:

- A key press and its release land in **different connection events**. A host
  that waits long enough for the release decides the key is held and starts
  repeating it, so `Hello` arrives as `Heeeeello`.
- The radio's send queue saturates, so each report blocks for a whole interval.
  A 92-character payload took 21 seconds before the request was added, and 4.1
  seconds after.

If text comes out repeated, check the report time in `check` first.

The request is not advisory in practice: with BlueZ told to prefer a 100 ms
interval, the board's request still pulled the link down to single-digit
milliseconds.

**On a fast link the path is clean, end to end.** Measured against the Pi's own
radio, which registers the board as a keyboard like any other host: five
consecutive runs of `demo_hello`, each 185 notifications on air and all 92
characters received, with no repeats and nothing missing. So reports are not
lost between the player and a host's input layer when the link is fast.

## When restarting is not enough

`Restart the bridge` interrupts `code.py` over the console serial. That fixes
the REPL trap, but not a board whose USB serial has itself stopped answering:
opening the data serial then blocks, nothing replies to a ping, and `lsusb`
still lists the board as present and healthy.

`BadBLE > Reset the board over USB` re-enumerates it through
`/sys/bus/usb/devices/*/authorized`, which is the remote equivalent of
unplugging it. Unlike a soft reboot it also re-runs `boot.py`, so the data
serial is rebuilt from scratch. It was needed twice during development, both
times after hammering the bridge with far more traffic than a payload makes.

## Spacing the reports out

A fast link is not enough on its own. Each report needs a connection event to
itself, because a host was seen to discard reports that arrived inside the same
event. So the player measures the interval when it connects and holds **twice
that** between reports, with a 15 ms floor.

It is measured rather than fixed because **the interval drifts**. The same
laptop, over one session: 9-10 ms when the link was fresh, 28 ms later, 58 ms
after sitting idle. Any constant is generous at one end of that and too short
at the other, and too short is what loses characters — which is why the losses
came in clusters rather than at a steady rate, and why a fixed 35 ms gap gave
19 clean runs one hour and 2 defects in 7 the next.

The evidence, from five runs of `demo_hello` into a Windows laptop with the
reports 5 ms apart on a link negotiated to 30 ms:

- 15 of 450 characters lost, 3.3%, with the player reporting success every time
  and no error at either end.
- Lost in 7 bursts averaging 2.1 characters, not as isolated drops — ` from`
  went in one piece.
- Capitals took 27% of the losses while being 10% of the text, and one arrived
  with the shift lost and the letter kept, `Pi` as `pi`. A capital is a single
  report carrying both the modifier and the key, so it has more to lose.
- The same payload, firmware and player lost nothing in five runs against a
  Linux host, which processes every notification in an event.

The cost is speed, and it varies with the link: measured over 12 automated
runs, a payload took 14.3 s where the interval measured about 28 ms and 28.0 s
where it measured nearer 58 ms. Unpaced, the same payload took 4.2 s and lost
characters. `--report-gap MS` overrides the measurement, and `0` turns pacing
off.

Evidence that the pacing is doing the work, counting whole payloads rather than
characters:

| | runs | defective |
| --- | --- | --- |
| unpaced | 5 | 5 |
| fixed 35 ms gap | 32 | 3 |
| fixed 100 ms gap | 20 | 0 |
| gap from the measured interval | 12 | 0 |

The last two rows are too small to separate from each other — the fault is
episodic, so a quiet spell proves little. What they do show is that the gap now
tracks the thing that was measured to vary.

## Measuring the link, safely

`python3 bridgectl.py interval` estimates how often the host talks to the
board, which is what sets how fast it is safe to type:

```
PACE med_us=305 max_us=9674 wait_us=9094 waits=4 of 60
      - the link looks like about 9 ms between connection events
```

It times each report in a burst of 180 all-zero reports — nothing is typed.
Several notifications fit into one connection event, so most writes return in a
few hundred microseconds and the occasional one waits for the next event.
**Those waits are the interval**, and they are reported separately for a reason:
the average is nothing like it. A link measuring 9 ms between events averages
about 0.3 ms a report, and `check` has reported `report_us` as low as 1.2 ms on
the same link. Reading `report_us` as the interval is a mistake — an earlier
version of these notes made it, and put the figure at 30 ms when it was nearer
10.

A burst only measures the interval if something in it actually waited, so the
measurement refuses to guess:

```
PACE med_us=183 max_us=335 waits=0 of 180 inconclusive
```

Nothing waited for a connection event there, so the burst says nothing about
the interval, and the player falls back to its default gap rather than trusting
a figure made of noise. Earlier versions of this did invent one — 0.18 ms once,
and 3.4 ms another time, which is below anything BLE can do. A wait is now only
counted if it is both four times the typical write **and** at least 7 ms, since
the shortest interval BLE permits is 7.5 ms. An inconclusive burst often means
the host is not listening at all: an unsubscribed report is dropped instantly,
so nothing ever queues.

The interval is taken again part-way through a long payload, because it drifts
while one is playing. An ordinary payload measures once and pays nothing extra.

This is the safe way to learn the interval. The obvious way, reading
`connection_interval` on the connection, waits on the host with no timeout and
hangs the bridge; see *Link speed*.

## The battery it does not have

Hosts show a charge for every Bluetooth keyboard, so one that reports none is
the odd device out. The bridge publishes a Battery Service and reports a figure
between 75% and 100%, picked afresh each time the firmware starts, and shows it
as `batt=` on the `Bridge status` line.

**The figure is invented.** The board runs off the Pi's USB port and there is no
cell to read, so nothing here measures anything: it exists to look like a
keyboard rather than a gadget. It does not fall as time passes, so a host left
watching it will see the same charge until the board restarts.

`random` is a built-in module in the usual CircuitPython builds, but the import
is guarded anyway and falls back to deriving a figure from the clock. Firmware
that will not start types nothing at all, and a battery display is not worth
that risk.

Adding the service changed the board's attribute table, so a host paired before
this may keep showing the old set until it reconnects.

## A modifier goes first

Spacing the reports out fixed every missing character but not one other fault:
a capital arriving in lowercase — `This` as `this`, `Pi` as `pi`. The key got
through and the modifier did not, which can only happen where the two travel
together, and a capital is exactly that: one report carrying both the shift and
the letter.

So over Bluetooth a modifier now goes out in a report of its own first, then the
modifier and key together, then the release. That is what a keyboard under a
human hand does — nobody presses shift and a letter in the same instant, so a
host always sees the modifier settle before the key arrives. Sending both at
once is perfectly legal, and the cable transport still does it, having never
shown the fault.

Measured before the change, over 15 paced runs: one capital in 135, about 0.7%,
which is roughly one payload in fifteen typing something wrong. A single
observation, so the 95% interval reaches 4%; tightening that would need some
sixty runs, and the kind of fault said more than another decimal place would.

It costs one extra report per shifted character — 0.35 s on `demo_hello`, which
has ten of them, taking it from 8.4 s to 8.7 s.

## Troubleshooting

| Symptom | Likely cause |
| --- | --- |
| Board not in `lsusb` | USB port still in peripheral mode, or no OTG adapter |
| `/dev/ttyACM1` missing | `boot.py` deployed but the board has not been reset since |
| No reply to a ping | `code.py` stopped — see *The REPL trap*; use `Restart the bridge` |
| Advertising, nothing connects | Pair from the target; remove a stale "ZeroFlip" pairing there first |
| Listed, but will not pair | Remove "ZeroFlip" on the target, then `Forget all pairings` here, so neither side offers an old key |
| Target lists only "Unknown device" | Redeploy the firmware: older copies sent the name in a second packet that is easily missed. Nameless entries can also be neighbours' devices, so pick only "ZeroFlip" |
| Connected, but nothing types | `Bridge status` names the host and says whether it is subscribed; see *Connected is not listening* |
| Text goes to the wrong device | Another paired device holds the bridge; `Bridge status` names it |
| Letters repeat (`Heeeeello`) | Slow connection interval; check the report time in `check` — see *Link speed* |
| Nothing can find the board, and `Bridge status` shows a host connected | A link that went away without saying so. The bridge keys this on the connection list rather than on `connected`, which have been seen to disagree; if `conns=0` with `adv=False`, the firmware predates that fix |
| Bridge stops answering, and `Restart the bridge` does not help | `Reset the board over USB` — see below |
| A capital arrives in lowercase | The modifier was lost and the key kept; over Bluetooth it is sent first in its own report — see *A modifier goes first* |
| Characters missing in runs of two or three | Reports crowding into one connection event — raise `--report-gap`; see *Spacing the reports out* |
| Odd characters missing | Not explained, and not reproducible here. A Windows laptop dropped 2 of 92 characters on a fast link with no error at either end; the same payload over the same firmware lost nothing in five runs against a Linux host |
| Letters come out inverted | Caps Lock at the target; the player reads the LED report and corrects it |
| Wrong symbols | Target OS or keymap mismatch — the host's layout must be US |
