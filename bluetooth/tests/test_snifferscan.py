"""Tests for scanning with a board running nRF Sniffer firmware.

Nothing here came off the air: every frame is built by hand from made-up
addresses, because a captured advertisement names a real device belonging to
whoever was in the room.

The layout these pin down was read off a real board, and one detail is not in
Nordic's published description: the firmware leaves a byte between a PDU's
header and its payload. Decoding without it shifts every address by one byte
and quietly produces plausible rubbish, so that byte gets a test of its own.
"""
import contextlib
import io
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import advertising           # noqa: E402
import hciscan               # noqa: E402
import connection            # noqa: E402
import snifferscan as sn     # noqa: E402
import zeroflip_bt as bt     # noqa: E402


def packet(pdu_type=0x00, random=False, body=b"", access=b"\xd6\xbe\x89\x8e",
           crc=b"\x11\x22\x33", gap=b"\x00"):
    """A link-layer advertising packet, in the shape the firmware sends."""
    header = pdu_type | (sn.PDU_RANDOM_ADDRESS if random else 0)
    return access + bytes((header, len(body))) + gap + bytes(body) + crc


def event(packet_bytes, flags=sn.FLAG_CRC_OK, channel=37, rssi=55,
          counter=0, timestamp=0x11223344, metadata=sn.METADATA_LENGTH):
    """An advertising event payload: metadata, then the packet."""
    block = (bytes((metadata, flags, channel, rssi))
             + counter.to_bytes(2, "little")
             + timestamp.to_bytes(4, "little"))
    block += b"\x00" * (metadata - len(block))
    return block + bytes(packet_bytes)


def frame(payload, packet_id=sn.EVENT_ADVERTISING, counter=1, version=3):
    """A whole SLIP frame, as it would arrive over the serial link."""
    head = (len(payload).to_bytes(2, "little") + bytes((version,))
            + counter.to_bytes(2, "little") + bytes((packet_id,)))
    return sn.slip_encode(head + bytes(payload))


#: An advertiser with a name, used where a full decode is being checked.
NAMED = packet(body=bytes.fromhex("ffeeddccbbaa")
               + bytes.fromhex("020106") + bytes.fromhex("0b094d7920537065616b6572"))


class SlipTests(unittest.TestCase):

    def test_a_frame_is_wrapped_in_the_start_and_end_bytes(self):
        self.assertEqual(sn.slip_encode(b"\x01\x02"),
                         bytes((sn.SLIP_START, 0x01, 0x02, sn.SLIP_END)))

    def test_the_three_reserved_bytes_are_escaped(self):
        encoded = sn.slip_encode(bytes((sn.SLIP_START, sn.SLIP_END,
                                        sn.SLIP_ESC)))
        self.assertEqual(encoded, bytes((
            sn.SLIP_START,
            sn.SLIP_ESC, 0xAC,      # AB + 1
            sn.SLIP_ESC, 0xBD,      # BC + 1
            sn.SLIP_ESC, 0xCE,      # CD + 1
            sn.SLIP_END)))

    def test_escaped_bytes_survive_the_round_trip(self):
        payload = bytes(range(256))
        reader = sn.FrameReader()
        out = list(reader.feed(sn.slip_encode(payload)))
        self.assertEqual(out, [payload])


class FrameReaderTests(unittest.TestCase):

    def test_two_frames_in_one_chunk_come_back_separately(self):
        reader = sn.FrameReader()
        stream = sn.slip_encode(b"one") + sn.slip_encode(b"two")
        self.assertEqual(list(reader.feed(stream)), [b"one", b"two"])

    def test_a_frame_split_across_chunks_is_rejoined(self):
        reader = sn.FrameReader()
        stream = sn.slip_encode(b"halves")
        first = list(reader.feed(stream[:4]))
        second = list(reader.feed(stream[4:]))
        self.assertEqual(first, [])
        self.assertEqual(second, [b"halves"])

    def test_an_escape_split_across_chunks_still_decodes(self):
        # The worst split there is: the escape byte and what it escapes
        # arrive in different reads.
        reader = sn.FrameReader()
        stream = sn.slip_encode(bytes((sn.SLIP_END,)))
        cut = stream.index(sn.SLIP_ESC) + 1
        list(reader.feed(stream[:cut]))
        self.assertEqual(list(reader.feed(stream[cut:])),
                         [bytes((sn.SLIP_END,))])

    def test_a_byte_at_a_time_is_the_same_as_all_at_once(self):
        reader = sn.FrameReader()
        stream = sn.slip_encode(b"\xab\xbc\xcd trickle")
        out = []
        for byte in stream:
            out.extend(reader.feed(bytes((byte,))))
        self.assertEqual(out, [b"\xab\xbc\xcd trickle"])

    def test_noise_before_the_first_frame_is_ignored(self):
        # Opening the port mid-stream lands in the middle of a frame.
        reader = sn.FrameReader()
        stream = b"\x01\x02\x03" + sn.slip_encode(b"clean")
        self.assertEqual(list(reader.feed(stream)), [b"clean"])

    def test_a_truncated_frame_does_not_swallow_the_next_one(self):
        reader = sn.FrameReader()
        stream = (sn.slip_encode(b"lost")[:-1]   # no end byte
                  + sn.slip_encode(b"found"))
        self.assertEqual(list(reader.feed(stream)), [b"found"])

    def test_reset_drops_a_half_read_frame(self):
        reader = sn.FrameReader()
        list(reader.feed(sn.slip_encode(b"half")[:3]))
        reader.reset()
        self.assertEqual(list(reader.feed(sn.slip_encode(b"whole"))),
                         [b"whole"])


class CommandTests(unittest.TestCase):

    def test_a_command_round_trips_through_the_reader(self):
        raw = next(iter(sn.FrameReader().feed(
            sn.command(sn.REQ_SCAN_CONT, counter=7))))
        parsed = sn.parse_command(raw)
        self.assertEqual(parsed.packet_id, sn.REQ_SCAN_CONT)
        self.assertEqual(parsed.counter, 7)
        # A command carries version 1, not the version 3 the board reports.
        self.assertEqual(parsed.version, sn.COMMAND_VERSION)
        self.assertNotEqual(sn.COMMAND_VERSION, sn.PROTOCOL_VERSION)
        self.assertEqual(parsed.payload, b"")

    def test_the_counter_wraps_rather_than_overflowing_its_field(self):
        parsed = sn.parse_command(next(iter(sn.FrameReader().feed(
            sn.command(sn.PING_REQ, counter=0x10000 + 5)))))
        self.assertEqual(parsed.counter, 5)


class CommandHeaderTests(unittest.TestCase):
    """The two directions do not share a header, and the ids line up anyway.

    That coincidence is what made this expensive to find: send the board's
    own header back at it and a bare command still works, while anything
    carrying a payload is read with a length of zero. Following one device
    looked like it worked - the board narrowed what it reported - and no
    connection was ever handed over.
    """

    def test_a_command_says_six_then_its_payload_length(self):
        raw = next(iter(sn.FrameReader().feed(
            sn.command(sn.REQ_FOLLOW, b"\x01\x02\x03", counter=9))))
        self.assertEqual(raw[0], sn.HEADER_LENGTH)
        self.assertEqual(raw[1], 3)
        self.assertEqual(raw[2], sn.COMMAND_VERSION)
        self.assertEqual(raw[5], sn.REQ_FOLLOW)

    def test_what_the_board_sends_puts_a_two_byte_length_first(self):
        raw = frame(b"\x01\x02\x03", packet_id=sn.REQ_FOLLOW)
        body = next(iter(sn.FrameReader().feed(raw)))
        self.assertEqual(int.from_bytes(body[:2], "little"), 3)
        self.assertEqual(body[5], sn.REQ_FOLLOW)

    def test_a_command_is_not_readable_as_a_board_frame(self):
        # If it were, the two could be confused silently.
        raw = next(iter(sn.FrameReader().feed(
            sn.command(sn.REQ_FOLLOW, bytes(8)))))
        self.assertIsNone(sn.parse_frame(raw))

    def test_a_board_frame_is_not_readable_as_a_command(self):
        body = next(iter(sn.FrameReader().feed(frame(bytes(8)))))
        self.assertIsNone(sn.parse_command(body))

    def test_a_command_payload_is_capped_at_what_one_byte_can_say(self):
        with self.assertRaises(ValueError):
            sn.command(sn.REQ_FOLLOW, bytes(256))


class ParseFrameTests(unittest.TestCase):

    def test_a_good_frame_is_taken_apart(self):
        parsed = sn.parse_frame(b"\x02\x00\x03\x05\x00\x02\xaa\xbb")
        self.assertEqual(parsed.packet_id, sn.EVENT_ADVERTISING)
        self.assertEqual(parsed.version, 3)
        self.assertEqual(parsed.counter, 5)
        self.assertEqual(parsed.payload, b"\xaa\xbb")

    def test_the_length_is_two_bytes_not_one(self):
        # A header length byte would read this as 6 and lose 255 bytes of it.
        payload = bytes(300)
        parsed = sn.parse_frame(
            len(payload).to_bytes(2, "little") + b"\x03\x00\x00\x02" + payload)
        self.assertEqual(len(parsed.payload), 300)

    def test_a_frame_shorter_than_its_header_is_refused(self):
        self.assertIsNone(sn.parse_frame(b"\x02\x00\x03"))

    def test_a_frame_that_lost_bytes_is_refused_rather_than_decoded(self):
        self.assertIsNone(sn.parse_frame(b"\x09\x00\x03\x00\x00\x02\xaa"))

    def test_a_frame_with_extra_bytes_is_refused(self):
        self.assertIsNone(
            sn.parse_frame(b"\x01\x00\x03\x00\x00\x02\xaa\xbb"))


class ParseEventTests(unittest.TestCase):

    def test_the_radios_view_is_read_off_the_metadata(self):
        parsed = sn.parse_event(event(packet(), channel=39, rssi=72))
        self.assertEqual(parsed.channel, 39)
        self.assertEqual(parsed.rssi, -72)
        self.assertTrue(parsed.crc_ok)

    def test_signal_strength_is_reported_as_a_negative_number(self):
        # The board sends it as a positive value; a listing wants -62 dBm.
        self.assertEqual(sn.parse_event(event(packet(), rssi=62)).rssi, -62)

    def test_a_failed_checksum_is_flagged_not_hidden(self):
        self.assertFalse(sn.parse_event(event(packet(), flags=0x00)).crc_ok)

    def test_a_longer_metadata_block_shifts_the_packet(self):
        # The block says its own length, so a later firmware that adds a
        # field moves the packet instead of corrupting it.
        parsed = sn.parse_event(event(NAMED, metadata=14))
        self.assertEqual(parsed.packet, NAMED)

    def test_a_truncated_event_is_refused(self):
        self.assertIsNone(sn.parse_event(b"\x0a\x01\x25"))

    def test_an_event_with_no_packet_behind_it_is_refused(self):
        self.assertIsNone(sn.parse_event(event(b"")))

    def test_an_impossible_metadata_length_is_refused(self):
        self.assertIsNone(sn.parse_event(b"\x03\x01\x25\x37" + bytes(20)))


class PacketLayoutTests(unittest.TestCase):
    """The byte that is not in the published description."""

    def test_the_address_is_read_past_the_firmwares_spare_byte(self):
        report = sn.report_from_packet(
            packet(body=bytes.fromhex("ffeeddccbbaa") + b"\x02\x01\x06"), -40)
        self.assertEqual(report.address, "AA:BB:CC:DD:EE:FF")

    def test_reading_without_that_byte_would_give_a_different_address(self):
        # Guards the one thing that would silently produce nonsense: drop the
        # spare byte and every address shifts, which still looks like an
        # address. If this ever matches, the layout has changed.
        raw = packet(body=bytes.fromhex("ffeeddccbbaa") + b"\x02\x01\x06")
        shifted = hciscan.format_address(raw[6:12])
        self.assertNotEqual(shifted, "AA:BB:CC:DD:EE:FF")

    def test_the_advertising_data_is_everything_after_the_address(self):
        data = bytes.fromhex("0201060303180f")
        report = sn.report_from_packet(
            packet(body=bytes.fromhex("ffeeddccbbaa") + data), -40)
        self.assertEqual(report.data, data)

    def test_the_checksum_is_not_mistaken_for_advertising_data(self):
        report = sn.report_from_packet(
            packet(body=bytes.fromhex("ffeeddccbbaa") + b"\x02\x01\x06",
                   crc=b"\xde\xad\xbe"), -40)
        self.assertEqual(report.data, b"\x02\x01\x06")


class ReportTests(unittest.TestCase):

    def test_a_public_advertiser_is_marked_public(self):
        report = sn.report_from_packet(
            packet(body=bytes.fromhex("ffeeddccbbaa")), -40)
        self.assertEqual(report.address_type, sn.PUBLIC)
        self.assertEqual(report.addressing, "public")

    def test_a_random_advertiser_is_marked_random(self):
        report = sn.report_from_packet(
            packet(random=True, body=bytes.fromhex("ffeeddccbbaa")), -40)
        self.assertEqual(report.address_type, sn.RANDOM)

    def test_a_scan_response_is_marked_as_one(self):
        report = sn.report_from_packet(
            packet(pdu_type=0x04, body=bytes.fromhex("ffeeddccbbaa")), -40)
        self.assertTrue(report.is_scan_response)

    def test_each_advertising_pdu_becomes_the_event_type_a_listing_names(self):
        for pdu, expected in ((0x00, "connectable undirected"),
                              (0x02, "non-connectable"),
                              (0x06, "scannable undirected")):
            report = sn.report_from_packet(
                packet(pdu_type=pdu, body=bytes.fromhex("ffeeddccbbaa")), -40)
            self.assertIn(expected.split()[0], report.kind,
                          "PDU type %#x" % pdu)

    def test_a_scan_request_describes_two_devices_so_it_is_skipped(self):
        # ScanA then AdvA: reading it as one advertiser would invent a device.
        self.assertIsNone(sn.report_from_packet(
            packet(pdu_type=0x03,
                   body=bytes.fromhex("ffeeddccbbaa") +
                        bytes.fromhex("112233445566")), -40))

    def test_a_connection_request_is_skipped(self):
        self.assertIsNone(sn.report_from_packet(
            packet(pdu_type=0x05, body=bytes(34)), -40))

    def test_an_extended_advertisement_is_skipped_rather_than_guessed_at(self):
        self.assertIsNone(sn.report_from_packet(
            packet(pdu_type=0x07, body=bytes(20)), -40))

    def test_a_packet_too_short_to_hold_an_address_is_skipped(self):
        self.assertIsNone(sn.report_from_packet(packet(body=b"\x01\x02"), -40))

    def test_a_packet_cut_short_mid_address_is_skipped(self):
        raw = packet(body=bytes.fromhex("ffeeddccbbaa"))[:9]
        self.assertIsNone(sn.report_from_packet(raw, -40))

    def test_an_empty_packet_is_skipped(self):
        self.assertIsNone(sn.report_from_packet(b"", -40))


class SharedDecoderTests(unittest.TestCase):
    """The point of a third radio: one decoder serves all three."""

    def test_the_bytes_reach_the_shared_decoder_unchanged(self):
        report = sn.report_from_packet(NAMED, -40)
        described = advertising.describe(report.data)
        self.assertEqual(described["name"], "My Speaker")

    def test_a_report_is_the_same_type_the_other_radios_make(self):
        self.assertIsInstance(sn.report_from_packet(NAMED, -40),
                              hciscan.Report)

    def test_a_sniffer_report_folds_into_a_device_like_any_other(self):
        device = bt.Device(sn.report_from_packet(NAMED, -40))
        self.assertEqual(device.name, "My Speaker")

    def test_every_failure_is_catchable_as_one_scan_error(self):
        self.assertTrue(issubclass(sn.SnifferError, hciscan.ScanError))


class FakeSerial:
    """Enough of a serial port to drive a scan without a board."""

    def __init__(self, stream=b"", chunk=7):
        self.stream = bytes(stream)
        self.chunk = chunk
        self.written = bytearray()
        self.closed = False
        self.flushed = 0

    @property
    def in_waiting(self):
        return min(self.chunk, len(self.stream))

    def read(self, size=1):
        out, self.stream = self.stream[:size], self.stream[size:]
        return out

    def write(self, data):
        self.written += data
        return len(data)

    def flush(self):
        self.flushed += 1

    def reset_input_buffer(self):
        pass

    def close(self):
        self.closed = True


class ScannerTests(unittest.TestCase):

    def scanner(self, stream, **kw):
        scanner = sn.SnifferScanner(**kw)
        scanner._serial = FakeSerial(stream)
        return scanner

    def test_a_scan_yields_the_devices_that_advertised(self):
        stream = frame(event(NAMED)) + frame(event(
            packet(random=True, body=bytes.fromhex("112233445566"))))
        reports = list(self.scanner(stream).listen(0.5))
        self.assertEqual([r.address for r in reports],
                         ["AA:BB:CC:DD:EE:FF", "66:55:44:33:22:11"])

    def test_it_asks_the_board_to_scan_before_listening(self):
        scanner = self.scanner(frame(event(NAMED)))
        list(scanner.listen(0.3))
        sent = sn.parse_command(
            next(iter(sn.FrameReader().feed(scanner._serial.written))))
        self.assertEqual(sent.packet_id, sn.REQ_SCAN_CONT)

    def test_packets_that_failed_their_checksum_are_counted_not_shown(self):
        stream = (frame(event(NAMED))
                  + frame(event(NAMED, flags=0x00))
                  + frame(event(NAMED, flags=0x00)))
        scanner = self.scanner(stream)
        reports = list(scanner.listen(0.5))
        self.assertEqual(len(reports), 1)
        self.assertEqual(scanner.heard, 1)
        self.assertEqual(scanner.lost, 2)

    def test_it_counts_which_channels_the_packets_arrived_on(self):
        stream = (frame(event(NAMED, channel=37))
                  + frame(event(NAMED, channel=39))
                  + frame(event(NAMED, channel=39)))
        scanner = self.scanner(stream)
        list(scanner.listen(0.5))
        self.assertEqual(scanner.channels, {37: 1, 39: 2})

    def test_other_kinds_of_frame_are_passed_over(self):
        # The board sends keepalives of its own between advertisements.
        stream = (frame(b"", packet_id=sn.PING_RESP)
                  + frame(event(NAMED))
                  + frame(b"", packet_id=sn.PING_RESP))
        self.assertEqual(len(list(self.scanner(stream).listen(0.5))), 1)

    def test_a_scan_request_in_the_stream_does_not_become_a_device(self):
        stream = frame(event(packet(
            pdu_type=0x03,
            body=bytes.fromhex("ffeeddccbbaa112233445566")), channel=38))
        scanner = self.scanner(stream)
        self.assertEqual(list(scanner.listen(0.4)), [])
        self.assertEqual(scanner.heard, 1)      # heard, just not a device
        self.assertEqual(scanner.scanners, {"AA:BB:CC:DD:EE:FF": {38: 1}})

    def test_scan_reports_carry_their_advertising_channel(self):
        stream = frame(event(NAMED, channel=39))
        reports = list(self.scanner(stream).listen(0.4))
        self.assertEqual(reports[0].channel, 39)

    def test_losing_the_board_mid_scan_is_a_plain_error(self):
        # Unplugged, or a second program on the same port: pyserial raises
        # its own exception, which would otherwise reach the person as a
        # traceback from inside the read loop.
        class Vanishing(FakeSerial):
            def read(self, size=1):
                raise OSError("device reports readiness but returned no data")
        scanner = sn.SnifferScanner()
        scanner._serial = Vanishing(b"x")
        with self.assertRaises(sn.SnifferError) as caught:
            list(scanner.listen(0.5))
        self.assertIn("lost the sniffer board", str(caught.exception))

    def test_losing_the_board_while_following_is_the_same_error(self):
        class Vanishing(FakeSerial):
            def read(self, size=1):
                raise OSError("gone")
        scanner = sn.SnifferScanner()
        scanner._serial = Vanishing(b"x")
        with self.assertRaises(sn.SnifferError):
            list(scanner.follow("AA:BB:CC:DD:EE:FF", 0.5))

    def test_a_silent_board_is_an_error_rather_than_an_empty_room(self):
        scanner = self.scanner(b"")
        with self.assertRaises(sn.SnifferError) as caught:
            list(scanner.listen(0.3))
        self.assertIn("nothing arrived", str(caught.exception))

    def test_a_board_sending_only_rubbish_is_also_an_error(self):
        scanner = self.scanner(b"\x00\x01\x02" * 40)
        with self.assertRaises(sn.SnifferError):
            list(scanner.listen(0.3))

    def test_listening_before_opening_is_refused(self):
        with self.assertRaises(sn.SnifferError):
            list(sn.SnifferScanner().listen(1))

    def test_closing_closes_the_port(self):
        scanner = self.scanner(b"")
        port = scanner._serial
        scanner.__exit__(None, None, None)
        self.assertTrue(port.closed)

    def test_opening_spends_the_write_the_board_will_miss(self):
        # The first command after the port opens does not take effect, so a
        # follow sent as the opening move silently fails to filter.
        scanner = sn.SnifferScanner()
        scanner._serial = FakeSerial(b"")
        scanner._prime()
        first = sn.parse_command(
            next(iter(sn.FrameReader().feed(scanner._serial.written))))
        # The scan command, so that if it does land the board is left in the
        # state everything else assumes rather than wherever it was.
        self.assertEqual(first.packet_id, sn.REQ_SCAN_CONT)
        self.assertEqual(first.payload, sn.SCAN_PAYLOAD)

    def test_priming_a_port_that_refuses_it_is_not_fatal(self):
        class Awkward(FakeSerial):
            def write(self, data):
                raise OSError("not yet")
        scanner = sn.SnifferScanner()
        scanner._serial = Awkward()
        scanner._prime()           # must not raise

    def test_no_port_at_all_is_refused_at_once(self):
        # pyserial takes None as "decide later" and returns a port that is
        # not open, so the complaint lands deep inside a scan instead.
        with self.assertRaises(sn.SnifferError) as caught:
            sn.SnifferScanner(port=None).__enter__()
        self.assertIn("no serial port", str(caught.exception))

    def test_a_missing_board_says_where_to_look(self):
        with self.assertRaises(sn.SnifferError) as caught:
            sn.SnifferScanner(port="/nonexistent/ttyACM9").__enter__()
        self.assertIn("/nonexistent/ttyACM9", str(caught.exception))

    def test_available_checks_the_serial_exists(self):
        self.assertFalse(sn.available("/nonexistent/ttyACM9"))
        self.assertTrue(sn.available("/dev/null"))

    def test_it_says_it_cannot_transmit(self):
        # Asking for an active scan must not look like it worked.
        self.assertTrue(sn.SnifferScanner(active=True).cannot_transmit)


def data_packet(llid=0b10, body=b"", access=b"\x11\x22\x33\x44",
                crc=b"\x00\x00\x00", gap=b"\x00"):
    """A packet from inside a connection, in the shape the firmware sends."""
    return access + bytes((llid, len(body))) + gap + bytes(body) + crc


class FollowCommandTests(unittest.TestCase):

    def payload_of(self, raw):
        return sn.parse_command(next(iter(sn.FrameReader().feed(raw)))).payload

    def test_the_address_goes_out_as_written_not_as_it_flies(self):
        # The one that cost an evening: sent least-significant byte first -
        # the order the same address travels in over the air, and the order
        # every advertising packet carries it in - the board accepts the
        # command, stops scanning and then says nothing at all.
        payload = self.payload_of(sn.follow_command("AA:BB:CC:DD:EE:FF"))
        self.assertEqual(payload[:6], bytes.fromhex("aabbccddeeff"))
        self.assertNotEqual(payload[:6], bytes.fromhex("ffeeddccbbaa"))

    def test_following_into_connections_is_the_default(self):
        payload = self.payload_of(sn.follow_command("AA:BB:CC:DD:EE:FF"))
        self.assertEqual(payload, bytes.fromhex("aabbccddeeff")
                         + bytes((sn.PUBLIC, sn.FOLLOW_INTO_CONNECTIONS)))

    def test_advertisements_only_sets_the_flag(self):
        payload = self.payload_of(
            sn.follow_command("AA:BB:CC:DD:EE:FF", only_advertisements=True))
        self.assertEqual(payload[7], sn.FOLLOW_ADVERTISEMENTS_ONLY)

    def test_the_address_type_is_sent_with_the_address(self):
        # Leave it out and the board accepts the command, filters after a
        # fashion, and never follows anything into a connection.
        self.assertEqual(
            self.payload_of(sn.follow_command("AA:BB:CC:DD:EE:FF"))[6],
            sn.PUBLIC)
        self.assertEqual(
            self.payload_of(sn.follow_command("AA:BB:CC:DD:EE:FF",
                                              random_address=True))[6],
            sn.RANDOM)

    def test_the_payload_is_eight_bytes(self):
        self.assertEqual(
            len(self.payload_of(sn.follow_command("AA:BB:CC:DD:EE:FF"))), 8)

    def test_it_is_a_follow_command(self):
        frame = sn.parse_command(next(iter(sn.FrameReader().feed(
            sn.follow_command("AA:BB:CC:DD:EE:FF")))))
        self.assertEqual(frame.packet_id, sn.REQ_FOLLOW)

    def test_an_address_can_be_typed_in_any_usual_form(self):
        wanted = bytes.fromhex("aabbccddeeff")
        for written in ("AA:BB:CC:DD:EE:FF", "aa:bb:cc:dd:ee:ff",
                        "AA-BB-CC-DD-EE-FF", "AABBCCDDEEFF"):
            self.assertEqual(sn.address_bytes(written), wanted, written)

    def test_something_that_is_not_an_address_is_refused(self):
        for bad in ("", "AA:BB:CC", "hello", "AA:BB:CC:DD:EE:FF:00"):
            with self.assertRaises(ValueError, msg=bad):
                sn.address_bytes(bad)


class ScanPayloadTests(unittest.TestCase):

    def test_the_scan_command_carries_its_payload_byte(self):
        # Sent without it the firmware ignores the command, which looks
        # harmless until something has already told the board to follow.
        scanner = sn.SnifferScanner()
        scanner._serial = FakeSerial(frame(event(NAMED)))
        list(scanner.listen(0.3))
        sent = sn.parse_command(
            next(iter(sn.FrameReader().feed(scanner._serial.written))))
        self.assertEqual(sent.packet_id, sn.REQ_SCAN_CONT)
        self.assertEqual(sent.payload, sn.SCAN_PAYLOAD)
        self.assertTrue(sent.payload)

    def test_closing_puts_the_board_back_on_everything(self):
        # Otherwise the next scan opens a working board and hears silence.
        scanner = sn.SnifferScanner()
        scanner._serial = port = FakeSerial(b"")
        scanner.__exit__(None, None, None)
        last = list(sn.FrameReader().feed(port.written))[-1]
        self.assertEqual(sn.parse_command(last).packet_id, sn.REQ_SCAN_CONT)
        self.assertTrue(port.closed)

    def test_closing_still_closes_when_the_board_will_not_take_it(self):
        class Awkward(FakeSerial):
            def write(self, data):
                raise OSError("gone")
        scanner = sn.SnifferScanner()
        scanner._serial = port = Awkward()
        scanner.__exit__(None, None, None)
        self.assertTrue(port.closed)


class DataEventTests(unittest.TestCase):

    def test_the_direction_bit_is_read_but_never_reported(self):
        # Nordic's description puts the direction in bit 1. On this firmware
        # every packet captured had it set, keep-alives from both ends
        # included, so it does not tell the two apart and nothing prints an
        # arrow from it. The bit is still read, so the day it starts
        # behaving there is something to test.
        marked = sn.parse_event(event(
            data_packet(), flags=sn.FLAG_CRC_OK | sn.FLAG_FROM_CENTRAL))
        self.assertTrue(marked.from_central)
        self.assertFalse(sn.parse_event(event(data_packet())).from_central)
        self.assertFalse(hasattr(marked, "arrow"))

    def test_an_encrypted_packet_is_flagged(self):
        parsed = sn.parse_event(event(data_packet(),
                                      flags=sn.FLAG_CRC_OK | sn.FLAG_ENCRYPTED))
        self.assertTrue(parsed.encrypted)
        self.assertFalse(parsed.mic_ok)

    def test_a_good_integrity_check_is_flagged(self):
        parsed = sn.parse_event(event(
            data_packet(), flags=sn.FLAG_CRC_OK | sn.FLAG_ENCRYPTED | sn.FLAG_MIC_OK))
        self.assertTrue(parsed.mic_ok)

    def test_a_connection_packet_is_taken_apart_past_the_spare_byte(self):
        pdu = sn.pdu_from_packet(data_packet(llid=0b11, body=b"\x08\x01"))
        self.assertEqual(pdu.llid, connection.LLID_CONTROL)
        self.assertEqual(pdu.payload, b"\x08\x01")
        self.assertEqual(connection.describe(pdu), "feature request")

    def test_an_empty_keep_alive_decodes_as_one(self):
        self.assertTrue(sn.pdu_from_packet(data_packet(llid=0b01)).is_empty)

    def test_a_packet_cut_short_is_refused(self):
        # Header says two payload bytes; only one of them arrived.
        self.assertIsNone(sn.pdu_from_packet(data_packet(body=b"\x01\x02")[:8]))

    def test_an_empty_packet_is_refused(self):
        self.assertIsNone(sn.pdu_from_packet(b""))


class FollowTests(unittest.TestCase):

    def scanner(self, stream, follow_drain=0):
        scanner = sn.SnifferScanner(settle=0, follow_drain=follow_drain)
        scanner._serial = FakeSerial(stream)
        return scanner

    def test_it_sends_the_follow_command_first(self):
        scanner = self.scanner(b"")
        list(scanner.follow("AA:BB:CC:DD:EE:FF", 0.3))
        first = sn.parse_command(
            next(iter(sn.FrameReader().feed(scanner._serial.written))))
        self.assertEqual(first.packet_id, sn.REQ_FOLLOW)
        self.assertEqual(first.payload[:6], bytes.fromhex("aabbccddeeff"))

    def test_a_bad_address_is_refused_before_anything_is_sent(self):
        scanner = self.scanner(b"")
        with self.assertRaises(ValueError):
            list(scanner.follow("not an address", 0.3))
        self.assertEqual(bytes(scanner._serial.written), b"")

    def test_the_whole_arc_of_a_connection_comes_back_in_order(self):
        stream = (
            frame(event(NAMED))
            + frame(b"\x01\x02", packet_id=sn.EVENT_CONNECT)
            + frame(event(data_packet(llid=0b11, body=b"\x08\x01"),
                          flags=sn.FLAG_CRC_OK | sn.FLAG_FROM_CENTRAL),
                    packet_id=sn.EVENT_DATA)
            + frame(event(data_packet(llid=0b01)), packet_id=sn.EVENT_DATA)
            + frame(b"\x13", packet_id=sn.EVENT_DISCONNECT))
        seen = list(self.scanner(stream).follow("AA:BB:CC:DD:EE:FF", 0.6))
        self.assertEqual([type(s).__name__ for s in seen],
                         ["Advert", "Connected", "Traffic", "Traffic",
                          "Disconnected"])
        self.assertEqual(seen[0].report.address, "AA:BB:CC:DD:EE:FF")
        self.assertEqual(connection.describe(seen[2].pdu), "feature request")
        self.assertTrue(seen[3].pdu.is_empty)

    def test_connection_packets_that_failed_their_checksum_are_counted(self):
        stream = (frame(event(data_packet(llid=0b01), flags=0x00),
                        packet_id=sn.EVENT_DATA)
                  + frame(event(data_packet(llid=0b01)),
                          packet_id=sn.EVENT_DATA))
        scanner = self.scanner(stream)
        seen = list(scanner.follow("AA:BB:CC:DD:EE:FF", 0.5))
        self.assertEqual(len(seen), 1)
        self.assertEqual(scanner.lost, 1)
        self.assertEqual(scanner.heard, 1)

    def test_another_device_in_the_stream_is_dropped_not_shown(self):
        # The board takes a moment to apply its filter, so packets from
        # elsewhere arrive just after the command. Following one device has
        # to mean one device.
        other = packet(body=bytes.fromhex("112233445566") + b"\x02\x01\x06")
        stream = frame(event(other)) + frame(event(NAMED))
        scanner = self.scanner(stream)
        seen = list(scanner.follow("AA:BB:CC:DD:EE:FF", 0.5))
        self.assertEqual([s.report.address for s in seen],
                         ["AA:BB:CC:DD:EE:FF"])
        self.assertEqual(scanner.strays, 1)

    def test_the_address_is_matched_whatever_case_it_was_typed_in(self):
        seen = list(self.scanner(frame(event(NAMED)))
                    .follow("aa:bb:cc:dd:ee:ff", 0.4))
        self.assertEqual(len(seen), 1)

    def test_the_packet_that_opens_a_connection_is_reported_as_one(self):
        # This firmware never sends the connect event the protocol
        # describes, so the CONNECT_IND packet itself is the only notice
        # that a connection has started.
        opening = packet(pdu_type=sn.PDU_CONNECT_IND,
                         body=bytes.fromhex("ffeeddccbbaa112233445566")
                              + bytes(22))
        seen = list(self.scanner(frame(event(opening)))
                    .follow("AA:BB:CC:DD:EE:FF", 0.4))
        self.assertEqual([type(s).__name__ for s in seen], ["Connected"])

    def test_connection_packets_are_not_dropped_as_strays(self):
        # They carry no address of their own; they exist because the board
        # is following this device.
        stream = frame(event(data_packet(llid=0b11, body=b"\x08")),
                       packet_id=sn.EVENT_DATA)
        scanner = self.scanner(stream)
        self.assertEqual(len(list(scanner.follow("AA:BB:CC:DD:EE:FF", 0.4))), 1)
        self.assertEqual(scanner.strays, 0)

    def test_a_silent_target_is_not_an_error(self):
        # Unlike a scan: following one device that says nothing is a result,
        # not a fault, so it must not raise.
        self.assertEqual(list(self.scanner(b"").follow("AA:BB:CC:DD:EE:FF", 0.3)),
                         [])

    def test_following_before_opening_is_refused(self):
        with self.assertRaises(sn.SnifferError):
            list(sn.SnifferScanner().follow("AA:BB:CC:DD:EE:FF", 1))

    def test_the_board_chatter_between_packets_is_ignored(self):
        stream = (frame(b"", packet_id=sn.PING_RESP)
                  + frame(event(data_packet(llid=0b01)), packet_id=sn.EVENT_DATA))
        self.assertEqual(len(list(
            self.scanner(stream).follow("AA:BB:CC:DD:EE:FF", 0.4))), 1)

    def test_stale_frames_are_drained_after_follow_command(self):
        other = packet(body=bytes.fromhex("112233445566") + b"\x02\x01\x06")
        stale = frame(event(other)) + frame(event(NAMED, flags=0x00))
        scanner = self.scanner(stale, follow_drain=0.05)
        seen = list(scanner.follow("AA:BB:CC:DD:EE:FF", 0.05))
        self.assertEqual(seen, [])
        self.assertEqual(scanner.heard, 0)
        self.assertEqual(scanner.lost, 0)
        self.assertEqual(scanner.strays, 0)
        self.assertEqual(scanner.channels, {})

    def test_default_settle_and_drain_are_positive(self):
        scanner = sn.SnifferScanner()
        self.assertGreater(scanner.settle, 0)
        self.assertGreater(scanner.follow_drain, 0)

    def test_connect_ind_fields_are_decoded(self):
        # Hand-built CONNECT_IND: InitA 11:22:33:44:55:66 (random),
        # AdvA AA:BB:CC:DD:EE:FF (public), AA 0x50654d96, CRCInit 0xc384f1,
        # WinSize 3 (3.75 ms), WinOffset 15 (18.75 ms), Interval 39 (48.75 ms),
        # Latency 0, Timeout 42 (420 ms), all 37 channels on, hop 16, SCA 1.
        body = (bytes.fromhex("665544332211")
                + bytes.fromhex("ffeeddccbbaa")
                + bytes.fromhex("964d6550f184c3030f00270000002a00ffffffff1f30"))
        info = sn.parse_connect_ind(packet(pdu_type=sn.PDU_CONNECT_IND,
                                           random=True, body=body))
        self.assertIsNotNone(info)
        self.assertEqual(info.initiator, "11:22:33:44:55:66")
        self.assertTrue(info.initiator_random)
        self.assertEqual(info.advertiser, "AA:BB:CC:DD:EE:FF")
        self.assertFalse(info.advertiser_random)
        self.assertEqual(info.access_address, 0x50654D96)
        self.assertEqual(info.crc_init, 0xC384F1)
        self.assertAlmostEqual(info.win_size_ms, 3.75)
        self.assertAlmostEqual(info.win_offset_ms, 18.75)
        self.assertAlmostEqual(info.interval_ms, 48.75)
        self.assertEqual(info.latency, 0)
        self.assertEqual(info.timeout_ms, 420)
        self.assertEqual(info.active_channels, 37)
        self.assertEqual(info.hop, 16)
        self.assertEqual(info.sca, 1)

    def test_short_connect_ind_returns_none(self):
        self.assertIsNone(sn.parse_connect_ind(
            packet(pdu_type=sn.PDU_CONNECT_IND, body=b"\x00" * 10)))

    def test_stray_connect_ind_is_dropped_while_following(self):
        body = (bytes.fromhex("112233445566")
                + bytes.fromhex("665544332211")
                + bytes(22))
        opening = packet(pdu_type=sn.PDU_CONNECT_IND, body=body)
        scanner = self.scanner(frame(event(opening)))
        seen = list(scanner.follow("AA:BB:CC:DD:EE:FF", 0.4))
        self.assertEqual(seen, [])
        self.assertEqual(scanner.strays, 1)

    def test_scan_request_targeting_the_device_is_yielded(self):
        req = packet(pdu_type=sn.PDU_SCAN_REQ,
                     body=bytes.fromhex("665544332211ffeeddccbbaa"))
        other = packet(pdu_type=sn.PDU_SCAN_REQ,
                       body=bytes.fromhex("665544332211001122334455"))
        scanner = self.scanner(frame(event(other, channel=38))
                               + frame(event(req, channel=39, rssi=52)))
        seen = list(scanner.follow("AA:BB:CC:DD:EE:FF", 0.4))
        self.assertEqual(len(seen), 1)
        self.assertIsInstance(seen[0], sn.ScanRequest)
        self.assertEqual(seen[0].scanner, "11:22:33:44:55:66")
        self.assertEqual(seen[0].target, "AA:BB:CC:DD:EE:FF")
        self.assertEqual(seen[0].event.channel, 39)
        self.assertEqual(scanner.strays, 1)

    def test_adv_and_data_channels_are_tracked_separately(self):
        stream = (frame(event(NAMED, channel=37))
                  + frame(event(data_packet(llid=0b01), channel=12),
                          packet_id=sn.EVENT_DATA)
                  + frame(event(data_packet(llid=0b01), channel=27),
                          packet_id=sn.EVENT_DATA))
        scanner = self.scanner(stream)
        seen = list(scanner.follow("AA:BB:CC:DD:EE:FF", 0.4))
        self.assertEqual(seen[0].event.channel, 37)
        self.assertEqual(scanner.adv_channels, {37: 1})
        self.assertEqual(scanner.data_channels, {12: 1, 27: 1})
        self.assertEqual(scanner.channels, {37: 1, 12: 1, 27: 1})


class FollowCommandLineTests(unittest.TestCase):

    def parse(self, *argv):
        return bt.build_parser().parse_args(list(argv))

    def test_follow_falls_back_to_the_sniffers_own_port(self):
        # --port defaults to None, which must not reach pyserial.
        args = self.parse("follow", "AA:BB:CC:DD:EE:FF", "--radio", "sniffer")
        self.assertIsNone(args.port)
        self.assertEqual(bt.RADIO_PORTS[bt.SNIFFER], sn.DEFAULT_PORT)

    def test_follow_defaults_to_a_minute_and_the_quiet_view(self):
        args = self.parse("follow", "AA:BB:CC:DD:EE:FF", "--radio", "sniffer")
        self.assertEqual(args.seconds, 60)
        self.assertFalse(args.all)
        self.assertFalse(args.only_advertisements)

    def quietly(self, args):
        """Run it with the explanation it prints kept out of the test log."""
        with contextlib.redirect_stderr(io.StringIO()) as said:
            return bt.cmd_follow(args), said.getvalue()

    def test_the_other_radios_are_turned_away_with_a_reason(self):
        for radio in ("pi", "nano"):
            args = self.parse("follow", "AA:BB:CC:DD:EE:FF", "--radio", radio)
            code, said = self.quietly(args)
            self.assertEqual(code, 2, radio)
            self.assertIn("sniffer", said)

    def test_a_bad_address_is_refused_without_opening_the_board(self):
        args = self.parse("follow", "nonsense", "--radio", "sniffer")
        code, said = self.quietly(args)
        self.assertEqual(code, 2)
        self.assertIn("address", said)


class RadioChoiceTests(unittest.TestCase):

    def parse(self, *argv):
        return bt.build_parser().parse_args(list(argv))

    def test_the_sniffer_can_be_asked_for_by_name(self):
        self.assertEqual(self.parse("scan", "--radio", "sniffer").radio,
                         bt.SNIFFER)

    def test_choosing_the_sniffer_opens_the_sniffer(self):
        scanner = bt.open_scanner(self.parse("scan", "--radio", "sniffer"))
        self.assertIsInstance(scanner, sn.SnifferScanner)

    def test_the_sniffer_has_a_port_of_its_own_by_default(self):
        # The bridge board's second serial is not this board's only one.
        scanner = bt.open_scanner(self.parse("scan", "--radio", "sniffer"))
        self.assertEqual(scanner.port, sn.DEFAULT_PORT)
        self.assertNotEqual(sn.DEFAULT_PORT, bt.nanoscan.DEFAULT_PORT)

    def test_an_explicit_port_still_wins(self):
        scanner = bt.open_scanner(
            self.parse("scan", "--radio", "sniffer", "--port", "/dev/ttyACM3"))
        self.assertEqual(scanner.port, "/dev/ttyACM3")

    def test_the_other_radios_are_unchanged(self):
        self.assertIsInstance(bt.open_scanner(self.parse("scan")),
                              hciscan.Scanner)
        self.assertIsInstance(
            bt.open_scanner(self.parse("scan", "--radio", "nano")),
            bt.nanoscan.NanoScanner)

    def test_watch_can_use_the_sniffer_too(self):
        self.assertEqual(
            self.parse("watch", "AA:BB:CC:DD:EE:FF", "--radio", "sniffer").radio,
            bt.SNIFFER)


if __name__ == "__main__":
    unittest.main()
