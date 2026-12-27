# ZeroFlip BadUSB-over-Bluetooth bridge.
#
# Runs on an nRF52840 board (tested on a nice!nano) under CircuitPython.
# ZeroFlip hands it 8-byte HID keyboard reports over the USB data serial, and
# it relays them to whatever machine it is paired with as a Bluetooth keyboard.
#
# Nothing here knows about payloads or DuckyScript: the Pi still compiles those
# with duckyscript.py and builds the reports with hid.build_report(). This end
# only moves bytes, which is why every existing payload works unchanged.
#
# Protocol (see badusb/blehid.py for the other half):
#     host -> bridge   R <16 hex>   send this report
#                      P            ping
#                      D            diagnostics
#                      X            drop the connected host and advertise again
#                      S            ask the host to bond (encrypt the link)
#                      H            name the connected host (HOST ...)
#                      T            is the host listening? (PROBE ...)
#                      I            estimate the link's pace (PACE ...)
#                      C <s> <a>    scan for <s> seconds (ADV ..., SCANNED)
#                      F            forget every pairing (FORGOT)
#     bridge -> host   READY | LINK up|down | LED <2 hex> | ERR <text>
#
# Copy this, boot.py and lib/adafruit_ble/ to the board's CIRCUITPY volume.

import time

import _bleio
import usb_cdc

import adafruit_ble
from adafruit_ble.advertising.standard import ProvideServicesAdvertisement
from adafruit_ble.services.standard import BatteryService
from adafruit_ble.services.standard.device_info import DeviceInfoService
from adafruit_ble.services.standard.hid import HIDService, ReportIn, ReportOut

APPEARANCE_KEYBOARD = 961
REPORT_LEN = 8

# What the target is told it is talking to. A host that recognises a product
# may treat it differently - Windows and macOS both carry quirks for keyboards
# they know - so which keyboard this claims to be is switchable.
#
# "pnp_id" is the Device Information Service's PnP ID characteristic:
# (vendor id source, vendor id, product id, product version). Source 1 means
# the vendor id is a Bluetooth SIG company id, and Apple's is 0x004c; 0x0267
# is the Magic Keyboard's product id as it reports over Bluetooth. Those are
# Apple's identifiers, borrowed here to see how a host reacts to them.
#
# A name has to fit the advertising packet beside the flags, appearance and
# service UUID, which leaves 18 characters. Longer, and it falls back to the
# scan response, where scanners miss it and the board lists as unknown.
IDENTITIES = {
    "zeroflip": {
        "name": "ZeroFlip",
        "manufacturer": "ZeroFlip",
        "model_number": "nRF52840 bridge",
    },
    "magic-keyboard": {
        "name": "Magic Keyboard",
        "manufacturer": "Apple Inc.",
        "model_number": "A1644",
        "pnp_id": (1, 0x004C, 0x0267, 0x0100),
    },
}
IDENTITY_FILE = "/identity.txt"

# The charge to report, as a percentage. There is no battery to read: the board
# runs off the Pi's USB port. But a Bluetooth keyboard that reports no charge
# at all is the odd one out - hosts show a battery for every other one - so a
# plausible figure is part of looking like a keyboard rather than a gadget.
# High, because a keyboard anyone is using has usually been charged recently.
BATTERY_RANGE = (75, 100)

# What to ask the host for, in milliseconds, once a link is up. Real keyboards
# ask for something in this region; a host is free to refuse.
#
# A slow link does more than drag: a key press and its release land in
# different connection events, and a host that waits long enough for the
# release decides the key is held and starts repeating it - which is how
# "Hello" arrives as "Heeeeello". It also saturates the radio's send queue, so
# each report blocks for a whole interval and a payload crawls.
FAST_INTERVAL_MS = 11.25

port = usb_cdc.data
if port is None:
    # boot.py only runs at power-on, so a freshly copied boot.py needs one
    # reset before the data serial exists.
    print("ERR no data serial - reset the board so boot.py runs")
    while True:
        time.sleep(1)
port.timeout = 0
# Non-blocking in both directions. A blocking write is a trap here: the bridge
# emits LINK and LED lines whether or not ZeroFlip is listening, and with the
# default timeout of None a full transmit buffer wedges the whole loop - no
# more reports get read, and the board looks dead while appearing connected.
port.write_timeout = 0
port.reset_input_buffer()


HEX = "0123456789abcdef"


def tohex(data):
    """Bytes to a hex string.

    CircuitPython has had bytes.fromhex missing before now, and reaching for
    a method that is not there costs a board that looks merely unresponsive,
    so this does it by hand rather than trusting bytes.hex() to exist.
    """
    out = ""
    for byte in data:
        out += HEX[byte >> 4] + HEX[byte & 0x0F]
    return out


def unhex(text):
    """Decode an even-length hex string to bytes.

    CircuitPython's `bytes` has no `fromhex()` - it is a CPython-only
    classmethod - so this does it by hand. Reaching for it here cost a whole
    test session: bytes.fromhex() raises AttributeError rather than the
    ValueError the caller was catching, so every report killed code.py
    outright and the board looked merely unresponsive.
    """
    text = text.strip()
    if len(text) % 2:
        raise ValueError("odd number of hex digits")
    out = bytearray(len(text) // 2)
    for i in range(0, len(text), 2):
        out[i // 2] = int(text[i:i + 2], 16)   # ValueError on a bad digit
    return bytes(out)


def ask_for_a_fast_link():
    """Ask the host to talk to us often. It decides, and we never ask what it
    decided.

    Reading connection_interval back would wedge the bridge. The getter waits
    for the host's answer with no timeout and nothing but a Ctrl-C to break
    it, and the flag it waits on is also raised when the *host* starts an
    update - so a connection that drops mid-negotiation leaves it raised for
    good. Reading it then hangs the loop: no keystrokes, no advertising, no
    reply to a ping, and the board looking perfectly healthy. That is exactly
    what happened once this request was added.

    What the host granted shows up instead in `bridgectl.py check`, as the
    time a report takes: single-digit milliseconds on a fast link, tens on a
    slow one.

    Nothing here raises past the caller: a refused or unsupported request
    leaves a working, if sluggish, link, which beats dropping the bridge.
    """
    for connection in ble.connections:
        try:
            connection.connection_interval = FAST_INTERVAL_MS
            say("INTERVAL asked=%s" % FAST_INTERVAL_MS)
        except Exception as exc:
            say("INTERVAL refused %s" % exc)


def say(line):
    """Tell the host something, but never block waiting for it to listen."""
    if not port.connected:
        return
    try:
        port.write((line + "\n").encode())
    except Exception:
        pass


def pick_battery_level():
    """A charge to report, chosen per boot so two boards do not agree.

    random is a built-in module in the usual CircuitPython builds, but not
    something to take on trust in firmware that must not fail to start: a
    board that will not boot types nothing at all. The fallback only has to
    land in the range, not to be unpredictable.
    """
    low, high = BATTERY_RANGE
    try:
        import random
        return random.randint(low, high)
    except (ImportError, AttributeError):
        return low + (time.monotonic_ns() // 1000) % (high - low + 1)


def scan(seconds, active):
    """Listen for advertisements and report each one to the host.

    The board has its own radio and its own aerial, which is the point of
    offering it: the Pi shares one chip and one antenna between Wi-Fi and
    Bluetooth, so scanning there slows anything running over Wi-Fi.

    Raw advertising bytes go back untouched, so the host decodes a scan from
    this radio with exactly the same code as one from the Pi's.
    """
    global next_advert, on_air
    heard = 0
    # Advertising has to stop first. One radio cannot be shouting and
    # listening at once: with the advert running, start_scan comes back as
    # NRF_ERROR_BUSY (0x0011), which reads as a firmware fault rather than
    # what it is. The main loop puts the advert back when the scan ends.
    try:
        ble.stop_advertising()
    except Exception:
        pass
    on_air = False
    # minimum_rssi has a default that quietly drops weak advertisers, which
    # would make this radio disagree with the Pi's for no visible reason.
    entries = _bleio.adapter.start_scan(
        buffer_size=1024, active=active, timeout=seconds, minimum_rssi=-127)
    try:
        for entry in entries:
            heard += 1
            address = entry.address
            raw = bytes(reversed(address.address_bytes))
            dotted = ""
            for byte in raw:
                dotted += ("" if not dotted else ":") + tohex(bytes([byte]))
            say("ADV %s %d %d %d %s" % (
                dotted.upper(), address.type, entry.rssi,
                1 if entry.scan_response else 0,
                tohex(entry.advertisement_bytes)))
    finally:
        _bleio.adapter.stop_scan()
        next_advert = 0            # start advertising again without waiting
    # The count is the host's check on its own line count: say() drops output
    # when the serial buffer fills, and a scan is the one thing here that can
    # fill it.
    say("SCANNED %d" % heard)


def load_identity():
    """Return (key, fields) for the chosen identity, ZeroFlip's own by default.

    The file is written by the Pi onto CIRCUITPY, since the board's own
    filesystem is read-only to CircuitPython while a host has the drive. An
    unknown or unreadable name falls back rather than leaving the bridge
    nameless and unpairable.
    """
    key = "zeroflip"
    try:
        with open(IDENTITY_FILE) as handle:
            chosen = handle.read().strip()
        if chosen in IDENTITIES:
            key = chosen
    except OSError:
        pass
    return key, IDENTITIES[key]


identity, fields = load_identity()
NAME = fields["name"]

hid = HIDService()
battery_level = pick_battery_level()
BatteryService().level = battery_level
# Everything but the name describes the product to the host once connected.
# The defaults would otherwise name the chip and the CircuitPython build.
DeviceInfoService(**{k: v for k, v in fields.items() if k != "name"})

# The default descriptor carries a keyboard, a mouse and consumer controls.
# Keyboard usage is 0x06 on the Generic Desktop page (0x01); the "in" report
# carries keystrokes to the host and the "out" report brings lock-key state
# back, exactly as the USB gadget's two directions do.
KEYBOARD_USAGE_PAGE, KEYBOARD_USAGE = 0x01, 0x06
keyboard = None
leds_out = None
for device in hid.devices:
    if device.usage_page != KEYBOARD_USAGE_PAGE or device.usage != KEYBOARD_USAGE:
        continue
    if isinstance(device, ReportIn):
        keyboard = device
    elif isinstance(device, ReportOut):
        leds_out = device

advert = ProvideServicesAdvertisement(hid)
advert.appearance = APPEARANCE_KEYBOARD
# By default the name goes only in the scan response, a second packet that a
# scanner can miss, and then lists the board as an unknown device. Flags,
# appearance, service and this name come to 21 of the 31 bytes allowed.
advert.complete_name = NAME

ble = adafruit_ble.BLERadio()
ble.name = NAME
if ble.connected:
    for connection in ble.connections:
        connection.disconnect()
ble.start_advertising(advert)

linked = False
paired = False
leds = None
buf = ""
# Counted so a dropped keystroke can be pinned down. The USB serial has a
# fixed receive buffer, and a loop that stalls long enough lets it overflow:
# the bytes are gone before anything here sees them, which looks exactly like
# a character the host ignored. If "R" lines sent and reports counts disagree,
# the loss is on this side of the radio.
reports = 0

#: Earliest time advertising may be (re)started, so the main loop cannot
#: hammer the radio. Restarting advertising resets its state, and doing that
#: thousands of times a second would stop any central completing a connection.
next_advert = 0.0
ADVERT_RETRY = 1.0


#: True while "ZeroFlip" itself is being advertised. Not ble.advertising: see
#: advertise().
on_air = False


def advertise():
    """Make sure it is ZeroFlip being advertised, at most once a second.

    Once any host has bonded, CircuitPython advertises for its own BLE workflow
    whenever nothing is connected: no name, and an address that keeps changing,
    so a laptop lists a string of "Unknown device" entries. ble.advertising is
    True for that as well, so it must not be used to decide there is nothing to
    do. Starting our own replaces it, and is refused as "Already advertising"
    only when ours is the one running.
    """
    global next_advert, on_air
    now = time.monotonic()
    if now < next_advert:
        return
    try:
        ble.start_advertising(advert)
        on_air = True
    except Exception as exc:
        on_air = "Already advertising" in str(exc)
        if not on_air:
            say("ERR cannot advertise: %s" % exc)
    finally:
        next_advert = now + ADVERT_RETRY


def drop_hosts():
    """Disconnect whatever is connected, so another machine can pair.

    A BLE peripheral stops advertising while it holds a connection, so one
    host that connects - and reconnects the moment it is dropped - makes the
    bridge invisible to every other machine. This is the way out of that.
    """
    count = 0
    for connection in list(ble.connections):
        try:
            connection.disconnect()
            count += 1
        except Exception:
            pass
    return count


def deliver(report):
    """Send one report on the characteristic the host's protocol mode uses.

    boot_keyboard_in is assigned to, not given a .value: adafruit_ble's
    attribute hands back the characteristic's bytes, which have no .value.
    """
    if hid.protocol_mode == 0:
        hid.boot_keyboard_in = report
    else:
        keyboard.send_report(report)


PROBE_WRITES = 60

# Writes used to estimate the connection interval. More than the subscription
# probe needs, because only the occasional write waits for an event and the
# estimate is the median of those: a 60-write burst has been seen to yield a
# single wait, which is one sample to rest a typing speed on. Costs almost
# nothing, since the extra writes fill slots in events that happen anyway.
PACE_WRITES = 180

# A write that waited for a connection event is far slower than one that found
# a free slot, and cannot be quicker than the shortest interval BLE permits,
# 7.5ms; 7ms here leaves room for timing jitter. Both tests are needed.
# Without the floor a burst in which nothing waited reports its own noise as
# the interval - measured once at 0.18ms, which would pace nothing, and once
# at 3.4ms, which is below anything BLE can do. Without enough samples the
# answer rests on a single write.
MIN_WAIT_US = 7000
MIN_WAITS = 3


def time_writes(write):
    """Average microseconds per all-zero report ("no keys held")."""
    idle = bytes(REPORT_LEN)
    start = time.monotonic_ns()
    for _ in range(PROBE_WRITES):
        write(idle)
    return (time.monotonic_ns() - start) // (PROBE_WRITES * 1000)


def measure_pace():
    """Time each report in a burst, to find the connection interval.

    Several notifications fit into one connection event, so a saturated queue
    does not drain at one report per interval: most writes return at once and
    the occasional one waits for the next event. Those waits are the interval.
    That is why the average (report_us) is nothing like it - 4ms average
    against a 30ms link - and why this reports the waits separately.

    All-zero reports, so nothing is typed. This is the safe way to learn the
    interval: reading connection_interval waits on the host with no timeout
    and hung the bridge outright.
    """
    idle = bytes(REPORT_LEN)
    taken = []
    for _ in range(PACE_WRITES):
        before = time.monotonic_ns()
        keyboard.send_report(idle)
        taken.append((time.monotonic_ns() - before) // 1000)
    ranked = sorted(taken)
    median = ranked[len(ranked) // 2]
    slowest = ranked[-1]
    floor = median * 4
    if floor < MIN_WAIT_US:
        floor = MIN_WAIT_US
    waits = sorted(t for t in taken if t > floor)
    if len(waits) < MIN_WAITS:
        # Nothing here waited for an event, so this burst says nothing about
        # the interval. Better to admit that than to invent a figure.
        return median, slowest, None, len(waits)
    return median, slowest, waits[len(waits) // 2], len(waits)


def write_boot(report):
    hid.boot_keyboard_in = report


def read_remote(connection, service, characteristic):
    """Read a text characteristic from the connected host, or "?"."""
    wanted = _bleio.UUID(characteristic)
    try:
        found = connection._bleio_connection.discover_remote_services(
            (_bleio.UUID(service),))
        for svc in found:
            for char in svc.characteristics:
                if char.uuid == wanted:
                    text = bytes(char.value).decode("utf-8")
                    return text.replace("\n", " ").strip("\x00 ") or "?"
    except Exception as exc:
        return "?(%s)" % exc
    return "?"


while True:
  try:
    # --- connection state, reported as it changes ---
    # Keyed on the connection list, not ble.connected. The two have been seen
    # to disagree - connected True with the list empty - and believing
    # "connected" then stopped the bridge advertising, so nothing could reach
    # it again and only a restart brought it back. Everything else in this
    # loop works off the list, so if it is empty there is nothing to type to.
    now_linked = bool(ble.connections)
    if now_linked != linked:
        linked = now_linked
        say("LINK up" if linked else "LINK down")
        if linked:
            ask_for_a_fast_link()

    # Whether the link got as far as being encrypted, which tells a pairing
    # that failed from a host that never got that far.
    now_paired = any(c.paired for c in ble.connections)
    if now_paired != paired:
        paired = now_paired
        say("PAIRED yes" if paired else "PAIRED no")

    # Advertise whenever nothing is connected, rather than only just after a
    # disconnect: a start_advertising() that failed once would otherwise leave
    # the bridge silent and unreachable for good.
    if ble.connections:
        on_air = False
    else:
        advertise()

    # --- lock-key state the paired host sends back ---
    if linked and leds_out is not None:
        try:
            out = leds_out.report
        except Exception:
            out = None
        if out and out[0] != leds:
            leds = out[0]
            say("LED %02X" % leds)

    # --- commands from ZeroFlip ---
    waiting = port.in_waiting
    if waiting:
        buf += port.read(waiting).decode("utf-8", "replace")
    while "\n" in buf:
        line, _, buf = buf.partition("\n")
        line = line.strip()
        if not line:
            continue
        head = line[0].upper()
        if head == "P":
            say("READY" if linked else "LINK down")
        elif head == "D":
            # Diagnostics. protocol_mode 0 is Boot, 1 is Report; a host that
            # chose Boot ignores the report-protocol characteristic entirely,
            # which looks exactly like keystrokes vanishing.
            try:
                mode = hid.protocol_mode
            except Exception as exc:
                mode = "err:%s" % exc
            bonds = []
            for connection in ble.connections:
                try:
                    bonds.append("1" if connection.paired else "0")
                except Exception as exc:
                    bonds.append("?%s" % exc)
            say("DIAG mode=%s id=%s linked=%s conns=%d adv=%s paired=%s "
                "out=%s kbd=%s batt=%d name=%s" % (
                    mode, identity, linked, len(ble.connections), on_air,
                    ",".join(bonds) if bonds else "-",
                    leds_out is not None, keyboard is not None,
                    battery_level, NAME))
        elif head == "H":
            # "Connected" does not say to what: any bonded phone or laptop in
            # range can take the slot. The host's own name settles it.
            if not ble.connections:
                say("HOST none")
            for connection in ble.connections:
                say("HOST name=%s | maker=%s | model=%s" % (
                    read_remote(connection, 0x1800, 0x2A00),
                    read_remote(connection, 0x180A, 0x2A29),
                    read_remote(connection, 0x180A, 0x2A24)))
        elif head == "T":
            # The stack drops a report without any error if the host has not
            # subscribed, and offers no way to ask. But a subscribed write
            # waits for the radio and a dropped one returns at once, so the
            # time taken gives it away. The boot characteristic is the
            # control: hosts in report mode do not subscribe to it.
            if not linked:
                say("PROBE not connected")
            else:
                say("PROBE report_us=%d boot_us=%d" % (
                    time_writes(keyboard.send_report), time_writes(write_boot)))
        elif head == "C":
            # Not while a host is connected: one radio cannot give a keyboard
            # link its timing and chase advertisements at the same time, and
            # a stuttering keyboard is a worse trade than a refused scan.
            if linked:
                say("ERR scanning would disturb the connected host")
                continue
            parts = line[1:].split()
            try:
                seconds = float(parts[0]) if parts else 5.0
                active = len(parts) > 1 and parts[1] == "1"
            except ValueError:
                say("ERR bad scan arguments: %s" % line[1:].strip())
                continue
            if seconds <= 0 or seconds > 120:
                say("ERR scan length must be 1 to 120 seconds")
                continue
            try:
                scan(seconds, active)
            except Exception as exc:
                say("ERR scan failed: %s" % exc)
        elif head == "I":
            if not linked:
                say("PACE not connected")
            else:
                median, slowest, wait, count = measure_pace()
                if wait is None:
                    say("PACE med_us=%d max_us=%d waits=%d of %d inconclusive"
                        % (median, slowest, count, PACE_WRITES))
                else:
                    say("PACE med_us=%d max_us=%d wait_us=%d waits=%d of %d" % (
                        median, slowest, wait, count, PACE_WRITES))
        elif head == "S":
            # Ask the central to bond. Normally the host starts this when it
            # first reads an HID service, but a connection that came up
            # without it stays unencrypted, and Windows then declines to
            # subscribe to the report characteristic at all.
            if not ble.connections:
                say("ERR nothing connected")
            for connection in ble.connections:
                try:
                    if connection.paired:
                        say("SECURE already paired")
                    else:
                        connection.pair(bond=True)
                        say("SECURE paired=%s" % connection.paired)
                except Exception as exc:
                    say("ERR pair failed: %s" % exc)
        elif head == "F":
            # Clears this side only: each host must remove "ZeroFlip" too, or
            # it will keep offering a key the board no longer has.
            drop_hosts()
            _bleio.adapter.erase_bonding()
            say("FORGOT")
        elif head == "X":
            dropped = drop_hosts()
            advertise()
            say("DROPPED %d" % dropped)
        elif head == "R":
            body = line[1:].strip()
            try:
                report = unhex(body)
            except Exception as exc:
                say("ERR bad hex %r: %s" % (body, exc))
                continue
            if len(report) != REPORT_LEN:
                say("ERR report is %d bytes, want %d" % (len(report), REPORT_LEN))
                continue
            if not linked:
                say("ERR not connected")
                continue
            # Route by protocol mode. In Boot Protocol the host only watches
            # the boot keyboard characteristic; sending to the report one
            # succeeds locally and goes nowhere, which is the quietest
            # possible failure.
            try:
                deliver(report)
            except Exception as exc:
                say("ERR send failed: %s" % exc)
        else:
            say("ERR unknown command: %s" % line)

    time.sleep(0.001)
  except Exception as exc:
    # Report it and carry on. A bridge that keeps advertising through a
    # glitch is worth far more than one that exits cleanly.
    try:
        say("ERR loop: %s" % exc)
    except Exception:
        pass
    time.sleep(0.1)
