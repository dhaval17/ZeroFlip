"""Compile a DuckyScript-style payload into HID key events.

The compiler is pure Python with no device dependencies, so payloads can be
checked and unit-tested on any machine. It produces a flat list of events:

    ("delay", milliseconds)
    ("tap", modifier_bitmask, [usage_id, ...])

Supported commands (a practical subset of DuckyScript):

    REM <text>                  comment (ignored)
    DELAY <ms>                  wait this many milliseconds
    DEFAULT_DELAY <ms>          wait this long before every following command
    STRING_DELAY <ms>           wait this long between the characters of every
                                following STRING / STRINGLN; slows typing down
                                for targets that drop fast keystrokes
    STRING <text>               type the text literally
    STRINGLN <text>             type the text, then press ENTER
    REPEAT <n>                  repeat the previous command n more times
    <KEY> [KEY...]              tap a key or a modifier+key combo, e.g.
                                ENTER / GUI r / CTRL ALT DELETE

Portable commands, which need a target OS profile (see targets/) and expand
differently per OS so one payload can run on Linux, Windows and macOS:

    MOD <key>                   the target's primary modifier plus key, e.g.
                                MOD c -> CTRL c on Linux/Windows, GUI c on macOS
    TERMINAL                    open a terminal and wait for it to be ready
    LAUNCHER <text>             open the OS launcher / run box, type the text
                                and press ENTER
"""


class DuckyError(Exception):
    """Raised when a payload cannot be compiled."""


def _int(arg, lineno):
    try:
        return int(arg.strip())
    except ValueError:
        raise DuckyError("line %d: expected a number, got %r" % (lineno, arg))


def _require_target(target, cmd, lineno):
    if target is None:
        raise DuckyError(
            "line %d: %s needs a target OS; choose one with --target "
            "(see targets/)" % (lineno, cmd)
        )
    return target


def _no_recursion(expanding, cmd, lineno):
    if expanding:
        raise DuckyError(
            "line %d: %s cannot be used inside a target profile" % (lineno, cmd)
        )


def _string_events(text, keymap, string_delay=0):
    """Taps for each character, with string_delay ms waited between them."""
    events = []
    for i, ch in enumerate(text):
        try:
            mod, usage = keymap.CHARS[ch]
        except KeyError:
            raise DuckyError("character %r is not in this keymap" % ch)
        if string_delay and i:
            events.append(("delay", string_delay))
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


def compile_script(text, keymap, target=None, string_delay=0):
    """Compile payload text into events, for the given keymap and target OS.

    target is a profile module from targets/, or None. Payloads that use the
    portable commands (MOD, TERMINAL, LAUNCHER) require one.

    string_delay sets the starting milliseconds between typed characters; a
    STRING_DELAY line in the payload overrides it from that point on.
    """
    return _compile(text, keymap, target, expanding=False, string_delay=string_delay)


def _compile(text, keymap, target, expanding, string_delay=0):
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
        if up in ("STRING_DELAY", "STRINGDELAY"):
            string_delay = _int(arg, lineno)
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
            line_events = _string_events(arg, keymap, string_delay)
        elif up == "STRINGLN":
            line_events = _string_events(arg, keymap, string_delay)
            if string_delay and arg:
                line_events.append(("delay", string_delay))
            line_events.append(("tap", 0, [keymap.NAMED["ENTER"]]))
        elif up == "MOD":
            prof = _require_target(target, up, lineno)
            line_events = _combo_events(
                [prof.PRIMARY_MOD] + arg.split(), keymap, lineno
            )
        elif up == "TERMINAL":
            prof = _require_target(target, up, lineno)
            _no_recursion(expanding, up, lineno)
            line_events = _compile(
                "\n".join(prof.TERMINAL), keymap, target,
                expanding=True, string_delay=string_delay,
            )
        elif up == "LAUNCHER":
            prof = _require_target(target, up, lineno)
            _no_recursion(expanding, up, lineno)
            line_events = _compile(
                "\n".join(prof.LAUNCHER), keymap, target,
                expanding=True, string_delay=string_delay,
            )
            line_events += _string_events(arg, keymap, string_delay)
            line_events.append(("tap", 0, [keymap.NAMED["ENTER"]]))
        else:
            line_events = _combo_events(line.split(), keymap, lineno)

        if default_delay:
            events.append(("delay", default_delay))
        events.extend(line_events)
        prev = line_events

    return events
