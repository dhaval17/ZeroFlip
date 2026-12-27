"""Tests for turning an RDM6300's bytes into cards.

Every card number here is made up. A real one would be a copy of the key.
"""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import em4100                                   # noqa: E402

NUMBER = bytes.fromhex("3500A1B2C3")
OTHER = bytes.fromhex("0123456789")


def message(number=NUMBER, spoil=0):
    """What an RDM6300 sends for this card."""
    check = em4100.checksum(number) ^ spoil
    return b"\x02" + number.hex().upper().encode() + b"%02X" % check + b"\x03"


class CardTests(unittest.TestCase):

    def test_the_numbers_printed_on_cards(self):
        card = em4100.Card(NUMBER)
        self.assertEqual(card.hex, "3500A1B2C3")
        # 0x00A1B2C3, and 0xA1 with 0xB2C3: worked out by hand, not by the code.
        self.assertEqual(card.printed, "0010597059")
        self.assertEqual(card.printed_pair, "161,45763")

    def test_small_numbers_keep_their_leading_zeros(self):
        # They are printed that way, and a dropped zero looks like a misread.
        card = em4100.Card(bytes.fromhex("0000010002"))
        self.assertEqual(card.hex, "0000010002")
        self.assertEqual(card.printed, "0000065538")
        self.assertEqual(card.printed_pair, "001,00002")

    def test_the_largest_number_fits(self):
        card = em4100.Card(b"\xff" * 5)
        self.assertEqual(card.printed, "4294967295")
        self.assertEqual(card.printed_pair, "255,65535")

    def test_a_card_is_exactly_five_bytes(self):
        for size in (0, 4, 6):
            with self.assertRaises(ValueError):
                em4100.Card(bytes(size))

    def test_equal_cards_are_one_card(self):
        self.assertEqual(len({em4100.Card(NUMBER), em4100.Card(NUMBER)}), 1)
        self.assertNotEqual(em4100.Card(NUMBER), em4100.Card(OTHER))


class DecoderTests(unittest.TestCase):

    def setUp(self):
        self.decoder = em4100.Decoder()

    def feed(self, data):
        return [card.data for card in self.decoder.feed(data)]

    def test_a_whole_message(self):
        self.assertEqual(self.feed(message()), [NUMBER])
        self.assertEqual((self.decoder.rejected, self.decoder.stray), (0, 0))

    def test_the_example_in_the_module_docstring_is_a_real_message(self):
        line = re.search(r"^ +02 .* 03$", em4100.__doc__, re.M).group()
        digits = "".join(line.split()[1:-1])
        self.assertEqual(self.feed(b"\x02" + digits.encode() + b"\x03"),
                         [NUMBER])

    def test_the_checksum_is_computed_the_way_the_reader_does(self):
        # Worked out by hand, so this does not lean on checksum() being right
        # in both the test and the code:
        # 62^E3=81, 81^08=89, 89^6C=E5, E5^ED=08.
        self.assertEqual(self.feed(b"\x0262E3086CED08\x03"),
                         [bytes.fromhex("62E3086CED")])

    def test_a_held_card_repeats_without_a_pause(self):
        # Seen on the real thing: seven messages in one 98-byte burst.
        self.assertEqual(self.feed(message() * 7), [NUMBER] * 7)

    def test_a_message_split_at_any_point_is_still_read(self):
        # Where a serial read ends has nothing to do with where a message does.
        whole = message()
        for cut in range(len(whole) + 1):
            with self.subTest(cut=cut):
                decoder = em4100.Decoder()
                cards = decoder.feed(whole[:cut]) + decoder.feed(whole[cut:])
                self.assertEqual([c.data for c in cards], [NUMBER])

    def test_one_byte_at_a_time(self):
        cards = []
        for byte in message() + message(OTHER):
            cards += self.feed(bytes([byte]))
        self.assertEqual(cards, [NUMBER, OTHER])

    def test_a_missing_start_is_not_guessed_at(self):
        # Also seen on the real thing, with its first two bytes lost. The
        # checksum would let us fill in a digit; a reader should not.
        self.assertEqual(self.feed(message()[2:] + message(OTHER)), [OTHER])
        self.assertEqual(self.decoder.stray, 12)
        self.assertEqual(self.decoder.rejected, 0)

    def test_a_message_cut_short_does_not_take_the_next_one_with_it(self):
        self.assertEqual(self.feed(message()[:8] + message(OTHER)), [OTHER])
        self.assertEqual(self.decoder.rejected, 1)

    def test_a_wrong_checksum_is_refused(self):
        self.assertEqual(self.feed(message(spoil=1)), [])
        self.assertEqual(self.decoder.rejected, 1)

    def test_any_single_wrong_digit_is_refused(self):
        whole = message()
        for at in range(1, 13):
            for digit in b"0123456789ABCDEF":
                if digit == whole[at]:
                    continue
                damaged = whole[:at] + bytes([digit]) + whole[at + 1:]
                self.assertEqual(em4100.Decoder().feed(damaged), [])

    def test_wrong_lengths_are_refused(self):
        digits = message()[1:-1]
        for body in (b"", digits[:-1], digits[:-2], digits + b"0",
                     digits + b"00"):
            with self.subTest(body=body):
                self.assertEqual(
                    self.feed(b"\x02" + body + b"\x03" + message(OTHER)),
                    [OTHER])

    def test_noise_around_a_message_is_ignored(self):
        self.assertEqual(self.feed(b"\x00\xff\x03" + message() + b"\xfe"),
                         [NUMBER])
        self.assertEqual(self.decoder.stray, 4)

    def test_noise_inside_a_message_spoils_only_that_message(self):
        broken = message()[:5] + b"\xff" + message()[5:]
        self.assertEqual(self.feed(broken + message(OTHER)), [OTHER])
        self.assertEqual(self.decoder.rejected, 1)

    def test_endless_rubbish_after_a_start_byte_is_not_kept(self):
        self.feed(b"\x02" + b"0" * 100000)
        self.assertIsNone(self.decoder._body)


class PresenceTests(unittest.TestCase):

    def setUp(self):
        self.presence = em4100.Presence(gap=1.0)
        self.card, self.other = em4100.Card(NUMBER), em4100.Card(OTHER)

    def test_a_held_card_arrives_once_however_long_it_is_held(self):
        # Held for a minute: far longer than the gap, but never quiet for it.
        arrivals = [self.presence.arrived(self.card, t / 10)
                    for t in range(600)]
        self.assertEqual(arrivals.count(True), 1)
        self.assertTrue(arrivals[0])

    def test_taking_it_away_and_back_is_a_new_arrival(self):
        self.assertTrue(self.presence.arrived(self.card, 0.0))
        self.assertFalse(self.presence.arrived(self.card, 1.0))
        self.assertTrue(self.presence.arrived(self.card, 2.1))

    def count(self, times):
        presence = em4100.Presence()            # the default gap, on purpose
        return sum(presence.arrived(self.card, t) for t in times)

    def test_a_real_hold_that_faltered_at_the_start(self):
        # Timed on a real reader: heard, lost for 0.71 s, then held steadily.
        times = [0.692, 0.757, 0.822] + [1.537 + n * 0.065 for n in range(144)]
        self.assertEqual(self.count(times), 1)

    def test_five_real_taps(self):
        # Also timed on a real reader. The first and fourth taps each dropped
        # out briefly, and the fourth came only 0.81 s after the third.
        times = [0.891, 1.412, 1.476, 2.818, 4.108, 4.172, 4.237, 5.052,
                 5.279, 5.344, 5.409, 6.577, 6.707, 6.771, 6.836, 7.161]
        self.assertEqual(self.count(times), 5)

    def test_a_different_card_needs_no_pause(self):
        self.assertTrue(self.presence.arrived(self.card, 0.0))
        self.assertTrue(self.presence.arrived(self.other, 0.1))
        self.assertTrue(self.presence.arrived(self.card, 0.2))


if __name__ == "__main__":
    unittest.main()
