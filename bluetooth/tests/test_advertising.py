"""Tests for the advertising decoder, against bytes a radio really sends."""
import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import advertising as ad  # noqa: E402


def record(ad_type, payload):
    """Build one length-tagged record, as a radio lays it out."""
    return bytes([len(payload) + 1, ad_type]) + payload


def padded(*records):
    """Join records and pad to 31 bytes with zeros, as an advertisement is."""
    joined = b"".join(records)
    return joined + bytes(31 - len(joined))


# The bridge board's own advertisement, from a btmon capture: flags, the HID
# service, keyboard appearance, and the name in the main packet.
KEYBOARD_ADVERT = padded(
    record(ad.FLAGS, b"\x06"),
    record(ad.UUID16_COMPLETE, struct.pack("<H", 0x1812)),
    record(ad.APPEARANCE, struct.pack("<H", 0x03C1)),
    record(ad.COMPLETE_NAME, b"Magic Keyboard"),
)


class ParseTests(unittest.TestCase):

    def test_splits_a_real_advertisement(self):
        records = ad.parse(KEYBOARD_ADVERT)
        self.assertEqual([r.type for r in records],
                         [ad.FLAGS, ad.UUID16_COMPLETE, ad.APPEARANCE,
                          ad.COMPLETE_NAME])
        self.assertEqual(records[-1].data, b"Magic Keyboard")

    def test_zero_padding_ends_it(self):
        # Every advertisement is padded to 31 bytes; the padding is not a
        # record and must not be read as one.
        self.assertEqual(len(ad.parse(KEYBOARD_ADVERT)), 4)

    def test_a_truncated_record_keeps_what_came_before(self):
        # A scanner that raised here would stop on the first odd device in
        # the room, which is the opposite of what a scanner is for.
        broken = record(ad.FLAGS, b"\x06") + bytes([20, ad.COMPLETE_NAME, 65])
        records = ad.parse(broken)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].type, ad.FLAGS)

    def test_nothing_at_all(self):
        self.assertEqual(ad.parse(b""), [])
        self.assertEqual(ad.parse(bytes(31)), [])

    def test_an_unknown_type_is_shown_as_its_number(self):
        records = ad.parse(record(0x2B, b"\x01"))
        self.assertEqual(records[0].name, "type 0x2b")


class DescribeTests(unittest.TestCase):

    def test_the_keyboard_advertisement(self):
        got = ad.describe(KEYBOARD_ADVERT)
        self.assertEqual(got["name"], "Magic Keyboard")
        self.assertTrue(got["name_complete"])
        self.assertEqual(got["appearance"], "keyboard")
        self.assertEqual(got["services"], [0x1812])
        self.assertIn("LE general discoverable", got["flags"])
        self.assertIn("BR/EDR not supported", got["flags"])

    def test_a_short_name_is_marked_as_one(self):
        got = ad.describe(record(ad.SHORT_NAME, b"Magic"))
        self.assertEqual(got["name"], "Magic")
        self.assertFalse(got["name_complete"])
        self.assertTrue(ad.summary(got).startswith("Magic..."))

    def test_no_name_is_absent_rather_than_empty(self):
        # A device whose name is only in its scan response looks nameless to
        # a passive scan, and the caller has to be able to tell.
        got = ad.describe(record(ad.FLAGS, b"\x06"))
        self.assertNotIn("name", got)

    def test_tx_power_is_signed(self):
        got = ad.describe(record(ad.TX_POWER, b"\xf4"))
        self.assertEqual(got["tx_power"], -12)

    def test_an_unknown_company_keeps_its_number(self):
        got = ad.describe(record(ad.MANUFACTURER, b"\x34\x12rest"))
        self.assertEqual(got["company_id"], 0x1234)
        self.assertEqual(got["company"], "company 0x1234")
        self.assertEqual(got["manufacturer_data"], b"rest")


class BeaconTests(unittest.TestCase):

    def _ibeacon(self, uuid=b"\x11" * 16, major=1, minor=2, power=-59):
        payload = (b"\x4c\x00\x02\x15" + uuid
                   + struct.pack(">HHb", major, minor, power))
        return record(ad.MANUFACTURER, payload)

    def test_ibeacon(self):
        got = ad.describe(self._ibeacon(major=7, minor=9))
        beacon = got["ibeacon"]
        self.assertEqual(beacon["major"], 7)
        self.assertEqual(beacon["minor"], 9)
        self.assertEqual(beacon["tx_power"], -59)
        self.assertEqual(beacon["uuid"],
                         "11111111-1111-1111-1111-111111111111")
        self.assertIn("iBeacon", ad.summary(got))

    def test_apples_other_formats_are_left_alone(self):
        # Apple puts Continuity and handoff traffic down the same pipe; only
        # the frame tagged 0x02 with 21 bytes is a beacon.
        got = ad.describe(record(ad.MANUFACTURER, b"\x4c\x00\x10\x05abcd"))
        self.assertEqual(got["company"], "Apple")
        self.assertNotIn("ibeacon", got)

    def test_eddystone_url(self):
        frame = b"\x10\xf4\x01example\x00"       # https://www.example.com/
        got = ad.describe(record(ad.SERVICE_DATA_16,
                                 struct.pack("<H", 0xFEAA) + frame))
        self.assertEqual(got["eddystone"]["url"], "https://www.example.com/")
        self.assertIn("Eddystone", ad.summary(got))

    def test_eddystone_telemetry(self):
        frame = b"\x20\x00" + struct.pack(">HhII", 3000, 256 * 21, 42, 1200)
        got = ad.describe(record(ad.SERVICE_DATA_16,
                                 struct.pack("<H", 0xFEAA) + frame))
        telemetry = got["eddystone"]
        self.assertEqual(telemetry["battery_mv"], 3000)
        self.assertAlmostEqual(telemetry["temperature_c"], 21.0)
        self.assertEqual(telemetry["adverts"], 42)
        self.assertAlmostEqual(telemetry["uptime_s"], 120.0)

    def test_service_data_that_is_not_eddystone(self):
        got = ad.describe(record(ad.SERVICE_DATA_16,
                                 struct.pack("<H", 0x180F) + b"\x5a"))
        self.assertEqual(got["service_data"][0x180F], b"\x5a")
        self.assertNotIn("eddystone", got)


class SummaryTests(unittest.TestCase):

    def test_names_the_services_it_knows(self):
        self.assertIn("Human Interface Device", ad.summary(
            ad.describe(KEYBOARD_ADVERT)))

    def test_an_empty_advertisement_summarises_to_nothing(self):
        self.assertEqual(ad.summary(ad.describe(bytes(31))), "")


if __name__ == "__main__":
    unittest.main()
