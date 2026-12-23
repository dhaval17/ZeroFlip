"""US (QWERTY) keymap for ZeroFlip BadUSB.

Maps characters to USB HID keyboard usage IDs and modifier bitmasks, and
provides named keys and modifier names used by DuckyScript lines. Usage IDs
come from the USB HID Usage Tables, "Keyboard/Keypad" page (0x07).
"""

# Left-hand modifier bitmask values (byte 0 of a boot-keyboard report).
LCTRL = 0x01
LSHIFT = 0x02
LALT = 0x04
LGUI = 0x08

# Modifier names accepted in payloads. GUI is the Windows / Command / Super key.
MODIFIERS = {
    "CTRL": LCTRL, "CONTROL": LCTRL,
    "SHIFT": LSHIFT,
    "ALT": LALT, "OPTION": LALT,
    "GUI": LGUI, "WINDOWS": LGUI, "WIN": LGUI,
    "COMMAND": LGUI, "CMD": LGUI, "META": LGUI, "SUPER": LGUI,
}

# Named, layout-independent keys -> HID usage ID.
NAMED = {
    "ENTER": 0x28, "RETURN": 0x28,
    "ESC": 0x29, "ESCAPE": 0x29,
    "BACKSPACE": 0x2a, "BKSP": 0x2a,
    "TAB": 0x2b,
    "SPACE": 0x2c,
    "CAPSLOCK": 0x39,
    "F1": 0x3a, "F2": 0x3b, "F3": 0x3c, "F4": 0x3d, "F5": 0x3e, "F6": 0x3f,
    "F7": 0x40, "F8": 0x41, "F9": 0x42, "F10": 0x43, "F11": 0x44, "F12": 0x45,
    "PRINTSCREEN": 0x46, "SCROLLLOCK": 0x47, "PAUSE": 0x48, "BREAK": 0x48,
    "INSERT": 0x49, "HOME": 0x4a, "PAGEUP": 0x4b,
    "DELETE": 0x4c, "DEL": 0x4c,
    "END": 0x4d, "PAGEDOWN": 0x4e,
    "RIGHT": 0x4f, "RIGHTARROW": 0x4f,
    "LEFT": 0x50, "LEFTARROW": 0x50,
    "DOWN": 0x51, "DOWNARROW": 0x51,
    "UP": 0x52, "UPARROW": 0x52,
    "NUMLOCK": 0x53,
    "MENU": 0x65, "APP": 0x65,
}


def _build_chars():
    chars = {}

    # Letters: a-z share usages 0x04..0x1d; the uppercase forms add SHIFT.
    for i in range(26):
        c = chr(ord("a") + i)
        usage = 0x04 + i
        chars[c] = (0, usage)
        chars[c.upper()] = (LSHIFT, usage)

    # Number row 1..9,0 -> usages 0x1e..0x27 (unshifted).
    for i, c in enumerate("1234567890"):
        chars[c] = (0, 0x1e + i)

    # Shifted number row.
    for ch, usage in {
        "!": 0x1e, "@": 0x1f, "#": 0x20, "$": 0x21, "%": 0x22,
        "^": 0x23, "&": 0x24, "*": 0x25, "(": 0x26, ")": 0x27,
    }.items():
        chars[ch] = (LSHIFT, usage)

    # Punctuation: usage, plus its shifted character.
    for base, (usage, shifted) in {
        "-": (0x2d, "_"), "=": (0x2e, "+"), "[": (0x2f, "{"), "]": (0x30, "}"),
        "\\": (0x31, "|"), ";": (0x33, ":"), "'": (0x34, '"'), "`": (0x35, "~"),
        ",": (0x36, "<"), ".": (0x37, ">"), "/": (0x38, "?"),
    }.items():
        chars[base] = (0, usage)
        chars[shifted] = (LSHIFT, usage)

    # Whitespace so STRING payloads can contain spaces, tabs and newlines.
    chars[" "] = (0, 0x2c)
    chars["\t"] = (0, 0x2b)
    chars["\n"] = (0, 0x28)
    return chars


CHARS = _build_chars()
