# ZeroFlip BadUSB

Turn the Raspberry Pi Zero 2 W's USB port into a keyboard that types out a
script, the way the Flipper Zero's BadUSB app does. The Pi emulates a USB HID
keyboard with the Linux USB gadget subsystem (`dwc2` + `libcomposite`), so no
extra hardware is needed — just the USB data port.

Payloads are written in a **DuckyScript**-style language and played with a small
Python interpreter.

## Authorized use only

Keystroke injection types into whatever machine the Pi is plugged into, as if
someone were at the keyboard. Use it only to automate, or to test, computers you
own or have explicit, written permission to test. Many uses are illegal without
authorization. You are responsible for staying within the law where you are.

ZeroFlip never types on its own: the gadget setup only makes the keyboard device
exist. Keystrokes are sent only when you deliberately run `zeroflip_badusb.py`
against a payload.

## Hardware

- Raspberry Pi Zero 2 W (any Pi with an OTG-capable USB port works).
- Connect the Pi's **USB data port** (the inner micro-USB, marked `USB`, not the
  one marked `PWR`) to the target machine. That cable also powers the Pi.

## One-time setup

1. Enable USB device mode. The easiest way is from the ZeroFlip menu:
   **BadUSB → Enable USB gadget mode in boot config**. Because the launcher runs
   as root, it appends the overlay (backing the config up first) and offers to
   reboot.

   To do it by hand instead, add these lines to the end of
   `/boot/firmware/config.txt` (older images: `/boot/config.txt`) and reboot:

   ```
   [all]
   dtoverlay=dwc2,dr_mode=peripheral
   ```

   The `[all]` section matters: a `dtoverlay` line under a model-specific filter
   such as `[cm5]` or `[pi4]` is ignored on other boards (a Pi Zero 2 W included).
   `dr_mode=peripheral` forces device mode so the controller always appears;
   `dr_mode=otg` can also work but depends on OTG detection. After a reboot,
   `ls /sys/class/udc` should list a controller (e.g. `3f980000.usb`).

2. Create the keyboard gadget (menu: **Set up USB keyboard gadget**), or:

   ```bash
   sudo ./setup_gadget.sh
   ```

   This creates `/dev/hidg0`. Remove it again with `sudo ./teardown_gadget.sh`.

3. Optional, so you don't repeat step 2 after every reboot: menu →
   **Autostart gadget at boot**. It fills the install path into
   [`zeroflip-badusb-gadget.service.in`](zeroflip-badusb-gadget.service.in),
   writes it to `/etc/systemd/system/zeroflip-badusb-gadget.service`, and
   enables it. The same menu entry turns it back off and removes the unit.
   The unit only creates the keyboard device — it never types anything by itself.

## Playing a payload

```bash
# See what a payload would do, without any device (works on any machine):
./zeroflip_badusb.py --dry-run payloads/any/demo_hello.txt

# Type it for real into the connected host:
sudo ./zeroflip_badusb.py payloads/any/demo_hello.txt
```

Options:

| Flag | Meaning |
| --- | --- |
| `-n`, `--dry-run` | Print the keystrokes instead of sending them. |
| `-d`, `--device` | HID gadget device (default `/dev/hidg0`). |
| `-l`, `--layout` | Keyboard layout (default `us`). |
| `-t`, `--target` | Target OS profile: `linux`, `windows` or `macos`. |
| `--list-targets` | List the available target profiles and exit. |
| `--start-delay` | Seconds to wait before typing (default `1.0`), so you can focus the target window. |
| `--key-delay MS` | Milliseconds between typed characters (default `0`). |
| `--wait SECONDS` | How long to wait for the host to configure the keyboard (default `10`, `0` skips). |
| `--caps-lock` | `auto` (default) fixes Caps Lock if the host reports it on; `ignore` leaves it. |
| `--preset NAME` | Play a saved preset: its target, payload and timing, no other options needed. |
| `--list-presets` | Print the saved presets and exit. |
| `--presets PATH` | Preset file to read (default `/var/lib/zeroflip/badusb-presets.json`). |
| `--show-log [N]` | Print the last N send-log entries (default 20) and exit. |
| `--log PATH` | Send log to append to (default `/var/log/zeroflip/badusb.log`). |
| `--no-log` | Do not record this run. |
| `--describe-payloads FILE…` | Print `path⇥name⇥description` per payload; used by the menu. |
| `-v`, `--verbose` | Report normal-but-notable things, such as an unknown Caps Lock state. |

## Typing reliably on a real target

Three things the player does so a payload does not silently fail:

**It waits for the host.** Before typing it polls `/sys/class/udc/*/state` until a
host reports `configured`, so it refuses to type into a cable that is not plugged
in — rather than appearing to succeed while nothing arrives. `--wait 0` skips it.

**It checks Caps Lock.** A keyboard only learns the lock state from the host's HID
LED report, which ZeroFlip reads back from `/dev/hidg0`. With Caps Lock on at the
target, every letter a payload types comes out inverted; `--caps-lock auto` turns
it off first and restores it afterwards. Many hosts only send an LED report when a
lock actually changes, so the state is often simply unknown — that is normal and
is only mentioned under `--verbose`.

**It can type slowly.** Fast keystrokes get dropped by virtual machines, remote
desktop sessions, BIOS/UEFI screens and slow web forms — the most common reason a
payload "does nothing". Pace it with `--key-delay`, or from inside the payload
with `STRING_DELAY` so it travels with the script:

```
STRING_DELAY 20
STRING this types at twenty milliseconds a character
```

## Target machines: Linux, Windows and macOS

Keyboard injection is not quite the same on every OS: macOS uses Command where
Linux and Windows use Ctrl, and each opens a launcher or terminal its own way.
ZeroFlip handles that with **target profiles** in [`targets/`](targets/), so you
pick the machine you are testing instead of rewriting payloads:

    BadUSB > Target OS      ->  linux | windows | macos

The choice is remembered in `/var/lib/zeroflip/badusb-target` and is shown in
the menu and in **Gadget status**. On the command line it is `--target`:

```bash
./zeroflip_badusb.py --list-targets
./zeroflip_badusb.py -n -t macos payloads/any/demo_terminal_hello.txt
```

A profile defines the OS's primary modifier and how to open its launcher and a
terminal. They are short, editable files — if your desktop opens a terminal
differently (KDE and XFCE differ from GNOME), edit `TERMINAL` in
[`targets/linux.py`](targets/linux.py) rather than changing payloads.

**Profile status:** `windows` follows the system's documented behaviour but is
untested, so treat its `TERMINAL` and `LAUNCHER` timings as a starting point:
check it with `--dry-run` first, and lengthen the `DELAY` steps if the target is
slow to open its run box.

## USB identity

Every USB device tells the host who it is: a vendor id, a product id, and some
strings. ZeroFlip's default is honest about being a gadget rather than a product,
which some hosts report as a generic or composite device rather than naming it.

Three identities ship with ZeroFlip. They carry only public, model-level ids, so
they identify a product rather than any particular unit:

| Identity | Ids | Presents as |
| --- | --- | --- |
| `zeroflip` | `1d6b:0104` | ZeroFlip's own, honest about being a gadget |
| `generic-keyboard` | `1c4f:0002` | SIGMACHIP / USB Keyboard — an unbranded keyboard |
| `magic-keyboard` | `05ac:029c` | Apple Inc. / Magic Keyboard |

**BadUSB → USB identity** picks which one to advertise. The gadget sends its
identity when it is created, so a change takes effect after **Remove USB keyboard
gadget** then **Set up USB keyboard gadget**, or after a reboot with autostart on.

Changing the identity does not affect how payloads type: only the descriptors the
host reads when the device is enumerated change, while the HID report descriptor
and `/dev/hidg0` stay as they were.

### Creating your own identity

**1. Read the ids from a keyboard you own.** Plug it into a Linux machine and
list what every USB device says about *itself*:

```bash
for d in /sys/bus/usb/devices/*/; do
  [ -r "$d/product" ] || continue
  printf '%s  %s:%s  %s / %s  (v%s)\n' "$(basename "$d")" \
    "$(cat "$d/idVendor")" "$(cat "$d/idProduct")" \
    "$(cat "$d/manufacturer" 2>/dev/null)" "$(cat "$d/product")" \
    "$(cat "$d/bcdDevice")"
done
```

Use this rather than `lsusb` alone. `lsusb` looks the ids up in the `usb.ids`
database and prints *that* name, which is often not what the device reports: the
ids in `generic-keyboard` are listed there under a far more specific name than
`SIGMACHIP / USB Keyboard`. Copy what the hardware says.

**2. Copy the template and fill it in.** On the Pi:

```bash
cd ~/ZeroFlip/badusb/identities
cp template.conf my-keyboard.conf
```

The file name is the name shown in the menu, so pick something recognisable.

| Key | Meaning |
| --- | --- |
| `DESCRIPTION` | One line, shown beside the name in the menu |
| `VENDOR_ID` | `0x` plus four hex digits, e.g. `0x05ac` |
| `PRODUCT_ID` | Likewise, e.g. `0x029c` |
| `MANUFACTURER` | String the host displays |
| `PRODUCT` | String the host displays |
| `BCD_DEVICE` | Optional device version, default `0x0100` |

**3. Select it** under **BadUSB → USB identity**, then recreate the gadget as
above. **Gadget status** shows which identity is active and what is being
advertised.

**4. Check it parses** with **Run module self-tests**, which validates every
identity file — required keys, four-digit hex ids, ASCII strings. A typo caught
there is much easier to understand than a host quietly refusing to enumerate.

Identities **you** add are not tracked by git — they stay on your device, like
the payloads you create.

### Two things not to copy

**The serial.** None of the shipped identities carries one taken from real
hardware, and yours shouldn't either: a cloned serial claims to be one specific
unit and can collide with the real one on a host that has met both. ZeroFlip
always advertises its own, derived from this Pi.

**Someone else's allocation, into a product.** Ids identify a product, so a
device advertising another vendor's ids is claiming to be their hardware. That is
normal for a test device of your own — it is what makes a host treat it as a
known keyboard — but don't ship or sell anything carrying ids you weren't
allocated.

### If a host cannot work out what it is

Two things matter more than the ids:

- **The serial number must be stable.** ZeroFlip derives it from
  `/etc/machine-id`, so the host sees the same keyboard every boot. It used to be
  built from the clock, which made every boot look like a brand-new device — and
  a brand-new keyboard is exactly when macOS runs its Keyboard Setup Assistant.
  The machine id is *hashed* with a ZeroFlip salt rather than used directly: it
  identifies this host and is meant to stay on it, whereas a USB serial is read
  by every machine the device is plugged into. Note the flip side of a stable
  serial — a host can recognise this device again later, which is the point, but
  it does mean the device is identifiable across connections.
  If you only want to change one thing, start here: it needs no ids from other
  hardware.

- **The HID country code cannot be set** through configfs: the kernel's
  `usb_f_hid` exposes no attribute for it, so the descriptor always reports
  "not supported". This is why a host that does not recognise the ids may ask
  about the layout, and there is nothing ZeroFlip can set to answer it.

## Live typing

**BadUSB → Live type** turns your terminal into the target's keyboard. Every key
you press is translated to a HID report and sent straight on, so you can drive a
machine you can only reach through the Pi — fix something at a login prompt, work
in a shell, answer a dialog.

It first offers to open something, using the current target's profile, so you
are not limited to whatever already has focus:

```
    1) Start typing now   type into whatever is focused (default)
    2) Open Spotlight     then type the app name yourself and Enter
    3) Open a terminal    wait for its prompt, then type
    b) back to the menu
```

Option 2 just opens the launcher (Spotlight on macOS, the Win+R box on Windows,
the Activities search on Linux) and hands straight over, so you type the app name
yourself and watch it happen. Option 3 opens a terminal and waits for its prompt.
Either way you are live-typing the moment it is done.

```
  Live typing. Everything you type goes to the host.
  Ctrl-] ends the session; Ctrl-C is sent to the host, not here.
```

Letters, digits, symbols, Enter, Tab, Backspace, Escape, the arrow keys,
Home/End/Page keys, Delete, Insert and F1–F4 are all relayed, as are Ctrl
combinations — including **Ctrl-C, which goes to the target's shell rather than
interrupting ZeroFlip**. That is the point, and it is why the way out is
**Ctrl-]** (the long-standing telnet and ssh convention), which sits just above
the relayed Ctrl range so it can never be mistaken for a key meant for the host.

There is no local echo: what you type appears on the target, not here. A key the
keymap cannot represent is dropped rather than guessed at — sending the wrong key
into someone's shell is worse than sending none.

The session is recorded in the send log as `(live typing)` with a keystroke
count. As with payloads, **what you typed is never recorded** — only that a
session happened and how long it was.

From a shell, without the menu:

```bash
sudo ./livetype.py            # Ctrl-] to stop
```

## Presets

Picking a target and hunting for a payload every time gets old when you are
running the same thing repeatedly. A preset remembers both under a name, so
firing is one keypress:

```
  Presets (pick a number to fire it):
    1) Mac hello              macos    any/demo_hello.txt
    2) Mac terminal           macos    any/demo_terminal_hello.txt  [15ms/key]

  n) new preset    d) delete one    b) back
```

**BadUSB → Presets**, then a number — it fires immediately, with that preset's
target and timing. `n` adds one by asking for the target, the payload and a name;
`d` removes one.

From a shell, so no menu at all:

```bash
sudo ./zeroflip_badusb.py --preset "Mac terminal"
./zeroflip_badusb.py --list-presets
```

A preset can also carry a `key_delay`, which overrides the payload's own pacing —
handy when the same payload needs to be slower on one machine than another.

Presets are stored in `/var/lib/zeroflip/badusb-presets.json`, outside the repo,
for the same reason payloads you create are: they belong to the device. Payload
paths are stored relative to `payloads/`, so a preset still resolves if the repo
is cloned elsewhere. If a preset's payload is later deleted, it is listed as
`PAYLOAD MISSING` rather than failing when you fire it.

## Creating a payload

**BadUSB → Create a payload** writes one for you from a few questions:

1. **Target OS** — which machine the payload is for, defaulting to the one
   currently selected.
2. **Application to open** — a list drawn from that target's profile (Terminal,
   TextEdit, Safari… on macOS; PowerShell, Notepad, Explorer… on Windows), plus
   *none* to type wherever the cursor already is, or *other* to name one yourself.
3. **What to type** — a line at a time, with an empty line to finish, so a
   payload can type several lines (each becomes a `STRING`, with an `ENTER`
   after it if you ask for one). Finishing straight away types nothing, which is
   how you build a payload that only opens an application.
4. **How fast** — the milliseconds between characters, and how long to wait for
   the application to open.
5. **Name and description** for the header.

It then shows the payload it would write, with its keystroke count, and saves it
only once you agree.

You can leave at any point: `b` steps back a question — and `b` at the first
question returns to the menu — while Ctrl-C or Ctrl-D leaves immediately.
Nothing is written unless you confirm the save.

Two things it decides for you:

- Choosing the target's own terminal emits the portable `TERMINAL` command rather
  than `LAUNCHER Terminal`, so the payload is saved to `any/` and works on every
  target. Choosing any other application ties it to that OS, so it is saved under
  that target's folder.
- The payload is **compiled before anything is written**, so a character the
  keymap cannot type (an accented letter, say) is reported instead of being saved
  as a payload that fails at the worst moment.

`builder.py` also has `--list-apps TARGET` for scripting.

**Payloads you create stay on your own device.** They are written alongside the
demos but are deliberately not tracked by git, so they are never committed by
accident and never travel to anyone else's ZeroFlip — each device builds up its
own set. The flip side is that they are not backed up either: copy them off
yourself if you would mind losing them. The payloads that ship with the project
are the `demo_*` ones and `any/test_charset.txt`; those are the ones held to
having a description, and each is allowlisted by name in `.gitignore`, so
adding another means adding a line there too.

## Naming payloads

A payload can describe itself with a header, and the menu shows that instead of a
bare file name:

```
REM NAME: Terminal hello
REM DESCRIPTION: Opens a terminal on any target and echoes a message
REM AUTHOR: someone
```

They are ordinary `REM` comments, so the payload stays valid DuckyScript. The
header ends at the first real command — a `REM` further down is just a comment and
cannot rename the payload. Without a header the picker falls back to the file name.

## Send log

Every live run is appended to `/var/log/zeroflip/badusb.log`, one JSON object per
line, so there is a record of what this device sent and when — useful for
accounting for authorized testing afterwards. Read it from the menu
(**View send log**) or with `--show-log`:

```
2026-01-01T12:00:00+0000  completed macos   payloads/any/demo_hello.txt  (9fc1ab6109c0, 42 events)
```

Each entry records the payload's path, a short hash of its contents, the target,
layout, event count, how the run ended (`completed`, `cancelled`, `failed`), the
device and the invoking user. It deliberately **never records the keystrokes**: a
payload's text can be sensitive, and writing it to disk would make this a
keylogger. The hash is enough to prove which version of a payload ran. Turn
logging off for a run with `--no-log`, or point it elsewhere with `--log`.

### Portable payloads

Payloads live under `payloads/`:

| Folder | Runs on |
| --- | --- |
| `any/` | all targets, by using the portable commands below |
| `linux/`, `windows/`, `macos/` | that target only |

The payload picker offers `any/` plus the selected target's own folder.

### Checking a transport: `any/test_charset.txt`

The demos are prose, so they lean on a handful of letters and carry few
capitals — `demo_hello` types 90 characters of which 10 need a modifier. That
makes a poor instrument for checking that a transport delivers *everything*.

`test_charset` types every printable key of the layout instead — all 94, plus
space — one kind per line so a wrong or missing character is easy to place:

```
abcdefghijklmnopqrstuvwxyz
ABCDEFGHIJKLMNOPQRSTUVWXYZ
0123456789
`-=[]\;',./
~_+{}|:"<>?
!@#$%^&*()
the quick brown fox jumps over a lazy dog
```

142 characters a run, 47 of them needing a modifier, and every two-state key in
both states. It closes with words rather than solid blocks because a character
immediately after a space turned out to be where losses clustered.

It types only where the cursor already is, so open an empty text editor, play
it, and compare. Comparing matters: a defect is one wrong character among 142,
and the subtlest kind — a capital arriving in lowercase, its modifier lost and
its letter kept — is easy to read straight past. Diff the result against the
payload's own `STRING` lines rather than trusting an eyeball.

Over Bluetooth it is the better of the two by some margin; see
[`badble/README.md`](../badble/README.md) for what it found.

## DuckyScript commands

| Command | Meaning |
| --- | --- |
| `REM <text>` | Comment. |
| `DELAY <ms>` | Wait this many milliseconds. |
| `DEFAULT_DELAY <ms>` | Wait this long before every following command. |
| `STRING_DELAY <ms>` | Wait this long between the characters of every following `STRING`. |
| `STRING <text>` | Type the text literally. |
| `STRINGLN <text>` | Type the text, then press Enter. |
| `REPEAT <n>` | Repeat the previous command `n` more times. |
| `ENTER`, `TAB`, `ESC`, `UP`, `F5`, … | Tap a named key. |
| `GUI r`, `CTRL ALT DELETE`, `CTRL c` | Tap a modifier + key combo. |

`GUI` is the Windows / Command / Super key. See
[`keymaps/us.py`](keymaps/us.py) for every named key and character.

These three are **portable** — they need a target and expand to suit it, so one
payload can run on all three machines:

| Command | Linux | Windows | macOS |
| --- | --- | --- | --- |
| `MOD <key>` | `CTRL <key>` | `CTRL <key>` | `GUI <key>` (Command) |
| `TERMINAL` | Activities → `terminal` | Win+R → `powershell` | Spotlight → `Terminal` |
| `LAUNCHER <text>` | Activities → text | Win+R → text | Spotlight → text |

So `MOD c` is copy everywhere, and this payload opens a terminal and runs a
command on any of the three:

```
TERMINAL
STRING echo hello
ENTER
```

## Layout

```
badusb/
  zeroflip_badusb.py   player CLI (compile a payload, send it to the device)
  duckyscript.py       payload -> HID events compiler (pure Python, testable)
  hid.py               HID report builder, device writer, LED report reader
  builder.py           guided payload creator (pure generator + wizard)
  presets.py           saved target + payload combinations
  livetype.py          relay your own keystrokes to the host
  prompt.py            console prompts shared by the wizards
  meta.py              payload NAME/DESCRIPTION header parser
  sendlog.py           audit log of what was played, and when
  keymaps/us.py        US keyboard layout (chars, named keys, modifiers)
  targets/             per-OS profiles: linux, windows, macos
  identities/          USB identities the gadget can advertise
  setup_gadget.sh      create the USB HID keyboard gadget (run as root)
  teardown_gadget.sh   remove the gadget
  zeroflip-badusb-gadget.service.in   systemd unit template for boot autostart
  payloads/            example payloads
  tests/               unit tests for the compiler (no device needed)
```

## Tests

The compiler is tested without any hardware:

```bash
cd badusb
python3 -m unittest discover -s tests -v
```
