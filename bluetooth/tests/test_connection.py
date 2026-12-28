"""Tests for naming what goes past inside a connection.

Pure tables and arithmetic, so everything here is built by hand. The packets
are the shapes a real connection produces - a feature exchange, an MTU
negotiation, a notification, a pairing step - written out rather than
captured, because a capture would be somebody's actual conversation.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import connection as c     # noqa: E402


def pdu(llid, payload=b"", nesn=False, sn=False, md=False):
    first = llid | (0x04 if nesn else 0) | (0x08 if sn else 0) | (0x10 if md else 0)
    return c.parse_header(first, len(payload), bytes(payload))


def message(cid, body):
    """An L2CAP message that starts in this packet."""
    return pdu(c.LLID_START,
               len(body).to_bytes(2, "little") + cid.to_bytes(2, "little")
               + bytes(body))


class HeaderTests(unittest.TestCase):

    def test_the_llid_comes_off_the_bottom_two_bits(self):
        self.assertEqual(pdu(c.LLID_CONTROL, b"\x00").llid, c.LLID_CONTROL)
        self.assertEqual(pdu(c.LLID_START, b"\x00").llid, c.LLID_START)
        self.assertEqual(pdu(c.LLID_CONTINUATION, b"\x00").llid,
                         c.LLID_CONTINUATION)

    def test_the_sequence_bits_are_read_without_disturbing_the_llid(self):
        parsed = pdu(c.LLID_START, b"\x01", nesn=True, sn=True, md=True)
        self.assertEqual(parsed.llid, c.LLID_START)
        self.assertTrue(parsed.next_expected)
        self.assertTrue(parsed.sequence)
        self.assertTrue(parsed.more_data)

    def test_a_length_that_does_not_match_the_body_is_refused(self):
        self.assertIsNone(c.parse_header(0x02, 9, b"\x01\x02"))

    def test_an_empty_packet_is_recognised(self):
        self.assertTrue(pdu(c.LLID_CONTINUATION).is_empty)

    def test_a_control_packet_is_not_an_empty_one(self):
        self.assertFalse(pdu(c.LLID_CONTROL, b"\x12").is_empty)


class ControlTests(unittest.TestCase):

    def test_the_control_packets_worth_recognising_are_named(self):
        for opcode, expected in ((0x02, "terminate"),
                                 (0x03, "encryption request"),
                                 (0x08, "feature request"),
                                 (0x0C, "version"),
                                 (0x14, "length request"),
                                 (0x18, "PHY update")):
            self.assertEqual(c.describe(pdu(c.LLID_CONTROL, bytes((opcode,)))),
                             expected)

    def test_an_unknown_control_opcode_is_shown_as_its_number(self):
        self.assertEqual(c.describe(pdu(c.LLID_CONTROL, b"\x7f")),
                         "control opcode 0x7f")

    def test_the_start_of_encryption_is_spotted(self):
        self.assertTrue(c.starts_encryption(pdu(c.LLID_CONTROL, b"\x05")))
        self.assertTrue(c.starts_encryption(pdu(c.LLID_CONTROL, b"\x06")))

    def test_an_ordinary_packet_does_not_start_encryption(self):
        self.assertFalse(c.starts_encryption(pdu(c.LLID_CONTROL, b"\x08")))
        self.assertFalse(c.starts_encryption(message(c.CID_ATTRIBUTE, b"\x0a\x01\x00")))

    def test_a_request_to_encrypt_is_not_yet_the_start_of_it(self):
        # LL_ENC_REQ is readable; the packets after START_ENC_RSP are not.
        self.assertFalse(c.starts_encryption(pdu(c.LLID_CONTROL, b"\x03")))


class AttributeTests(unittest.TestCase):

    def test_a_read_request_names_the_handle_it_asks_for(self):
        self.assertEqual(c.describe(message(c.CID_ATTRIBUTE, b"\x0a\x12\x00")),
                         "read request, handle 0x0012")

    def test_a_notification_names_its_handle(self):
        self.assertEqual(
            c.describe(message(c.CID_ATTRIBUTE, b"\x1b\x2a\x00\x63")),
            "notification, handle 0x002a")

    def test_an_mtu_exchange_is_named_without_inventing_a_handle(self):
        self.assertEqual(c.describe(message(c.CID_ATTRIBUTE, b"\x02\xf7\x00")),
                         "MTU request")

    def test_a_write_command_is_told_apart_from_a_write_request(self):
        self.assertEqual(c.describe(message(c.CID_ATTRIBUTE, b"\x52\x05\x00\x01")),
                         "write command, handle 0x0005")
        self.assertEqual(c.describe(message(c.CID_ATTRIBUTE, b"\x12\x05\x00\x01")),
                         "write request, handle 0x0005")

    def test_a_read_response_carries_a_value_not_a_handle(self):
        # Caught on real traffic: a read response is the value alone, so
        # reading two of its bytes as a handle invents a convincing number.
        text = c.describe(message(c.CID_ATTRIBUTE, b"\x0b\x02\x6b\x01"))
        self.assertEqual(text, "read response")
        self.assertNotIn("handle", text)

    def test_a_read_blob_response_is_the_same(self):
        self.assertEqual(c.describe(message(c.CID_ATTRIBUTE, b"\x0d\x01\x02")),
                         "read blob response")

    def test_the_request_that_asked_for_it_still_names_its_handle(self):
        self.assertEqual(c.describe(message(c.CID_ATTRIBUTE, b"\x0a\x02\x6b")),
                         "read request, handle 0x6b02")

    def test_an_unknown_attribute_opcode_is_shown_as_its_number(self):
        self.assertEqual(c.describe(message(c.CID_ATTRIBUTE, b"\x7a\x00")),
                         "attribute opcode 0x7a")

    def test_a_handle_is_read_little_endian(self):
        self.assertEqual(c.attribute_handle(b"\x0a\x34\x12"), 0x1234)

    def test_an_opcode_with_no_handle_has_none(self):
        self.assertIsNone(c.attribute_handle(b"\x02\xf7\x00"))

    def test_a_truncated_packet_has_no_handle_rather_than_a_wrong_one(self):
        self.assertIsNone(c.attribute_handle(b"\x0a\x12"))


class PairingTests(unittest.TestCase):

    def test_the_pairing_steps_are_named(self):
        for opcode, expected in ((0x01, "pairing request"),
                                 (0x03, "pairing confirm"),
                                 (0x05, "pairing failed"),
                                 (0x0C, "public key")):
            self.assertEqual(c.describe(message(c.CID_PAIRING, bytes((opcode,)))),
                             expected)

    def test_pairing_is_readable_because_it_happens_before_encryption(self):
        # The point of showing it: this is the part a sniffer can still see.
        text = c.describe(message(c.CID_PAIRING, b"\x01\x04\x00\x2d\x10\x0f"))
        self.assertEqual(text, "pairing request")


class SignallingTests(unittest.TestCase):

    def test_a_connection_parameter_update_is_named(self):
        self.assertEqual(
            c.describe(message(c.CID_SIGNALLING, b"\x12\x01\x08\x00")),
            "connection parameter update request")

    def test_an_unknown_channel_is_described_by_its_number(self):
        self.assertIn("0x0040", c.describe(message(0x0040, b"\x01")))


class ShapeTests(unittest.TestCase):

    def test_an_empty_keep_alive_says_so(self):
        self.assertEqual(c.describe(pdu(c.LLID_CONTINUATION)), "empty")

    def test_a_continuation_reports_its_size(self):
        self.assertEqual(c.describe(pdu(c.LLID_CONTINUATION, b"abcd")),
                         "continued (4 bytes)")

    def test_a_message_too_short_to_hold_an_l2cap_header_is_not_guessed_at(self):
        self.assertEqual(c.describe(pdu(c.LLID_START, b"\x04\x00")),
                         "truncated message (2 bytes)")

    def test_a_message_that_runs_past_this_packet_says_it_continues(self):
        # L2CAP says 40 bytes; only 3 are here, the rest follow.
        part = pdu(c.LLID_START, b"\x28\x00\x04\x00\x1b\x2a\x00")
        self.assertEqual(c.describe(part),
                         "notification, handle 0x002a, continues")

    def test_a_complete_message_does_not_claim_to_continue(self):
        self.assertNotIn("continues",
                         c.describe(message(c.CID_ATTRIBUTE, b"\x0a\x12\x00")))

    def test_a_reserved_llid_is_reported_rather_than_decoded(self):
        self.assertIn("reserved", c.describe(pdu(c.LLID_RESERVED, b"\x01")))


class EncryptedTests(unittest.TestCase):
    """The honesty rule: do not read names out of ciphertext."""

    def test_an_encrypted_packet_reports_only_its_size(self):
        # These bytes would decode as a read request in the clear.
        secret = message(c.CID_ATTRIBUTE, b"\x0a\x12\x00")
        self.assertEqual(c.describe(secret, encrypted=True),
                         "encrypted (7 bytes)")

    def test_an_encrypted_control_packet_is_not_named_either(self):
        self.assertEqual(c.describe(pdu(c.LLID_CONTROL, b"\x08"), encrypted=True),
                         "control, encrypted (1 bytes)")

    def test_an_empty_packet_is_still_empty_when_encrypted(self):
        # Nothing to hide in a packet with no payload.
        self.assertEqual(c.describe(pdu(c.LLID_CONTINUATION), encrypted=True),
                         "empty")

    def test_the_same_bytes_read_differently_before_and_after(self):
        packet = message(c.CID_PAIRING, b"\x01")
        self.assertNotEqual(c.describe(packet),
                            c.describe(packet, encrypted=True))


if __name__ == "__main__":
    unittest.main()
