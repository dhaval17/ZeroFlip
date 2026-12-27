"""Decode Bluetooth LE advertising data.

An advertisement is a packet of length-tagged records, each a type byte and a
payload: the name, the services on offer, a manufacturer's private blob. This
module turns those bytes into something readable and knows the few formats
worth recognising by sight - iBeacon, Eddystone, and who a company id belongs
to.

Pure parsing, no radio: everything here can be tested against captured bytes,
which is most of what there is to get wrong.
"""

import struct

# --- AD types, from the Bluetooth Core Supplement ---------------------------
FLAGS = 0x01
UUID16_PARTIAL = 0x02
UUID16_COMPLETE = 0x03
UUID32_PARTIAL = 0x04
UUID32_COMPLETE = 0x05
UUID128_PARTIAL = 0x06
UUID128_COMPLETE = 0x07
SHORT_NAME = 0x08
COMPLETE_NAME = 0x09
TX_POWER = 0x0A
CLASS_OF_DEVICE = 0x0D
SERVICE_DATA_16 = 0x16
APPEARANCE = 0x19
SERVICE_DATA_32 = 0x20
SERVICE_DATA_128 = 0x21
MANUFACTURER = 0xFF

AD_NAMES = {
    FLAGS: "flags",
    UUID16_PARTIAL: "16-bit services (partial)",
    UUID16_COMPLETE: "16-bit services",
    UUID32_PARTIAL: "32-bit services (partial)",
    UUID32_COMPLETE: "32-bit services",
    UUID128_PARTIAL: "128-bit services (partial)",
    UUID128_COMPLETE: "128-bit services",
    SHORT_NAME: "short name",
    COMPLETE_NAME: "name",
    TX_POWER: "tx power",
    CLASS_OF_DEVICE: "class of device",
    SERVICE_DATA_16: "service data",
    APPEARANCE: "appearance",
    SERVICE_DATA_32: "service data (32-bit)",
    SERVICE_DATA_128: "service data (128-bit)",
    MANUFACTURER: "manufacturer data",
}

#: Advertising flags, lowest bit first.
FLAG_BITS = (
    "LE limited discoverable",
    "LE general discoverable",
    "BR/EDR not supported",
    "LE and BR/EDR (controller)",
    "LE and BR/EDR (host)",
)

#: Company identifiers worth naming on sight. The full list is thousands long
#: and changes constantly, so this is the handful that actually turn up in a
#: room, and anything else is shown as its number rather than guessed at.
COMPANIES = {
    0x0006: "Microsoft",
    0x000F: "Broadcom",
    0x0075: "Samsung",
    0x004C: "Apple",
    0x00E0: "Google",
    0x0087: "Garmin",
    0x00D2: "Dialog Semiconductor",
    0x0117: "Bose",
    0x0131: "Cypress",
    0x0171: "Amazon",
    0x0157: "Anhui Huami",
    0x01D7: "Qingping",
    0x0499: "Ruuvi",
    0x038F: "Xiaomi",
    0x05A7: "Sonos",
    0x0059: "Nordic Semiconductor",
    0x02E5: "Espressif",
    0x0A12: "Tile",
}

#: Service UUIDs worth naming, same reasoning as COMPANIES.
SERVICES = {
    0x1800: "Generic Access",
    0x1801: "Generic Attribute",
    0x180A: "Device Information",
    0x180F: "Battery",
    0x1812: "Human Interface Device",
    0x181C: "User Data",
    0xFE9F: "Google Fast Pair",
    0xFEAA: "Eddystone",
    0xFD6F: "Exposure Notification",
    0xFEBB: "Adafruit Industries",
}

#: Appearance values, the ones a scan actually turns up.
APPEARANCES = {
    0x0000: "unknown",
    0x0040: "phone",
    0x0080: "computer",
    0x00C0: "watch",
    0x0180: "generic display",
    0x0280: "generic tag",
    0x0340: "generic media player",
    0x03C0: "human interface device",
    0x03C1: "keyboard",
    0x03C2: "mouse",
    0x0941: "heart rate sensor",
}

EDDYSTONE_UUID = 0xFEAA
_EDDYSTONE_SCHEMES = ("http://www.", "https://www.", "http://", "https://")
_EDDYSTONE_EXPANSIONS = (
    ".com/", ".org/", ".edu/", ".net/", ".info/", ".biz/", ".gov/",
    ".com", ".org", ".edu", ".net", ".info", ".biz", ".gov",
)


class Record:
    """One length-tagged advertising record."""

    __slots__ = ("type", "data")

    def __init__(self, ad_type, data):
        self.type = ad_type
        self.data = data

    @property
    def name(self):
        return AD_NAMES.get(self.type, "type 0x%02x" % self.type)

    def __repr__(self):
        return "Record(0x%02x, %r)" % (self.type, self.data)

    def __eq__(self, other):
        return (isinstance(other, Record) and other.type == self.type
                and other.data == self.data)


def parse(data):
    """Split advertising data into records, stopping at the first bad length.

    Real advertisements are padded with zero bytes to a fixed size, and a
    truncated one is not an error worth raising: a scanner that threw on a
    malformed packet would stop on the first odd device in the room. Anything
    unparseable simply ends the list.
    """
    records = []
    i = 0
    while i < len(data):
        length = data[i]
        if length == 0:              # the padding that ends every packet
            break
        if i + 1 + length > len(data):
            break                    # truncated: keep what was read
        records.append(Record(data[i + 1], bytes(data[i + 2:i + 1 + length])))
        i += 1 + length
    return records


def flags(value):
    """Describe a flags byte as the list of bits that are set."""
    return [name for bit, name in enumerate(FLAG_BITS) if value & (1 << bit)]


def company(code):
    """A company id as a name where known, and as its number where not."""
    return COMPANIES.get(code, "company 0x%04x" % code)


def service_name(uuid):
    return SERVICES.get(uuid, "0x%04x" % uuid)


def _uuid16_list(data):
    return [struct.unpack_from("<H", data, i)[0]
            for i in range(0, len(data) - 1, 2)]


def ibeacon(code, payload):
    """Decode Apple's iBeacon layout, or None if this is not one.

    Apple's manufacturer data carries several formats; an iBeacon is the one
    tagged 0x02 with 21 bytes after it. Anything else from Apple is left
    alone rather than guessed at.
    """
    if code != 0x004C or len(payload) < 23:
        return None
    if payload[0] != 0x02 or payload[1] != 0x15:
        return None
    uuid = payload[2:18].hex()
    major, minor, power = struct.unpack_from(">HHb", payload, 18)
    return {
        "uuid": "-".join((uuid[0:8], uuid[8:12], uuid[12:16], uuid[16:20],
                          uuid[20:32])),
        "major": major,
        "minor": minor,
        "tx_power": power,
    }


def eddystone(payload):
    """Decode an Eddystone frame from 0xFEAA service data, or None."""
    if not payload:
        return None
    kind = payload[0]
    if kind == 0x00 and len(payload) >= 18:          # UID
        return {"frame": "UID",
                "namespace": payload[2:12].hex(),
                "instance": payload[12:18].hex(),
                "tx_power": struct.unpack_from("b", payload, 1)[0]}
    if kind == 0x10 and len(payload) >= 3:           # URL
        scheme = payload[2]
        if scheme >= len(_EDDYSTONE_SCHEMES):
            return None
        url = _EDDYSTONE_SCHEMES[scheme]
        for byte in payload[3:]:
            if byte < len(_EDDYSTONE_EXPANSIONS):
                url += _EDDYSTONE_EXPANSIONS[byte]
            elif 0x20 <= byte < 0x7F:
                url += chr(byte)
            else:
                return None                          # not a URL after all
        return {"frame": "URL", "url": url,
                "tx_power": struct.unpack_from("b", payload, 1)[0]}
    if kind == 0x20 and len(payload) >= 14:          # TLM
        battery, temp, adverts, uptime = struct.unpack_from(">HhII", payload, 2)
        return {"frame": "TLM", "battery_mv": battery,
                "temperature_c": temp / 256.0,
                "adverts": adverts, "uptime_s": uptime / 10.0}
    return {"frame": "0x%02x" % kind}


def describe(data):
    """Turn advertising bytes into the fields worth showing.

    Returns a dict with only the keys that were present, so a caller can tell
    "no name advertised" from "advertised an empty name" - a distinction that
    matters, since a device whose name is only in its scan response looks
    nameless to a passive scan.
    """
    out = {"records": parse(data)}
    uuids = []
    for record in out["records"]:
        kind, payload = record.type, record.data
        if kind == FLAGS and payload:
            out["flags"] = flags(payload[0])
        elif kind in (COMPLETE_NAME, SHORT_NAME):
            out["name"] = payload.decode("utf-8", "replace")
            out["name_complete"] = kind == COMPLETE_NAME
        elif kind in (UUID16_COMPLETE, UUID16_PARTIAL):
            uuids += _uuid16_list(payload)
        elif kind == TX_POWER and payload:
            out["tx_power"] = struct.unpack_from("b", payload, 0)[0]
        elif kind == APPEARANCE and len(payload) >= 2:
            value = struct.unpack_from("<H", payload, 0)[0]
            out["appearance"] = APPEARANCES.get(value, "0x%04x" % value)
        elif kind == MANUFACTURER and len(payload) >= 2:
            code = struct.unpack_from("<H", payload, 0)[0]
            out["company_id"] = code
            out["company"] = company(code)
            out["manufacturer_data"] = payload[2:]
            beacon = ibeacon(code, payload[2:])
            if beacon:
                out["ibeacon"] = beacon
        elif kind == SERVICE_DATA_16 and len(payload) >= 2:
            uuid = struct.unpack_from("<H", payload, 0)[0]
            out.setdefault("service_data", {})[uuid] = payload[2:]
            if uuid == EDDYSTONE_UUID:
                frame = eddystone(payload[2:])
                if frame:
                    out["eddystone"] = frame
    if uuids:
        out["services"] = uuids
    return out


def summary(described):
    """One line for a scan listing: what this device is, as far as it says."""
    bits = []
    if "name" in described:
        bits.append(described["name"] if described.get("name_complete", True)
                    else described["name"] + "...")
    if "ibeacon" in described:
        beacon = described["ibeacon"]
        bits.append("iBeacon %s/%d/%d"
                    % (beacon["uuid"][:8], beacon["major"], beacon["minor"]))
    elif "eddystone" in described:
        frame = described["eddystone"]
        bits.append("Eddystone " + (frame.get("url") or frame["frame"]))
    elif "company" in described:
        bits.append(described["company"])
    if "appearance" in described:
        bits.append(described["appearance"])
    for uuid in described.get("services", []):
        if uuid in SERVICES:
            bits.append(SERVICES[uuid])
    return " · ".join(bits)
