"""EM4100 card numbers, and the messages an RDM6300 sends them in.

Pure bytes in, cards out: nothing here touches a serial port, so all of it can
be tested against messages written down in a test.

An EM4100 card holds five bytes and nothing else. The reader sends them as 14
characters each time it sees the card:

    02  3 5 0 0 A 1 B 2 C 3  E 5  03
    |   |                    |    end
    |   ten hex digits       two hex digits: the five bytes XORed together
    start

While a card is held there the reader repeats that message about 15 times a
second, so one card arrives as a burst. `Presence` turns a burst back into one card.
"""

START = 0x02
END = 0x03
BODY_LENGTH = 12                # ten digits of number, two of checksum
_HEX_DIGITS = frozenset(b"0123456789ABCDEFabcdef")


def checksum(data):
    """The check byte an RDM6300 sends after these bytes."""
    value = 0
    for byte in data:
        value ^= byte
    return value


class Card:
    """One card's five bytes, and the ways they get printed on plastic."""

    SIZE = 5

    def __init__(self, data):
        data = bytes(data)
        if len(data) != self.SIZE:
            raise ValueError("an EM4100 card holds %d bytes, not %d"
                             % (self.SIZE, len(data)))
        self.data = data

    @property
    def hex(self):
        return self.data.hex().upper()

    @property
    def printed(self):
        """The ten-digit number: the last four bytes, in decimal.

        The first byte is a version or customer code and is left off cards.
        """
        return "%010d" % int.from_bytes(self.data[1:], "big")

    @property
    def printed_pair(self):
        """The same card as many are also marked: facility code, then number."""
        return "%03d,%05d" % (self.data[2],
                              int.from_bytes(self.data[3:], "big"))

    def __eq__(self, other):
        return isinstance(other, Card) and self.data == other.data

    def __hash__(self):
        return hash(self.data)

    def __repr__(self):
        return "Card(%s)" % self.hex


class Decoder:
    """Finds cards in a stream of bytes, however the stream was cut up.

    A serial read ends wherever it ends, so a message may arrive in pieces, or
    with its start missing if the port was opened halfway through one. Only a
    whole message with the right checksum becomes a card.

    `rejected` counts messages that started but did not check out, and `stray`
    counts bytes that belonged to no message. Together they tell "the wire is
    dead" apart from "something is arriving, but not cleanly".
    """

    def __init__(self):
        self._body = None               # None: waiting for a start byte
        self.rejected = 0
        self.stray = 0

    def feed(self, data):
        """The cards completed by these bytes, in order."""
        cards = []
        for byte in data:
            if byte == START:
                # Never valid inside a message, so the last one was cut short.
                if self._body is not None:
                    self.rejected += 1
                self._body = bytearray()
            elif self._body is None:
                self.stray += 1
            elif byte == END:
                card = self._finish(self._body)
                self._body = None
                if card is None:
                    self.rejected += 1
                else:
                    cards.append(card)
            elif byte in _HEX_DIGITS and len(self._body) < BODY_LENGTH:
                self._body.append(byte)
            else:
                self.rejected += 1
                self._body = None
        return cards

    @staticmethod
    def _finish(body):
        if len(body) != BODY_LENGTH:
            return None
        raw = bytes.fromhex(body.decode("ascii"))
        if checksum(raw[:-1]) != raw[-1]:
            return None
        return Card(raw[:-1])


class Presence:
    """Tells a card arriving from the same card still being held there.

    A card counts as new if it differs from the last one, or if the last one
    has not been heard for `gap` seconds. Times are passed in rather than read
    from a clock, so tests do not have to wait.

    No gap is right every time. A card held steadily is heard every 65 ms, but
    one being brought up to the coil can drop out for 0.7 s first, while taps
    at a natural pace were as little as 0.8 s apart. The default sits between
    the two, as measured on a real reader: much shorter and one card shows up
    twice, much longer and quick taps run together.
    """

    DEFAULT_GAP = 0.75

    def __init__(self, gap=DEFAULT_GAP):
        self.gap = gap
        self._card = None
        self._heard = None

    def arrived(self, card, now):
        """Note that `card` was heard at `now`; True if it has just arrived."""
        new = card != self._card or now - self._heard > self.gap
        self._card, self._heard = card, now
        return new
