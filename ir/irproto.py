"""Decode and encode infrared remote-control signals.

Pure Python with no hardware dependencies, so the protocol logic can be
unit-tested on any machine - the same split that worked for the DuckyScript
compiler.

A *raw* signal is a list of durations in microseconds, alternating pulse (the
IR LED on, a "mark") and space (off), always starting with a pulse. That is the
form `ir-ctl` records and sends, and the form Flipper `.ir` "raw" signals use.

A *decoded* signal is a dict: {"protocol", "address", "command"}. encode() turns
one back into raw timings, and decode() recognises the timings of a capture.

Implemented here are the pulse-distance and pulse-width families, which cover
most TVs, set-top boxes and audio gear:

    NEC, NEC extended, Samsung32, Sony SIRC (12, 15 and 20 bit)

The Manchester-coded protocols (RC5, RC6) and Kaseikyo are not done yet; decode()
returns None for them rather than guessing. See the module README.
"""


def _within(actual, expected, tol=0.30, floor=150):
    """True if a measured duration is close enough to an expected one.

    Real captures jitter, so a proportional tolerance with a floor (for the
    short durations, where a fixed few-hundred-us wobble is a big fraction) is
    the usual way to match them.
    """
    return abs(actual - expected) <= max(expected * tol, floor)


def _bits_lsb(value, count):
    return [(value >> i) & 1 for i in range(count)]


def _from_bits_lsb(bits):
    value = 0
    for i, b in enumerate(bits):
        value |= (b & 1) << i
    return value


# --- NEC and NEC extended, and Samsung32 (same bit timing, longer header) ---

NEC_HDR_PULSE, NEC_HDR_SPACE = 9000, 4500
SAMSUNG_HDR_PULSE, SAMSUNG_HDR_SPACE = 4500, 4500
PD_PULSE = 560          # pulse-distance bit pulse, shared by NEC and Samsung
PD_ZERO_SPACE = 560
PD_ONE_SPACE = 1690


def _pd_encode(header_pulse, header_space, data_bytes):
    timings = [header_pulse, header_space]
    for byte in data_bytes:
        for bit in _bits_lsb(byte, 8):
            timings.append(PD_PULSE)
            timings.append(PD_ONE_SPACE if bit else PD_ZERO_SPACE)
    timings.append(PD_PULSE)  # trailing mark that closes the last bit
    return timings


def _pd_decode_bytes(timings, header_pulse, header_space, nbytes=4):
    """Shared pulse-distance frame reader. Returns the bytes, or None."""
    need = 2 + nbytes * 8 * 2 + 1
    if len(timings) < need:
        return None
    if not (_within(timings[0], header_pulse) and _within(timings[1], header_space)):
        return None
    bits = []
    idx = 2
    for _ in range(nbytes * 8):
        pulse, space = timings[idx], timings[idx + 1]
        idx += 2
        if not _within(pulse, PD_PULSE):
            return None
        if _within(space, PD_ONE_SPACE):
            bits.append(1)
        elif _within(space, PD_ZERO_SPACE):
            bits.append(0)
        else:
            return None
    return [_from_bits_lsb(bits[i * 8:i * 8 + 8]) for i in range(nbytes)]


def nec_encode(address, command, extended=False):
    if extended:
        data = [address & 0xFF, (address >> 8) & 0xFF, command & 0xFF, (~command) & 0xFF]
    else:
        data = [address & 0xFF, (~address) & 0xFF, command & 0xFF, (~command) & 0xFF]
    return _pd_encode(NEC_HDR_PULSE, NEC_HDR_SPACE, data)


def nec_decode(timings):
    data = _pd_decode_bytes(timings, NEC_HDR_PULSE, NEC_HDR_SPACE)
    if data is None:
        return None
    a, ai, c, ci = data
    if (c ^ ci) != 0xFF:
        return None
    if (a ^ ai) == 0xFF:
        return {"protocol": "NEC", "address": a, "command": c}
    return {"protocol": "NECext", "address": a | (ai << 8), "command": c}


def samsung_encode(address, command):
    data = [address & 0xFF, address & 0xFF, command & 0xFF, (~command) & 0xFF]
    return _pd_encode(SAMSUNG_HDR_PULSE, SAMSUNG_HDR_SPACE, data)


def samsung_decode(timings):
    data = _pd_decode_bytes(timings, SAMSUNG_HDR_PULSE, SAMSUNG_HDR_SPACE)
    if data is None:
        return None
    a, a2, c, ci = data
    if a == a2 and (c ^ ci) == 0xFF:
        return {"protocol": "Samsung32", "address": a, "command": c}
    return None


# --- Sony SIRC (12, 15, 20 bit), pulse-width coded ---

SIRC_HDR_PULSE, SIRC_SPACE = 2400, 600
SIRC_ONE_PULSE, SIRC_ZERO_PULSE = 1200, 600
# bit count -> (command bits, address bits); 20-bit carries an extra field in
# the top 8 address bits.
SIRC_LAYOUT = {12: (7, 5), 15: (7, 8), 20: (7, 13)}
SIRC_NAME = {12: "SIRC", 15: "SIRC15", 20: "SIRC20"}


def sirc_encode(address, command, bits=12):
    cmd_bits, addr_bits = SIRC_LAYOUT[bits]
    stream = _bits_lsb(command, cmd_bits) + _bits_lsb(address, addr_bits)
    timings = [SIRC_HDR_PULSE, SIRC_SPACE]
    for bit in stream:
        timings.append(SIRC_ONE_PULSE if bit else SIRC_ZERO_PULSE)
        timings.append(SIRC_SPACE)
    return timings


def sirc_decode(timings):
    if len(timings) < 2 or not (
        _within(timings[0], SIRC_HDR_PULSE) and _within(timings[1], SIRC_SPACE)
    ):
        return None
    bits = []
    idx = 2
    while idx < len(timings):
        pulse = timings[idx]
        idx += 1
        if _within(pulse, SIRC_ONE_PULSE):
            bits.append(1)
        elif _within(pulse, SIRC_ZERO_PULSE):
            bits.append(0)
        else:
            return None
        if idx < len(timings):
            if not _within(timings[idx], SIRC_SPACE):
                return None
            idx += 1
    n = len(bits)
    if n not in SIRC_LAYOUT:
        return None
    cmd_bits, addr_bits = SIRC_LAYOUT[n]
    command = _from_bits_lsb(bits[:cmd_bits])
    address = _from_bits_lsb(bits[cmd_bits:cmd_bits + addr_bits])
    return {"protocol": SIRC_NAME[n], "address": address, "command": command}


# --- registry ---------------------------------------------------------------

# Decoders are tried in order; the first match wins. NEC before Samsung because
# their bit timing is identical and only the header length differs.
_DECODERS = (nec_decode, samsung_decode, sirc_decode)

# protocol name -> (encode function, extra kwargs) for re-encoding a decoded
# signal. NECext routes through nec_encode with extended=True.
_ENCODERS = {
    "NEC": lambda a, c: nec_encode(a, c),
    "NECext": lambda a, c: nec_encode(a, c, extended=True),
    "Samsung32": samsung_encode,
    "SIRC": lambda a, c: sirc_encode(a, c, 12),
    "SIRC15": lambda a, c: sirc_encode(a, c, 15),
    "SIRC20": lambda a, c: sirc_encode(a, c, 20),
}

SUPPORTED = tuple(_ENCODERS)


def decode(timings):
    """Recognise a raw capture. Returns a decoded dict, or None if unknown."""
    for decoder in _DECODERS:
        result = decoder(timings)
        if result is not None:
            return result
    return None


def split_signal(timings, gap_us=12000, min_edges=8):
    """Split one long capture into the separate button presses it contains.

    A receiver left listening produces a stream with many frames in it - a held
    button repeats, and several buttons may be pressed. Frames are separated by
    a long idle space (tens of ms), while the gaps *within* a frame are short
    (at most the ~4.5 ms header here). Splitting on any space longer than
    gap_us therefore cuts the stream into individual signals without breaking a
    frame apart.

    Each returned signal starts and ends on a pulse. Fragments shorter than
    min_edges (stray noise, and NEC's 3-edge repeat code) are dropped.
    """
    signals = []
    current = []
    for index, duration in enumerate(timings):
        is_space = index % 2 == 1  # the stream alternates pulse, space, ...
        if is_space and duration > gap_us:
            if len(current) >= min_edges:
                signals.append(_trim_to_pulses(current))
            current = []
            continue
        current.append(duration)
    if len(current) >= min_edges:
        signals.append(_trim_to_pulses(current))
    return signals


def _trim_to_pulses(signal):
    """A signal should begin and end on a pulse; drop a dangling trailing space."""
    if len(signal) % 2 == 0:
        return signal[:-1]
    return signal


def encode(signal):
    """Turn a decoded signal dict back into raw timings."""
    protocol = signal["protocol"]
    if protocol not in _ENCODERS:
        raise ValueError("cannot encode protocol %r (known: %s)"
                         % (protocol, ", ".join(SUPPORTED)))
    return _ENCODERS[protocol](signal["address"], signal["command"])
