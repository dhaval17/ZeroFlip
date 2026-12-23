"""Compile a DuckyScript-style payload into HID key events.

The compiler is pure Python with no device dependencies, so payloads can be
checked and unit-tested on any machine. It produces a flat list of events:

    ("delay", milliseconds)
    ("tap", modifier_bitmask, [usage_id, ...])

Supported commands (a practical subset of DuckyScript):

    REM <text>                  comment (ignored)
    DELAY <ms>                  wait this many milliseconds
    DEFAULT_DELAY <ms>          wait this long before every following command
    STRING <text>               type the text literally
    STRINGLN <text>             type the text, then press ENTER
    REPEAT <n>                  repeat the previous command n more times
    <KEY> [KEY...]              tap a key or a modifier+key combo, e.g.
                                ENTER / GUI r / CTRL ALT DELETE
"""


class DuckyError(Exception):
    """Raised when a payload cannot be compiled."""


def _int(arg, lineno):
    try:
        return int(arg.strip())
    except ValueError:
        raise DuckyError("line %d: expected a number, got %r" % (lineno, arg))


def _string_events(text, keymap):
    events = []
    for ch in text:
        try:
            mod, usage = keymap.CHARS[ch]
        except KeyError:
            raise DuckyError("character %r is not in this keymap" % ch)
        events.append(("tap", mod, [usage]))
    return events


def _combo_events(tokens, keymap, lineno):
    mod = 0
    keys = []
    for tok in tokens:
        up = tok.upper()
        if up in keymap.MODIFIERS:
            mod |= keymap.MODIFIERS[up]
        elif up in keymap.NAMED:
            keys.append(keymap.NAMED[up])
        elif len(tok) == 1:
            # A single character in a combo contributes its key, not its shift
            # (so "CTRL C" and "CTRL c" both send Ctrl+C).
            base = tok.lower() if tok.isalpha() else tok
            if base not in keymap.CHARS:
                raise DuckyError("line %d: unknown key %r" % (lineno, tok))
            keys.append(keymap.CHARS[base][1])
        else:
            raise DuckyError("line %d: unknown key %r" % (lineno, tok))
    return [("tap", mod, keys)]


def compile_script(text, keymap):
    """Compile payload text into a list of events using the given keymap."""
    events = []
    default_delay = 0
    prev = None  # events of the previous command, for REPEAT

    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.lstrip()
        if not line:
            continue

        cmd, _, arg = line.partition(" ")
        up = cmd.upper()

        if up == "REM":
            prev = None
            continue
        if up in ("DEFAULT_DELAY", "DEFAULTDELAY"):
            default_delay = _int(arg, lineno)
            prev = None
            continue
        if up == "REPEAT":
            n = _int(arg, lineno)
            if prev:
                for _ in range(n):
                    if default_delay:
                        events.append(("delay", default_delay))
                    events.extend(prev)
            continue

        if up == "DELAY":
            line_events = [("delay", _int(arg, lineno))]
        elif up == "STRING":
            line_events = _string_events(arg, keymap)
        elif up == "STRINGLN":
            line_events = _string_events(arg, keymap)
            line_events.append(("tap", 0, [keymap.NAMED["ENTER"]]))
        else:
            line_events = _combo_events(line.split(), keymap, lineno)

        if default_delay:
            events.append(("delay", default_delay))
        events.extend(line_events)
        prev = line_events

    return events
