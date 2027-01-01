"""Pure-Python OOK protocol decoders and Flipper `.sub` key-file exporters.

Supports:
  - EV1527 (24-bit: 20-bit address + 4-bit button)
  - PT2262 tri-state view (12 symbols: '0', '1', 'F', '?' from 24-bit frame)
  - HT12E (12-bit: 8-bit address + 4-bit data)
  - Came (12-bit / 24-bit, LOW-first pulse-distance/width encoding)
  - Nice FLO (12-bit / 24-bit, ~700 us TE, LOW-first encoding)

Also formats Flipper Zero `Protocol: Princeton` `.sub` key files.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class ProtocolDecode:
    protocol: str
    code: int
    bit_len: int
    te_us: float
    detail: str
    bits: str

    @property
    def hex_str(self) -> str:
        digits = (self.bit_len + 3) // 4
        return f"0x{self.code:0{digits}X}"


def _trim_leading_low(burst: list[int]) -> list[int]:
    i = 0
    while i < len(burst) and burst[i] < 0:
        i += 1
    return burst[i:]


def _trim_leading_high(burst: list[int]) -> list[int]:
    i = 0
    while i < len(burst) and burst[i] > 0:
        i += 1
    return burst[i:]


def pt2262_tristate(code: int, bit_len: int = 24) -> str:
    """Interpret pairs of bits as PT2262 tri-state symbols (00=0, 11=1, 01=F, 10=?)."""
    if bit_len % 2 != 0:
        return ""
    sym_map = {0b00: "0", 0b11: "1", 0b01: "F", 0b10: "?"}
    out = []
    for shift in range(bit_len - 2, -1, -2):
        out.append(sym_map[(code >> shift) & 0b11])
    return "".join(out)


def _decode_hl_1to3(
    burst: list[int],
    n_bits: int,
    *,
    max_ratio_err: float = 0.45,
    te_min: float = 80.0,
    te_max: float = 2000.0,
) -> tuple[int, float] | None:
    """Decode `(HIGH, LOW)` pairs using 1:3 / 3:1 duty encoding (EV1527 / PT2262 / HT12E)."""
    seq = _trim_leading_low(burst)
    needed = n_bits * 2
    if len(seq) == needed + 1 and seq[-1] > 0:
        seq = seq[:needed]
    elif len(seq) >= needed + 2 and seq[needed] > 0 and seq[needed + 1] < 0 and abs(seq[needed + 1]) > seq[needed] * 6:
        seq = seq[:needed]
    if len(seq) != needed:
        return None

    te_samples: list[float] = []
    bits = 0
    for b in range(n_bits):
        hi = seq[2 * b]
        lo_signed = seq[2 * b + 1]
        if hi <= 0 or lo_signed >= 0:
            return None
        lo = abs(lo_signed)
        te = (hi + lo) / 4.0
        if not (te_min <= te <= te_max):
            return None
        te_samples.append(te)
        ratio = hi / lo
        if (1.0 / 3.0) * (1 - max_ratio_err) <= ratio <= (1.0 / 3.0) * (1 + max_ratio_err * 2.0):
            bit = 0
        elif 3.0 * (1 - max_ratio_err) <= ratio <= 3.0 * (1 + max_ratio_err * 1.5):
            bit = 1
        else:
            return None
        bits = (bits << 1) | bit

    avg_te = sum(te_samples) / len(te_samples)
    if any(abs(t - avg_te) / avg_te > 0.35 for t in te_samples):
        return None
    return (bits, avg_te)


def _decode_lh_1to2(
    burst: list[int],
    n_bits: int,
    *,
    te_min: float,
    te_max: float,
    max_ratio_err: float = 0.40,
) -> tuple[int, float] | None:
    """Decode `(LOW, HIGH)` pairs using 1:2 / 2:1 encoding (Came / Nice FLO).

    Accepts optional single leading pilot HIGH pulse (`+TE`) before the first LOW.
    '0' = 1T LOW + 2T HIGH, '1' = 2T LOW + 1T HIGH.
    """
    seq = _trim_leading_low(burst)
    needed = n_bits * 2
    if len(seq) == needed + 1 and seq[0] > 0:
        seq = seq[1:]  # skip pilot HIGH pulse
    elif len(seq) != needed:
        seq = _trim_leading_high(burst)
        if len(seq) != needed:
            return None
    if len(seq) != needed:
        return None

    te_samples: list[float] = []
    bits = 0
    for b in range(n_bits):
        lo_signed = seq[2 * b]
        hi = seq[2 * b + 1]
        if lo_signed >= 0 or hi <= 0:
            return None
        lo = abs(lo_signed)
        te = (lo + hi) / 3.0
        if not (te_min <= te <= te_max):
            return None
        te_samples.append(te)
        ratio = lo / hi
        if 0.5 * (1 - max_ratio_err) <= ratio <= 0.5 * (1 + max_ratio_err):
            bit = 0
        elif 2.0 * (1 - max_ratio_err) <= ratio <= 2.0 * (1 + max_ratio_err):
            bit = 1
        else:
            return None
        bits = (bits << 1) | bit

    avg_te = sum(te_samples) / len(te_samples)
    if any(abs(t - avg_te) / avg_te > 0.30 for t in te_samples):
        return None
    return (bits, avg_te)


def decode_ev1527_proto(burst: list[int]) -> ProtocolDecode | None:
    res = _decode_hl_1to3(burst, 24)
    if res is None:
        return None
    code, te = res
    addr = (code >> 4) & 0xFFFFF
    btn = code & 0xF
    return ProtocolDecode(
        protocol="EV1527",
        code=code,
        bit_len=24,
        te_us=te,
        detail=f"addr=0x{addr:05X}, btn=0x{btn:X}",
        bits=f"{code:024b}",
    )


def decode_pt2262_proto(burst: list[int]) -> ProtocolDecode | None:
    res = _decode_hl_1to3(burst, 24)
    if res is None:
        return None
    code, te = res
    tri = pt2262_tristate(code, 24)
    # Only emit PT2262 separately when the tri-state view is cleanly informative.
    return ProtocolDecode(
        protocol="PT2262",
        code=code,
        bit_len=24,
        te_us=te,
        detail=f"tri={tri}",
        bits=f"{code:024b}",
    )


def decode_ht12e_proto(burst: list[int]) -> ProtocolDecode | None:
    res = _decode_hl_1to3(burst, 12, te_min=150.0, te_max=1500.0)
    if res is None:
        return None
    code, te = res
    addr = (code >> 4) & 0xFF
    data = code & 0xF
    return ProtocolDecode(
        protocol="HT12E",
        code=code,
        bit_len=12,
        te_us=te,
        detail=f"addr=0x{addr:02X}, data=0x{data:X}",
        bits=f"{code:012b}",
    )


def decode_came_proto(burst: list[int]) -> ProtocolDecode | None:
    for n_bits in (12, 24):
        res = _decode_lh_1to2(burst, n_bits, te_min=200.0, te_max=480.0)
        if res is not None:
            code, te = res
            return ProtocolDecode(
                protocol=f"Came-{n_bits}",
                code=code,
                bit_len=n_bits,
                te_us=te,
                detail=f"{n_bits}-bit",
                bits=f"{code:0{n_bits}b}",
            )
    return None


def decode_nice_flo_proto(burst: list[int]) -> ProtocolDecode | None:
    for n_bits in (12, 24):
        res = _decode_lh_1to2(burst, n_bits, te_min=520.0, te_max=920.0)
        if res is not None:
            code, te = res
            return ProtocolDecode(
                protocol=f"NiceFLO-{n_bits}",
                code=code,
                bit_len=n_bits,
                te_us=te,
                detail=f"{n_bits}-bit",
                bits=f"{code:0{n_bits}b}",
            )
    return None


def decode_burst_all(burst: list[int]) -> list[ProtocolDecode]:
    """Return every protocol decoder match for `burst` (primary first)."""
    out: list[ProtocolDecode] = []
    ev = decode_ev1527_proto(burst)
    if ev is not None:
        out.append(ev)
        pt = decode_pt2262_proto(burst)
        if pt is not None:
            out.append(pt)
        return out
    for fn in (decode_ht12e_proto, decode_came_proto, decode_nice_flo_proto):
        dec = fn(burst)
        if dec is not None:
            out.append(dec)
    return out


def decode_burst_primary(burst: list[int]) -> ProtocolDecode | None:
    matches = decode_burst_all(burst)
    return matches[0] if matches else None


def format_princeton_sub(
    frequency_hz: int,
    preset: str,
    code: int,
    te_us: int | float,
    *,
    bit_len: int = 24,
) -> str:
    """Format a Flipper Zero `Protocol: Princeton` `.sub` key file."""
    key_bytes = (code & ((1 << 64) - 1)).to_bytes(8, "big")
    key_hex = " ".join(f"{b:02X}" for b in key_bytes)
    return "\n".join([
        "Filetype: Flipper SubGhz Key File",
        "Version: 1",
        f"Frequency: {int(frequency_hz)}",
        f"Preset: {preset}",
        "Protocol: Princeton",
        f"Bit: {int(bit_len)}",
        f"Key: {key_hex}",
        f"TE: {int(round(te_us))}",
    ]) + "\n"


# ── Custom signal encoders (for built-in composer) ───────────────────────────

COMPOSER_PROTOCOLS = (
    "ev1527",
    "pt2262",
    "ht12e",
    "came12",
    "came24",
    "nice12",
    "nice24",
    "bits-pwm",
    "bits-ook",
    "bits-manchester",
    "raw",
)


def _merge_same_sign(pulses: list[int]) -> list[int]:
    out: list[int] = []
    for p in pulses:
        if p == 0:
            continue
        if out and ((p > 0) == (out[-1] > 0)):
            out[-1] += p
        else:
            out.append(p)
    return out


def _parse_int_value(value: str, bit_len: int) -> int:
    s = value.strip().replace("_", "").replace(" ", "").replace(":", "")
    if s.lower().startswith("0b"):
        num = int(s, 2)
    elif s.lower().startswith("0x"):
        num = int(s, 16)
    elif all(c in "0123456789abcdefABCDEF" for c in s):
        num = int(s, 16)
    else:
        raise ValueError(f"Invalid hex/binary value: '{value}'")
    max_val = (1 << bit_len) - 1
    if not (0 <= num <= max_val):
        raise ValueError(f"Value 0x{num:X} exceeds {bit_len} bits (max 0x{max_val:X}).")
    return num


def _parse_bits(value: str) -> str:
    bits = "".join(c for c in value if c not in " _-,\t")
    if not bits or any(c not in "01" for c in bits):
        raise ValueError(f"Expected binary string of 0s and 1s, got '{value}'.")
    return bits


def encode_hl_1to3(code: int, n_bits: int, te_us: int = 334, sync_low_us: int | None = None) -> list[int]:
    """Encode `(HIGH, LOW)` 1:3 / 3:1 OOK frame (EV1527 / PT2262 / HT12E)."""
    out: list[int] = []
    for shift in range(n_bits - 1, -1, -1):
        if (code >> shift) & 1:
            out.extend([3 * te_us, -te_us])
        else:
            out.extend([te_us, -3 * te_us])
    sync = sync_low_us if sync_low_us is not None else 31 * te_us
    out.append(te_us)
    if sync > 0:
        out.append(-abs(sync))
    return out


def encode_lh_1to2(
    code: int,
    n_bits: int,
    te_us: int = 320,
    sync_low_us: int | None = None,
) -> list[int]:
    """Encode `(LOW, HIGH)` 1:2 / 2:1 OOK frame with pilot HIGH pulse (Came / Nice FLO)."""
    out: list[int] = [te_us]
    for shift in range(n_bits - 1, -1, -1):
        if (code >> shift) & 1:
            out.extend([-2 * te_us, te_us])
        else:
            out.extend([-te_us, 2 * te_us])
    if sync_low_us and sync_low_us > 0:
        out.append(-abs(sync_low_us))
    return out


def encode_pt2262_tristate(symbols: str, te_us: int = 334, sync_low_us: int | None = None) -> tuple[list[int], int]:
    """Encode 12 PT2262 tri-state symbols (`0`, `1`, `F`/`f`) -> `(pulses, 24bit_code)`."""
    clean = "".join(c for c in symbols.upper() if c not in " _-,\t")
    if len(clean) != 12 or any(c not in "01F" for c in clean):
        raise ValueError(f"PT2262 tri-state requires exactly 12 chars of 0/1/F (got '{symbols}').")
    pair_map = {"0": 0b00, "1": 0b11, "F": 0b01}
    code = 0
    for ch in clean:
        code = (code << 2) | pair_map[ch]
    return (encode_hl_1to3(code, 24, te_us=te_us, sync_low_us=sync_low_us), code)


def encode_raw_bits(bits_str: str, mode: str = "pwm", te_us: int = 350, sync_low_us: int | None = None) -> list[int]:
    """Encode arbitrary binary string using `pwm`, `ook`, or `manchester`."""
    bits = _parse_bits(bits_str)
    out: list[int] = []
    if mode == "pwm":
        for ch in bits:
            out.extend([3 * te_us, -te_us] if ch == "1" else [te_us, -3 * te_us])
        out.append(te_us)
    elif mode == "ook":
        for ch in bits:
            out.append(te_us if ch == "1" else -te_us)
    elif mode == "manchester":
        for ch in bits:
            out.extend([te_us, -te_us] if ch == "0" else [-te_us, te_us])
    else:
        raise ValueError(f"Unknown bit mode '{mode}'.")
    if sync_low_us and sync_low_us > 0:
        out.append(-abs(sync_low_us))
    return _merge_same_sign(out)


def parse_raw_timings(spec: str) -> list[int]:
    """Parse space/comma-separated signed microsecond durations (e.g. '350 -1050 1050 -350')."""
    toks = [t for t in spec.replace(",", " ").split() if t]
    if not toks:
        raise ValueError("No raw timings provided.")
    pulses = [int(t) for t in toks]
    if any(p == 0 for p in pulses):
        raise ValueError("Raw pulse durations must be non-zero.")
    return pulses


def encode_custom_signal(
    protocol: str,
    value: str,
    *,
    te_us: int | None = None,
    sync_low_us: int | None = None,
) -> tuple[list[int], int | None, int | None, str]:
    """Return `(pulses_us, te_used, princeton_code_or_None, label)` for any composer protocol."""
    key = protocol.lower()
    if key == "ev1527":
        te = te_us if te_us is not None else 334
        code = _parse_int_value(value, 24)
        return (encode_hl_1to3(code, 24, te_us=te, sync_low_us=sync_low_us), te, code, f"EV1527_0x{code:06X}")
    if key == "pt2262":
        te = te_us if te_us is not None else 334
        pulses, code = encode_pt2262_tristate(value, te_us=te, sync_low_us=sync_low_us)
        return (pulses, te, code, f"PT2262_0x{code:06X}")
    if key == "ht12e":
        te = te_us if te_us is not None else 350
        code = _parse_int_value(value, 12)
        return (encode_hl_1to3(code, 12, te_us=te, sync_low_us=sync_low_us), te, None, f"HT12E_0x{code:03X}")
    if key == "came12":
        te = te_us if te_us is not None else 320
        code = _parse_int_value(value, 12)
        return (encode_lh_1to2(code, 12, te_us=te, sync_low_us=sync_low_us), te, None, f"Came12_0x{code:03X}")
    if key == "came24":
        te = te_us if te_us is not None else 320
        code = _parse_int_value(value, 24)
        return (encode_lh_1to2(code, 24, te_us=te, sync_low_us=sync_low_us), te, None, f"Came24_0x{code:06X}")
    if key == "nice12":
        te = te_us if te_us is not None else 700
        code = _parse_int_value(value, 12)
        return (encode_lh_1to2(code, 12, te_us=te, sync_low_us=sync_low_us), te, None, f"Nice12_0x{code:03X}")
    if key == "nice24":
        te = te_us if te_us is not None else 700
        code = _parse_int_value(value, 24)
        return (encode_lh_1to2(code, 24, te_us=te, sync_low_us=sync_low_us), te, None, f"Nice24_0x{code:06X}")
    if key in ("bits-pwm", "bits-ook", "bits-manchester"):
        te = te_us if te_us is not None else 350
        mode = key.split("-", 1)[1]
        pulses = encode_raw_bits(value, mode=mode, te_us=te, sync_low_us=sync_low_us)
        return (pulses, te, None, f"bits_{mode}")
    if key == "raw":
        return (parse_raw_timings(value), None, None, "raw_custom")
    raise ValueError(f"Unsupported protocol '{protocol}'. Choices: {', '.join(COMPOSER_PROTOCOLS)}.")
