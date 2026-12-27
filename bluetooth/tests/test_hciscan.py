"""Tests for the HCI event reader, against bytes a controller really sends.

The socket half needs a radio and root; the parsing half is where the
fiddly work is, and it is all driven from captured bytes here.
"""
import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import hciscan  # noqa: E402


def one_report(address=b"\xff\xee\xdd\xcc\xbb\xaa", event_type=0x00,
               address_type=0x01, data=b"\x02\x01\x06", rssi=-64):
    """One report's worth of an LE Advertising Report payload."""
    return (bytes([event_type, address_type]) + address
            + bytes([len(data)]) + data + struct.pack("b", rssi))


def advertising_event(*reports):
    """A whole HCI event packet carrying these reports."""
    params = bytes([hciscan.SUBEVT_LE_ADVERTISING_REPORT, len(reports)])
    params += b"".join(reports)
    return bytes([hciscan.HCI_EVENT_PKT, hciscan.EVT_LE_META,
                  len(params)]) + params


class AddressTests(unittest.TestCase):

    def test_bytes_come_back_least_significant_first(self):
        # The controller hands the address over backwards, which is the kind
        # of thing that looks right until you compare it with a scanner.
        self.assertEqual(
            hciscan.format_address(b"\xff\xee\xdd\xcc\xbb\xaa"),
            "AA:BB:CC:DD:EE:FF")


class ReportParsingTests(unittest.TestCase):

    def test_one_report(self):
        reports = hciscan.reports_from(advertising_event(one_report()))
        self.assertEqual(len(reports), 1)
        report = reports[0]
        self.assertEqual(report.address, "AA:BB:CC:DD:EE:FF")
        self.assertEqual(report.rssi, -64)
        self.assertEqual(report.data, b"\x02\x01\x06")
        self.assertEqual(report.kind, "connectable")
        self.assertEqual(report.addressing, "random")
        self.assertFalse(report.is_scan_response)

    def test_several_reports_in_one_event(self):
        # The controller batches them, and missing the later ones would drop
        # devices silently.
        event = advertising_event(
            one_report(address=b"\x01\x00\x00\x00\x00\x00", rssi=-40),
            one_report(address=b"\x02\x00\x00\x00\x00\x00", rssi=-50),
            one_report(address=b"\x03\x00\x00\x00\x00\x00", rssi=-60))
        reports = hciscan.reports_from(event)
        self.assertEqual([r.rssi for r in reports], [-40, -50, -60])
        self.assertEqual(reports[2].address, "00:00:00:00:00:03")

    def test_a_scan_response_is_marked(self):
        reports = hciscan.reports_from(
            advertising_event(one_report(event_type=0x04)))
        self.assertTrue(reports[0].is_scan_response)
        self.assertEqual(reports[0].kind, "scan response")

    def test_an_empty_advertisement_is_still_a_report(self):
        # A device can advertise nothing at all and still be worth listing.
        reports = hciscan.reports_from(advertising_event(one_report(data=b"")))
        self.assertEqual(reports[0].data, b"")

    def test_a_truncated_event_keeps_the_complete_reports(self):
        event = advertising_event(one_report(rssi=-40), one_report(rssi=-50))
        reports = hciscan.reports_from(event[:-4])
        self.assertEqual([r.rssi for r in reports], [-40])

    def test_a_count_that_lies_does_not_raise(self):
        params = bytes([hciscan.SUBEVT_LE_ADVERTISING_REPORT, 5]) + one_report()
        packet = bytes([hciscan.HCI_EVENT_PKT, hciscan.EVT_LE_META,
                        len(params)]) + params
        self.assertEqual(len(hciscan.reports_from(packet)), 1)


class OtherEventTests(unittest.TestCase):

    def test_events_that_are_not_advertisements_are_ignored(self):
        packet = bytes([hciscan.HCI_EVENT_PKT, hciscan.EVT_CMD_COMPLETE, 4,
                        1, 0x0C, 0x20, 0x00])
        self.assertEqual(hciscan.reports_from(packet), [])

    def test_a_different_le_subevent_is_ignored(self):
        params = bytes([0x01, 0x00])          # LE Connection Complete
        packet = bytes([hciscan.HCI_EVENT_PKT, hciscan.EVT_LE_META,
                        len(params)]) + params
        self.assertEqual(hciscan.reports_from(packet), [])

    def test_rubbish_is_ignored(self):
        for packet in (b"", b"\x04", b"\x01\x02\x03", bytes(20)):
            self.assertEqual(hciscan.reports_from(packet), [])

    def test_command_status_is_read_so_a_refusal_can_be_reported(self):
        # A refused scan produces no advertisements, which otherwise looks
        # exactly like an empty room.
        ok = bytes([hciscan.HCI_EVENT_PKT, hciscan.EVT_CMD_COMPLETE, 4,
                    1, 0x0C, 0x20, 0x00])
        refused = bytes([hciscan.HCI_EVENT_PKT, hciscan.EVT_CMD_COMPLETE, 4,
                         1, 0x0C, 0x20, 0x0C])
        self.assertEqual(hciscan.command_status(ok), 0x00)
        self.assertEqual(hciscan.command_status(refused), 0x0C)
        self.assertIsNone(hciscan.command_status(b"\x04\x3e\x02\x02\x00"))


class FilterTests(unittest.TestCase):
    """The socket filter the kernel accepts, down to its padding."""

    def test_it_is_the_size_the_kernel_demands(self):
        # struct hci_filter pads to 16; a 14-byte one is refused with EINVAL
        # and no explanation. That cost a scan that would not start.
        packed = hciscan.filter_bytes((hciscan.EVT_LE_META,))
        self.assertEqual(len(packed), 16)

    def test_the_le_meta_bit_lands_in_the_second_word(self):
        packed = hciscan.filter_bytes((hciscan.EVT_LE_META,))
        _, low, high, _ = struct.unpack("<LLLH", packed[:14])
        self.assertEqual(low, 0)
        self.assertEqual(high, 1 << 30)       # event 0x3E is bit 62 of 64

    def test_command_events_land_in_the_first_word(self):
        packed = hciscan.filter_bytes(
            (hciscan.EVT_CMD_COMPLETE, hciscan.EVT_CMD_STATUS))
        _, low, high, _ = struct.unpack("<LLLH", packed[:14])
        self.assertEqual(low, (1 << 14) | (1 << 15))
        self.assertEqual(high, 0)

    def test_it_asks_for_event_packets(self):
        packed = hciscan.filter_bytes((hciscan.EVT_LE_META,))
        type_mask = struct.unpack("<L", packed[:4])[0]
        self.assertEqual(type_mask, 1 << hciscan.HCI_EVENT_PKT)


class BdAddrTests(unittest.TestCase):
    """sysfs has no address file on this Pi, so the controller is asked."""

    def _reply(self, status=0x00, address=b"\xff\xee\xdd\xcc\xbb\xaa"):
        params = bytes([1, 0x09, 0x10, status]) + address
        return bytes([hciscan.HCI_EVENT_PKT, hciscan.EVT_CMD_COMPLETE,
                      len(params)]) + params

    def test_it_reads_the_address_past_the_opcode_and_status(self):
        self.assertEqual(hciscan.bd_addr_from_reply(self._reply()),
                         "AA:BB:CC:DD:EE:FF")

    def test_a_failed_command_gives_nothing(self):
        self.assertIsNone(hciscan.bd_addr_from_reply(self._reply(status=0x12)))

    def test_a_truncated_reply_gives_nothing(self):
        self.assertIsNone(hciscan.bd_addr_from_reply(self._reply()[:-3]))

    def test_other_events_are_not_mistaken_for_it(self):
        self.assertIsNone(hciscan.bd_addr_from_reply(
            advertising_event(one_report())))

    def test_the_read_bd_addr_opcode(self):
        # 0x1009 in a btmon trace: OGF 0x04, OCF 0x09.
        self.assertEqual(hciscan.opcode(hciscan.OGF_INFO_PARAM,
                                        hciscan.OCF_READ_BD_ADDR), 0x1009)


class OpcodeTests(unittest.TestCase):

    def test_le_scan_enable_opcode(self):
        # OGF 0x08, OCF 0x0C is 0x200C, as it appears in a btmon trace.
        self.assertEqual(
            hciscan.opcode(hciscan.OGF_LE_CTL, hciscan.OCF_SET_SCAN_ENABLE),
            0x200C)

    def test_le_scan_parameters_opcode(self):
        self.assertEqual(
            hciscan.opcode(hciscan.OGF_LE_CTL,
                           hciscan.OCF_SET_SCAN_PARAMETERS),
            0x200B)


if __name__ == "__main__":
    unittest.main()
