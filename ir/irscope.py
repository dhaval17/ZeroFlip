"""Render IR signals for the live monitor.

Pure Python with no hardware and no I/O, so the drawing is unit-tested on any
machine — the same split as `irproto.py` and `irfile.py`. `zeroflip_ir.py
monitor` feeds captured frames through here and prints the result.

A frame is the usual list of microsecond durations, alternating pulse and
space and starting with a pulse.
"""

# A square wave drawn with one row of block characters: the mark sits at full
# height, the space on the baseline.
MARK = "\u2588"   # full block
SPACE = "\u2581"  # lower one-eighth block

DEFAULT_WIDTH = 44


ELLIPSIS = "\u2026"


def waveform(timings, width=DEFAULT_WIDTH):
    """Draw a frame as a proportional square wave, at most `width` wide.

    Each duration takes a share of the width in proportion to its length, but
    never less than one character — a 560 us NEC bit pulse would otherwise
    vanish beside a 9 ms header and the shape would be unreadable.

    That floor means a long frame cannot always fit: NEC carries 32 bits, so
    67 edges need 67 characters before anything is scaled. Rather than squash
    it into mush, the wave is cut off at `width` and marked with an ellipsis.
    Pass a wider `width` on a roomy terminal to see the rest.
    """
    if not timings or width < 1:
        return ""

    total = sum(timings)
    if total <= 0:
        return ""

    # Width is shared out by cumulative position rather than per-duration
    # rounding: rounding each edge on its own makes every one creep up by
    # half a cell, and twenty-five of those overshoot the line badly.
    out = []
    filled = 0
    elapsed = 0
    for i, duration in enumerate(timings):
        elapsed += duration
        boundary = round(elapsed / total * width)
        cells = max(1, boundary - filled)
        filled += cells
        out.append((MARK if i % 2 == 0 else SPACE) * cells)
    wave = "".join(out)

    if len(wave) > width:
        return wave[:max(0, width - 1)] + ELLIPSIS
    return wave


def summarise(timings):
    """Shape of a frame: header, edge count and how long it lasts."""
    return {
        "edges": len(timings),
        "duration_us": sum(timings),
        "header_pulse": timings[0] if timings else 0,
        "header_space": timings[1] if len(timings) > 1 else 0,
    }


def describe_frame(decoded, timings):
    """The identifying half of a monitor line: protocol and payload, or shape.

    `decoded` is irproto.decode()'s result, or None when nothing recognised it.
    """
    if decoded:
        return "%-9s addr 0x%02X  cmd 0x%02X" % (
            decoded["protocol"], decoded["address"], decoded["command"])
    info = summarise(timings)
    return "%-9s %d edges, %.1f ms" % (
        "unknown", info["edges"], info["duration_us"] / 1000.0)


def signal_key(decoded, timings):
    """What counts as "the same signal again", for collapsing repeats.

    A held button repeats its frame; Sony sends every press at least three
    times. Keying decoded signals on their payload rather than their exact
    timings means jitter between repeats does not split them into separate
    lines.
    """
    if decoded:
        return (decoded["protocol"], decoded["address"], decoded["command"])
    return ("raw", tuple(timings))


def format_line(decoded, timings, count=1, stamp="", width=DEFAULT_WIDTH):
    """One whole monitor line, repeat counter included."""
    repeat = "x%-3d" % count if count > 1 else "    "
    parts = []
    if stamp:
        parts.append(stamp)
    parts.append(describe_frame(decoded, timings))
    parts.append(repeat)
    parts.append(waveform(timings, width))
    return "  ".join(parts)
