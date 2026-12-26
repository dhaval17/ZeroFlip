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
#     bridge -> host   READY | LINK up|down | LED <2 hex> | ERR <text>
#
# Copy this, boot.py and lib/adafruit_ble/ to the board's CIRCUITPY volume.

import time

import usb_cdc

import adafruit_ble
from adafruit_ble.advertising.standard import ProvideServicesAdvertisement
from adafruit_ble.services.standard.device_info import DeviceInfoService
from adafruit_ble.services.standard.hid import HIDService, ReportIn, ReportOut

NAME = "ZeroFlip"
APPEARANCE_KEYBOARD = 961
REPORT_LEN = 8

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


def say(line):
    """Tell the host something, but never block waiting for it to listen."""
    if not port.connected:
        return
    try:
        port.write((line + "\n").encode())
    except Exception:
        pass


hid = HIDService()
DeviceInfoService(manufacturer="ZeroFlip", model_number="nRF52840 bridge")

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

ble = adafruit_ble.BLERadio()
ble.name = NAME
if ble.connected:
    for connection in ble.connections:
        connection.disconnect()
ble.start_advertising(advert)

linked = False
leds = None
buf = ""

#: Earliest time advertising may be (re)started, so the main loop cannot
#: hammer the radio. Restarting advertising resets its state, and doing that
#: thousands of times a second would stop any central completing a connection.
next_advert = 0.0
ADVERT_RETRY = 1.0


def advertise():
    """Advertise if nothing is connected, at most once a second."""
    global next_advert
    now = time.monotonic()
    if now < next_advert:
        return
    try:
        if ble.advertising:
            return
        ble.start_advertising(advert)
    except Exception as exc:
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


while True:
  try:
    # --- connection state, reported as it changes ---
    if ble.connected != linked:
        linked = ble.connected
        say("LINK up" if linked else "LINK down")

    # Advertise whenever nothing is connected, rather than only just after a
    # disconnect: a start_advertising() that failed once would otherwise leave
    # the bridge silent and unreachable for good.
    if not linked:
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
            say("DIAG mode=%s linked=%s conns=%d adv=%s boot_in=%s kbd=%s" % (
                mode, linked, len(ble.connections), ble.advertising,
                hid.boot_keyboard_in is not None, keyboard is not None))
        elif head == "X":
            dropped = drop_hosts()
            advertise()
            say("DROPPED %d" % dropped)
        elif head == "R":
            body = line[1:].strip()
            try:
                report = bytes.fromhex(body)
            except ValueError:
                say("ERR bad hex: %s" % body)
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
                mode = hid.protocol_mode
            except Exception:
                mode = 1
            try:
                if mode == 0 and hid.boot_keyboard_in is not None:
                    hid.boot_keyboard_in.value = report
                else:
                    keyboard.send_report(report)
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
