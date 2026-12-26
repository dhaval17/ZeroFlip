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

> **Never disable an overlay in `config.txt` by prefixing a `#`.** The firmware's
> parser reads `dtoverlay=` even inside a comment, so a commented-out line still
> applies — a comment naming the other mode once silently overrode the real
> setting below it. The module breaks the keyword instead
> (`# disabled-by-zeroflip_dtoverlay=…`).

You also need a USB OTG adapter to plug the board into the Pi's micro-USB port.

## Setting the board up

1. Flash **CircuitPython for `nice_nano`** onto the board (double-tap reset for
   the bootloader drive, drop the `.uf2` on it). Tested on CircuitPython 8.1.0.
2. Copy the `adafruit_ble` folder from the CircuitPython library bundle into
   `CIRCUITPY/lib/`. The bridge cannot run without it, and `Bridge status` says
   so plainly if it is missing.
3. `BadBLE > Deploy bridge firmware` copies `code.py` and `boot.py` across.
4. **Reset the board once.** `boot.py` only runs at power-on, so the second
   serial — the data one the Pi sends reports over — does not exist until it has.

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

## Playing a payload

```bash
cd badusb
python3 zeroflip_badusb.py --transport ble --target windows payloads/windows/demo_notepad_hello.txt
python3 livetype.py --transport ble --target windows     # type straight at it
```

Or from the menu: `BadBLE > Play a payload over Bluetooth`. It refuses to send
unless the bridge reports a connected host, so a payload is never typed into a
radio with nothing paired to it. Set the **Target OS** first — it is shared with
BadUSB, so a payload built for macOS will use the wrong modifiers on Windows.

## HID protocol mode

A Bluetooth HID host picks one of two protocol modes. In **Report Protocol**
(`mode=1`) it watches the report characteristic; in **Boot Protocol** (`mode=0`)
it watches only the boot keyboard characteristic and ignores the other entirely.
A bridge that always wrote to the report characteristic would succeed locally and
send nothing — the quietest possible failure. `code.py` reads the mode and routes
accordingly, and `Bridge status` prints it, because "keystrokes vanish on one
particular host" otherwise looks like magic.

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
| Letters come out inverted | Caps Lock at the target; the player reads the LED report and corrects it |
| Wrong symbols | Target OS or keymap mismatch — the host's layout must be US |
