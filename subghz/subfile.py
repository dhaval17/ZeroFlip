"""Flipper Zero Sub-GHz `.sub` RAW file parser, writer, and OOK timing helpers.

Supports the standard Flipper Zero SubGhz RAW format:
    Filetype: Flipper SubGhz RAW File
    Version: 1
    Frequency: 433920000
    Preset: FuriHalSubGhzPresetOok650Async
    Protocol: RAW
    RAW_Data: 350 -1050 350 -1050 ...

Signed integer durations are microseconds: positive = carrier ON (HIGH on GDO0),
negative = carrier OFF (LOW on GDO0).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import protocols

FILETYPE_RAW = "Flipper SubGhz RAW File"
MAX_RAW_PER_LINE = 512

PRESET_TO_FLIPPER = {
    "AM650": "FuriHalSubGhzPresetOok650Async",
    "AM270": "FuriHalSubGhzPresetOok270Async",
    "FM238": "FuriHalSubGhzPreset2FSKDev238Async",
    "FM476": "FuriHalSubGhzPreset2FSKDev476Async",
}
FLIPPER_TO_PRESET = {v: k for k, v in PRESET_TO_FLIPPER.items()}


class SubFileError(ValueError):
    """Raised when a `.sub` file is malformed or unsupported."""


@dataclass
class SubFile:
    frequency_hz: int
    preset: str = "FuriHalSubGhzPresetOok650Async"
    raw_data: list[int] = field(default_factory=list)
    version: int = 1
    filetype: str = FILETYPE_RAW
    protocol: str = "RAW"

    @property
    def short_preset(self) -> str:
        return FLIPPER_TO_PRESET.get(self.preset, self.preset)

    def to_text(self) -> str:
        preset_name = PRESET_TO_FLIPPER.get(self.preset.upper(), self.preset)
        lines = [
            f"Filetype: {self.filetype}",
            f"Version: {self.version}",
            f"Frequency: {int(self.frequency_hz)}",
            f"Preset: {preset_name}",
            f"Protocol: {self.protocol}",
        ]
        for i in range(0, len(self.raw_data), MAX_RAW_PER_LINE):
            chunk = self.raw_data[i : i + MAX_RAW_PER_LINE]
            lines.append("RAW_Data: " + " ".join(str(int(v)) for v in chunk))
        return "\n".join(lines) + "\n"

    def save(self, path: str | Path) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(self.to_text(), encoding="utf-8")
        return p


def load_sub_file(path: str | Path) -> SubFile:
    text = Path(path).read_text(encoding="utf-8")
    return parse_sub_text(text)


def parse_sub_text(text: str) -> SubFile:
    fields: dict[str, str] = {}
    raw: list[int] = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if ":" not in s:
            continue
        key, val = s.split(":", 1)
        key = key.strip()
        val = val.strip()
        if key == "RAW_Data":
            for tok in val.split():
                raw.append(int(tok))
        else:
            fields[key] = val

    if "Frequency" not in fields:
        raise SubFileError("Missing Frequency field in .sub file.")
    filetype = fields.get("Filetype", FILETYPE_RAW)
    protocol = fields.get("Protocol", "RAW")
    if protocol != "RAW":
        raise SubFileError(f"Unsupported .sub protocol '{protocol}' (only RAW supported).")
    return SubFile(
        frequency_hz=int(fields["Frequency"]),
        preset=fields.get("Preset", "FuriHalSubGhzPresetOok650Async"),
        raw_data=raw,
        version=int(fields.get("Version", "1")),
        filetype=filetype,
        protocol=protocol,
    )


def filter_glitches(pulses: list[int], min_us: int = 80) -> list[int]:
    """Merge pulses shorter than `min_us` into their neighbors, preserving polarity.

    Input/output are alternating signed microsecond durations.
    """
    if min_us <= 0 or not pulses:
        return list(pulses)
    out: list[int] = []
    for p in pulses:
        if p == 0:
            continue
        if not out:
            if abs(p) >= min_us:
                out.append(p)
            continue
        # Same sign -> merge directly.
        if (p > 0) == (out[-1] > 0):
            out[-1] += p
            continue
        if abs(p) < min_us:
            # Absorb short glitch into previous pulse (keeping its sign).
            out[-1] += abs(p) if out[-1] > 0 else -abs(p)
        else:
            out.append(p)
    return out


def split_bursts(pulses: list[int], gap_us: int = 5_000, min_pulses: int = 16) -> list[list[int]]:
    """Split a continuous signed pulse stream into individual transmission bursts."""
    bursts: list[list[int]] = []
    cur: list[int] = []
    for p in pulses:
        if p < 0 and abs(p) >= gap_us:
            if len(cur) >= min_pulses:
                bursts.append(cur)
            cur = []
            continue
        if not cur and p < 0:
            continue  # drop leading silence
        cur.append(p)
    if len(cur) >= min_pulses:
        bursts.append(cur)
    return bursts


@dataclass
class PulseStats:
    count: int
    total_ms: float
    high_min_us: int
    high_max_us: int
    low_min_us: int
    low_max_us: int
    te_estimate_us: float | None


def analyze_burst(burst: list[int]) -> PulseStats:
    highs = [p for p in burst if p > 0]
    lows = [abs(p) for p in burst if p < 0]
    total_us = sum(abs(p) for p in burst)
    # Estimate base pulse element (TE) from the shortest 25% of positive pulses.
    te = None
    if highs:
        sh = sorted(highs)
        k = max(1, len(sh) // 4)
        te = sum(sh[:k]) / k
    return PulseStats(
        count=len(burst),
        total_ms=total_us / 1000.0,
        high_min_us=min(highs) if highs else 0,
        high_max_us=max(highs) if highs else 0,
        low_min_us=min(lows) if lows else 0,
        low_max_us=max(lows) if lows else 0,
        te_estimate_us=te,
    )


@dataclass
class EV1527Decode:
    code: int       # 24-bit integer
    address: int    # upper 20 bits (EV1527 convention)
    button: int     # lower 4 bits (EV1527 convention)
    te_us: float


def decode_ev1527(burst: list[int], *, max_ratio_err: float = 0.45) -> EV1527Decode | None:
    """Attempt to decode a single EV1527 / PT2262-style 24-bit OOK frame.

    Each bit is encoded as a (HIGH, LOW) pair:
      - '0': short HIGH (1 TE), long LOW (3 TE)
      - '1': long HIGH (3 TE), short LOW (1 TE)
    Expects 24 bit pairs (48 pulses), optionally followed by a sync HIGH pulse.
    """
    # Trim leading LOW if present.
    i = 0
    while i < len(burst) and burst[i] < 0:
        i += 1
    seq = burst[i:]
    # Strip trailing sync pulse if we have 49 pulses (24 pairs + final HIGH).
    if len(seq) == 49 and seq[-1] > 0:
        seq = seq[:48]
    elif len(seq) >= 50 and seq[48] > 0 and seq[49] < 0 and abs(seq[49]) > seq[48] * 8:
        seq = seq[:48]
    if len(seq) != 48:
        return None

    # Validate alternating HIGH, LOW pairs and compute per-pair total period.
    te_samples: list[float] = []
    bits = 0
    for b in range(24):
        hi = seq[2 * b]
        lo_signed = seq[2 * b + 1]
        if hi <= 0 or lo_signed >= 0:
            return None
        lo = abs(lo_signed)
        period = hi + lo
        te = period / 4.0
        if te < 80 or te > 2000:
            return None
        te_samples.append(te)
        ratio = hi / lo
        # '0' has hi/lo ~ 1/3 (0.333); '1' has hi/lo ~ 3.0.
        if (1.0 / 3.0) * (1 - max_ratio_err) <= ratio <= (1.0 / 3.0) * (1 + max_ratio_err * 2.0):
            bit = 0
        elif 3.0 * (1 - max_ratio_err) <= ratio <= 3.0 * (1 + max_ratio_err * 1.5):
            bit = 1
        else:
            return None
        bits = (bits << 1) | bit

    avg_te = sum(te_samples) / len(te_samples)
    # Check TE consistency across the whole frame.
    if any(abs(t - avg_te) / avg_te > 0.35 for t in te_samples):
        return None

    return EV1527Decode(
        code=bits,
        address=(bits >> 4) & 0xFFFFF,
        button=bits & 0xF,
        te_us=avg_te,
    )


def format_consensus(bursts: list[list[int]]) -> list[str]:
    """Summarize repeated protocol decodes across `bursts` (EV1527, HT12E, Came, Nice FLO)."""
    counts: dict[tuple[str, int, int, str], list[float]] = {}
    for b in bursts:
        dec = protocols.decode_burst_primary(b)
        if dec is None:
            continue
        key = (dec.protocol, dec.code, dec.bit_len, dec.detail)
        counts.setdefault(key, []).append(dec.te_us)
    if not counts:
        return []
    lines = ["  Decoded consensus:"]
    ordered = sorted(counts.items(), key=lambda kv: len(kv[1]), reverse=True)
    for (proto, code, bit_len, detail), tes in ordered:
        avg_te = sum(tes) / len(tes)
        digits = (bit_len + 3) // 4
        extra = ""
        if proto == "EV1527":
            extra = f"  tri={protocols.pt2262_tristate(code, bit_len)}"
        lines.append(
            f"    {proto}: 0x{code:0{digits}X}  ({detail}, TE={avg_te:.0f} us)"
            f"{extra}  x{len(tes)}/{len(bursts)} frames"
        )
    return lines


def summarize_bursts(bursts: list[list[int]]) -> list[str]:
    """Return human-readable summary lines for captured bursts."""
    lines: list[str] = []
    for idx, b in enumerate(bursts, 1):
        st = analyze_burst(b)
        dec = protocols.decode_burst_primary(b)
        te_str = f"{st.te_estimate_us:.0f} us" if st.te_estimate_us else "?"
        base = (
            f"  Burst #{idx:2d}: {st.count:3d} pulses  {st.total_ms:6.1f} ms  "
            f"H[{st.high_min_us}..{st.high_max_us}] L[{st.low_min_us}..{st.low_max_us}] us  "
            f"TE~{te_str}"
        )
        if dec is not None:
            base += f"  ==> {dec.protocol} {dec.hex_str} ({dec.detail}, TE={dec.te_us:.0f} us)"
        lines.append(base)
    return lines


# ── Timing histogram, waveform trace, anomaly diff & clean export ────────────

@dataclass
class PulseCluster:
    center_us: float
    min_us: int
    max_us: int
    count: int


def cluster_pulses(values: list[int], *, gap_ratio: float = 1.6) -> list[PulseCluster]:
    """Group positive microsecond durations into natural clusters via ratio gaps."""
    pos = sorted(abs(v) for v in values if v != 0)
    if not pos:
        return []
    groups: list[list[int]] = [[pos[0]]]
    for v in pos[1:]:
        prev_med = groups[-1][len(groups[-1]) // 2]
        if v > prev_med * gap_ratio:
            groups.append([v])
        else:
            groups[-1].append(v)
    return [
        PulseCluster(
            center_us=sum(g) / len(g),
            min_us=g[0],
            max_us=g[-1],
            count=len(g),
        )
        for g in groups
    ]


def _label_clusters(clusters: list[PulseCluster], *, is_low: bool) -> list[str]:
    if not clusters:
        return []
    base = clusters[0].center_us
    labels: list[str] = []
    for c in clusters:
        ratio = c.center_us / base if base > 0 else 1.0
        if is_low and ratio >= 6.0:
            labels.append("sync")
        elif ratio < 1.5:
            labels.append("short")
        elif ratio < 4.0:
            labels.append("long")
        else:
            labels.append(f"x{ratio:.1f}")
    return labels


def format_pulse_histogram(raw_data: list[int], *, width: int = 20) -> list[str]:
    """Format clustered HIGH and LOW timing histograms for quick reverse-engineering."""
    highs = [p for p in raw_data if p > 0]
    lows = [abs(p) for p in raw_data if p < 0]
    lines = ["  Pulse-width histogram:"]
    for title, vals, is_low in (("HIGH", highs, False), ("LOW ", lows, True)):
        clusters = cluster_pulses(vals)
        if not clusters:
            lines.append(f"    {title}: (none)")
            continue
        labels = _label_clusters(clusters, is_low=is_low)
        max_cnt = max(c.count for c in clusters)
        for c, lbl in zip(clusters, labels):
            bar_n = max(1, int(round(c.count / max_cnt * width)))
            bar = "█" * bar_n + " " * (width - bar_n)
            lines.append(
                f"    {title} ~{c.center_us:6.0f} us ({lbl:5s}) |{bar}| "
                f"x{c.count:4d}  [{c.min_us}..{c.max_us} us]"
            )
    return lines


def format_anomalies(bursts: list[list[int]]) -> list[str]:
    """Flag bursts that differ from the consensus frame, length, or TE."""
    if len(bursts) < 2:
        return []
    len_counts: dict[int, int] = {}
    dec_counts: dict[tuple[str, int, int], int] = {}
    tes: list[float] = []
    per_burst_dec = [protocols.decode_burst_primary(b) for b in bursts]
    for b, dec in zip(bursts, per_burst_dec):
        len_counts[len(b)] = len_counts.get(len(b), 0) + 1
        if dec is not None:
            k = (dec.protocol, dec.code, dec.bit_len)
            dec_counts[k] = dec_counts.get(k, 0) + 1
            tes.append(dec.te_us)

    mode_len = max(len_counts, key=lambda k: len_counts[k])
    cons_key = max(dec_counts, key=lambda k: dec_counts[k]) if dec_counts else None
    avg_te = (sum(tes) / len(tes)) if tes else None

    issues: list[str] = []
    for idx, (b, dec) in enumerate(zip(bursts, per_burst_dec), 1):
        notes: list[str] = []
        if len(b) < mode_len:
            notes.append(f"truncated ({len(b)}/{mode_len} pulses)")
        elif len(b) > mode_len:
            notes.append(f"extra pulses ({len(b)}/{mode_len})")
        if cons_key is not None:
            c_proto, c_code, c_bits = cons_key
            if dec is None:
                if len(b) == mode_len:
                    notes.append(f"failed {c_proto} decode")
            elif dec.protocol != c_proto or dec.bit_len != c_bits:
                notes.append(f"different protocol ({dec.protocol} {dec.hex_str})")
            elif dec.code != c_code:
                diff = dec.code ^ c_code
                flipped = [
                    c_bits - 1 - pos
                    for pos in range(c_bits)
                    if (diff >> pos) & 1
                ]
                notes.append(f"code {dec.hex_str} != 0x{c_code:0{(c_bits + 3) // 4}X} (bits {flipped})")
            if dec is not None and avg_te and abs(dec.te_us - avg_te) / avg_te > 0.10:
                notes.append(f"TE drift ({dec.te_us:.0f} vs {avg_te:.0f} us)")
        if notes:
            issues.append(f"    Burst #{idx:2d}: " + "; ".join(notes))

    if not issues:
        return ["  Anomalies: none (all bursts match consensus)"]
    return [f"  Anomalies ({len(issues)} burst(s)):"] + issues


def _group_bits(bits: str, group: int = 4) -> str:
    return " ".join(bits[i : i + group] for i in range(0, len(bits), group))


def format_waveform(burst: list[int], burst_num: int = 1, *, max_cols: int = 72) -> list[str]:
    """Render a compact ASCII logic-analyzer waveform + grouped binary for one burst."""
    st = analyze_burst(burst)
    te = st.te_estimate_us or 300.0
    # Convert durations into proportional symbol slots (1 slot ~= 1 TE, clamped 1..10).
    wave_chars: list[str] = []
    for p in burst:
        slots = max(1, min(10, int(round(abs(p) / te))))
        wave_chars.append(("▀" if p > 0 else "▄") * slots)
    wave = "".join(wave_chars)

    lines = [
        f"  Waveform — Burst #{burst_num} ({st.count} pulses, {st.total_ms:.1f} ms, TE~{te:.0f} us):"
    ]
    for i in range(0, len(wave), max_cols):
        lines.append("    " + wave[i : i + max_cols])

    decs = protocols.decode_burst_all(burst)
    for d in decs:
        if d.protocol == "PT2262":
            lines.append(f"    PT2262 tri : {d.detail}")
        else:
            lines.append(
                f"    {d.protocol:<10s}: {d.hex_str}  [{_group_bits(d.bits)}]  ({d.detail})"
            )

    # Compact timing pairs preview (first 16 pairs on clean lines).
    pairs = []
    for i in range(0, len(burst), 2):
        hi = burst[i]
        if i + 1 < len(burst):
            pairs.append(f"{hi:+d}/{burst[i + 1]:+d}")
        else:
            pairs.append(f"{hi:+d}")
    lines.append("    Timings (us):")
    for i in range(0, len(pairs), 8):
        lines.append("      " + "  ".join(pairs[i : i + 8]))
    return lines


def preview_sub_file(path: str | Path, *, gap_us: int = 5_000, glitch_us: int = 60, min_pulses: int = 16) -> str:
    """Return a concise one-line metadata preview for file-picker menus."""
    try:
        sf = load_sub_file(path)
    except Exception as exc:
        return f"[unreadable: {exc}]"
    cleaned = filter_glitches(sf.raw_data, min_us=glitch_us)
    bursts = split_bursts(cleaned, gap_us=gap_us, min_pulses=min_pulses)
    counts: dict[str, int] = {}
    for b in bursts:
        d = protocols.decode_burst_primary(b)
        if d is not None:
            key = f"{d.protocol} {d.hex_str}"
            counts[key] = counts.get(key, 0) + 1
    top = ""
    if counts:
        label, n = max(counts.items(), key=lambda kv: kv[1])
        top = f" · {label} ({n}/{len(bursts)})"
    return f"[{sf.frequency_hz / 1e6:.2f} MHz · {sf.short_preset} · {len(bursts)} bursts{top}]"


def export_clean_raw_sub(
    sf: SubFile,
    out_path: str | Path,
    bursts: list[list[int]],
    *,
    burst_index: int | None = None,
    repeats: int = 1,
    repeat_gap_us: int = 10_350,
) -> tuple[Path, int]:
    """Write a trimmed Flipper RAW `.sub` keeping only clean consensus/selected burst(s)."""
    if not bursts:
        raise SubFileError("No bursts available to export.")
    if burst_index is not None:
        if not (1 <= burst_index <= len(bursts)):
            raise SubFileError(f"Burst #{burst_index} out of range (1..{len(bursts)}).")
        selected = [bursts[burst_index - 1]] * max(1, repeats)
    else:
        # Keep only bursts matching the modal pulse count & primary consensus decode.
        len_counts: dict[int, int] = {}
        for b in bursts:
            len_counts[len(b)] = len_counts.get(len(b), 0) + 1
        mode_len = max(len_counts, key=lambda k: len_counts[k])
        clean = [b for b in bursts if len(b) == mode_len]
        if not clean:
            clean = list(bursts)
        selected = clean * max(1, repeats)

    raw_out: list[int] = []
    for i, b in enumerate(selected):
        if i > 0:
            raw_out.append(-abs(repeat_gap_us))
        raw_out.extend(b)
    out = SubFile(frequency_hz=sf.frequency_hz, preset=sf.preset, raw_data=raw_out)
    return (out.save(out_path), len(selected))
