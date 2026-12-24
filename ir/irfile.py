"""Read and write Flipper Zero `.ir` signal files.

The format is a small text format, so captures can move between a ZeroFlip and a
real Flipper. A file holds one or more signals separated by `#` lines:

    Filetype: IR signals file
    Version: 1
    #
    name: Power
    type: parsed
    protocol: NEC
    address: 04 00 00 00
    command: 08 00 00 00
    #
    name: Vol_up
    type: raw
    frequency: 38000
    duty_cycle: 0.330000
    data: 9000 4500 560 560 560 1690 ...

A *parsed* signal names a protocol with an address and command; a *raw* signal
is the pulse/space timings directly. address and command are little-endian hex
bytes, so `04 00 00 00` is 0x04.

Signals are plain dicts. A parsed one has name, type="parsed", protocol, address
(int), command (int); a raw one has name, type="raw", frequency, duty_cycle,
data (list of int microseconds).
"""

HEADER = "Filetype: IR signals file\nVersion: 1\n"
DEFAULT_FREQUENCY = 38000
DEFAULT_DUTY_CYCLE = 0.33


class IRFileError(Exception):
    """Raised when a .ir file cannot be parsed."""


def _hex_bytes_to_int(text):
    """'04 00 00 00' -> 0x04 (little-endian)."""
    value = 0
    for i, token in enumerate(text.split()):
        value |= int(token, 16) << (8 * i)
    return value


def int_to_hex_bytes(value, count=4):
    """0x1234 -> '34 12 00 00' (little-endian, `count` bytes)."""
    return " ".join("%02X" % ((value >> (8 * i)) & 0xFF) for i in range(count))


def _finish(signal, signals, lineno):
    if not signal:
        return
    kind = signal.get("type")
    if kind == "parsed":
        for key in ("protocol", "address", "command"):
            if key not in signal:
                raise IRFileError("parsed signal %r missing %s (line %d)"
                                  % (signal.get("name", "?"), key, lineno))
    elif kind == "raw":
        if "data" not in signal:
            raise IRFileError("raw signal %r has no data (line %d)"
                              % (signal.get("name", "?"), lineno))
    else:
        raise IRFileError("signal %r has unknown type %r (line %d)"
                          % (signal.get("name", "?"), kind, lineno))
    signals.append(signal)


def parse(text):
    """Parse the text of a .ir file into a list of signal dicts."""
    signals = []
    signal = {}
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("Filetype:") or line.startswith("Version:"):
            continue
        if line.startswith("#"):
            _finish(signal, signals, lineno)
            signal = {}
            continue
        key, sep, value = line.partition(":")
        if not sep:
            continue
        key, value = key.strip(), value.strip()
        if key == "name":
            signal["name"] = value
        elif key == "type":
            signal["type"] = value
        elif key == "protocol":
            signal["protocol"] = value
        elif key == "address":
            signal["address"] = _hex_bytes_to_int(value)
        elif key == "command":
            signal["command"] = _hex_bytes_to_int(value)
        elif key == "frequency":
            signal["frequency"] = int(value)
        elif key == "duty_cycle":
            signal["duty_cycle"] = float(value)
        elif key == "data":
            try:
                signal["data"] = [int(tok) for tok in value.split()]
            except ValueError:
                raise IRFileError("bad raw data on line %d" % lineno)
    _finish(signal, signals, len(text.splitlines()))
    return signals


def _format_signal(signal):
    lines = ["name: %s" % signal.get("name", "Unnamed")]
    kind = signal.get("type", "parsed")
    lines.append("type: %s" % kind)
    if kind == "parsed":
        lines.append("protocol: %s" % signal["protocol"])
        lines.append("address: %s" % int_to_hex_bytes(signal["address"]))
        lines.append("command: %s" % int_to_hex_bytes(signal["command"]))
    else:
        lines.append("frequency: %d" % signal.get("frequency", DEFAULT_FREQUENCY))
        lines.append("duty_cycle: %f" % signal.get("duty_cycle", DEFAULT_DUTY_CYCLE))
        lines.append("data: %s" % " ".join(str(d) for d in signal["data"]))
    return "\n".join(lines)


def format(signals):
    """Serialise signal dicts into the text of a .ir file."""
    out = HEADER
    for signal in signals:
        out += "#\n" + _format_signal(signal) + "\n"
    return out


def load(path):
    with open(path, "r", encoding="utf-8") as f:
        return parse(f.read())


def save(signals, path):
    with open(path, "w", encoding="utf-8") as f:
        f.write(format(signals))
