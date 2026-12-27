"""Read and write Flipper Zero `.rfid` key files.

A small text format holding one card, so a card read here can be opened on a
real Flipper and the other way round:

    Filetype: Flipper RFID key
    Version: 1
    Key type: EM4100
    Data: 01 23 45 67 89

A Flipper knows many more key types than an RDM6300 can read. Those files load
too, so they can be listed; they just are not EM4100 cards.
"""

import em4100

FILETYPE = "Flipper RFID key"
VERSION = 1
EM4100 = "EM4100"

#: The same five bytes sent at a faster rate; a Flipper keeps them apart.
EM4100_TYPES = (EM4100, "EM4100/32", "EM4100/16")


class RFIDFileError(Exception):
    """Raised when a .rfid file cannot be parsed."""


class Key:
    """What a .rfid file holds: a key type, and its bytes."""

    def __init__(self, key_type, data):
        self.key_type = key_type
        self.data = bytes(data)

    @property
    def card(self):
        """This key as an EM4100 card, or None if it is some other kind."""
        if self.key_type in EM4100_TYPES:
            return em4100.Card(self.data)
        return None


def parse(text):
    """The Key in the text of a .rfid file."""
    fields = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, sep, value = line.partition(":")
        if sep:
            fields.setdefault(name.strip(), value.strip())

    if fields.get("Filetype") != FILETYPE:
        raise RFIDFileError("not a Flipper RFID key file")
    if fields.get("Version") != str(VERSION):
        raise RFIDFileError("unsupported version %r" % fields.get("Version"))
    for name in ("Key type", "Data"):
        if not fields.get(name):
            raise RFIDFileError("missing %r" % name)
    try:
        data = bytes(int(token, 16) for token in fields["Data"].split())
    except ValueError:
        raise RFIDFileError("bad data %r" % fields["Data"])

    key = Key(fields["Key type"], data)
    if key.key_type in EM4100_TYPES and len(data) != em4100.Card.SIZE:
        raise RFIDFileError("an EM4100 key holds %d bytes, not %d"
                            % (em4100.Card.SIZE, len(data)))
    return key


def format(card):
    """The text of a .rfid file holding this EM4100 card."""
    return ("Filetype: %s\nVersion: %d\nKey type: %s\nData: %s\n"
            % (FILETYPE, VERSION, EM4100,
               " ".join("%02X" % byte for byte in card.data)))


def load(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return parse(f.read())
    except UnicodeDecodeError:
        raise RFIDFileError("not a text file")


def save(card, path, overwrite=False):
    """Write the card. Raises FileExistsError rather than replace a file."""
    with open(path, "w" if overwrite else "x", encoding="utf-8") as f:
        f.write(format(card))
