"""Choose how keystrokes reach the target: the USB gadget, or Bluetooth.

ZeroFlip can type into a machine two ways. Cabled, the Pi's own USB port
becomes a keyboard and `hid.HIDKeyboard` writes reports to /dev/hidg0. Over the
air, an nRF52840 bridge board on the end of a serial link advertises itself as
a Bluetooth keyboard and `blehid.BLEKeyboard` hands the same reports to it.

The two classes deliberately present the same surface - same constructor shape,
same context manager, same `tap()` and `read_leds()` - which is what lets every
payload, keymap, target profile and preset work unchanged either way. This is
the only place that knows there is a choice at all, so the players stay free of
transport-specific branching beyond asking for one by name.

The two are mutually exclusive in hardware, not just here: driving the bridge
needs the Pi's USB port in host mode, and the keyboard gadget needs it in
peripheral mode, which is a boot-time setting. See badble/module.sh.
"""
import os

USB = "usb"
BLE = "ble"
CHOICES = (USB, BLE)

#: What each transport is called in help text and the send log.
LABELS = {
    USB: "USB HID gadget",
    BLE: "Bluetooth keyboard (bridge board)",
}


class TransportError(Exception):
    """The chosen transport is missing or not ready to type.

    `blehid.BLEError` derives from this, so a caller catches one type whether
    the trouble was a missing gadget device, an absent bridge, or a bridge
    that never reported a Bluetooth connection.
    """


def open_keyboard(transport, device="/dev/hidg0", bridge=None, wait=10.0,
                  press_delay=0.005, report_gap=None):
    """Return a keyboard for `transport`, ready to be used as a context manager.

    Nothing is opened yet: the returned object connects on `__enter__`, exactly
    as the USB transport always has. Raises TransportError if the hardware this
    transport needs plainly is not there, so the caller can report that rather
    than failing part-way through a payload.

    `report_gap` only means anything over Bluetooth, where reports have to be
    spaced out for the host to keep all of them; None takes the default. A
    cable needs no such spacing, so the USB transport does not take it.
    """
    if transport == USB:
        from hid import HIDKeyboard
        if not os.path.exists(device):
            raise TransportError(
                "HID device %s not found. Run badusb/setup_gadget.sh first, and "
                "plug the Pi's USB data port into the target." % device)
        return HIDKeyboard(device, press_delay=press_delay)

    if transport == BLE:
        try:
            import blehid
        except ImportError as exc:          # pragma: no cover - import guard
            raise TransportError(
                "cannot load the Bluetooth transport: %s" % exc)
        port = bridge or blehid.DEFAULT_PORT
        if not os.path.exists(port):
            raise TransportError(
                "no Bluetooth bridge at %s. Plug the nice!nano into the Pi's USB "
                "port and check BadBLE > Bridge status.\n"
                "If the board is plugged in but the port is missing, the Pi's USB "
                "port may still be in gadget mode - BadBLE > Enable USB host mode."
                % port)
        gap = (blehid.DEFAULT_REPORT_GAP if report_gap is None else report_gap)
        return blehid.BLEKeyboard(port=port, press_delay=press_delay,
                                  connect_timeout=wait, report_gap=gap)

    raise TransportError(
        "unknown transport %r (choose from: %s)" % (transport, ", ".join(CHOICES)))


def describe(transport, device="/dev/hidg0", bridge=None):
    """One line naming the transport and the path it uses, for the send log."""
    if transport == BLE:
        return bridge or "bridge"
    return device
