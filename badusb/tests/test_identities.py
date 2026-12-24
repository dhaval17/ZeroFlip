"""Tests for the USB identity files the gadget advertises.

A malformed identity is only noticed when a host refuses to recognise the
device, which is a slow way to find a typo - so check the shipped files here.
"""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IDENTITY_DIR = os.path.join(HERE, "identities")
SETUP = os.path.join(HERE, "setup_gadget.sh")

HEX_ID = re.compile(r"^0x[0-9a-fA-F]{4}$")
REQUIRED = ("DESCRIPTION", "VENDOR_ID", "PRODUCT_ID", "MANUFACTURER", "PRODUCT")


def read_identity(path):
    """Parse an identity file the same way setup_gadget.sh does."""
    values = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            key, sep, value = line.partition("=")
            if sep:
                values.setdefault(key.strip(), value.strip())
    return values


def identity_files():
    return sorted(fn for fn in os.listdir(IDENTITY_DIR) if fn.endswith(".conf"))


class IdentityFileTests(unittest.TestCase):
    def test_there_is_at_least_a_default_and_a_template(self):
        names = identity_files()
        self.assertIn("zeroflip.conf", names)
        self.assertIn("template.conf", names)

    def test_every_identity_has_the_required_fields(self):
        for fn in identity_files():
            values = read_identity(os.path.join(IDENTITY_DIR, fn))
            for key in REQUIRED:
                self.assertIn(key, values, "%s is missing %s" % (fn, key))

    def test_ids_are_four_digit_hex(self):
        for fn in identity_files():
            values = read_identity(os.path.join(IDENTITY_DIR, fn))
            for key in ("VENDOR_ID", "PRODUCT_ID"):
                self.assertRegex(values[key], HEX_ID, "%s: %s" % (fn, key))

    def test_strings_are_ascii(self):
        # USB string descriptors here are written as plain bytes; anything
        # outside ASCII risks being mangled by the host.
        for fn in identity_files():
            values = read_identity(os.path.join(IDENTITY_DIR, fn))
            for key in ("MANUFACTURER", "PRODUCT", "DESCRIPTION"):
                values[key].encode("ascii")  # raises if it is not

    def test_optional_bcd_device_is_hex_when_present(self):
        for fn in identity_files():
            values = read_identity(os.path.join(IDENTITY_DIR, fn))
            if "BCD_DEVICE" in values:
                self.assertRegex(values["BCD_DEVICE"], HEX_ID, fn)


class SerialNumberTests(unittest.TestCase):
    """The serial must be stable, or every boot looks like a new keyboard."""

    def test_setup_does_not_build_a_serial_from_the_clock(self):
        # The old bug: echo "zeroflip-$(date +%s)" > .../serialnumber, which
        # gave the host a different keyboard to remember on every boot.
        with open(SETUP, encoding="utf-8") as f:
            script = f.read()
        self.assertNotIn("date +%s", script)

    def test_setup_derives_the_serial_from_machine_id(self):
        with open(SETUP, encoding="utf-8") as f:
            script = f.read()
        self.assertIn("/etc/machine-id", script)

    def test_the_machine_id_is_hashed_rather_than_sent_as_is(self):
        # The machine id identifies this host and is meant to stay on it, while
        # a USB serial is read by every machine the device is plugged into.
        with open(SETUP, encoding="utf-8") as f:
            script = f.read()
        self.assertIn("sha256sum", script)
        self.assertIn("zeroflip-badusb:", script)  # salted, not a bare hash


if __name__ == "__main__":
    unittest.main()
