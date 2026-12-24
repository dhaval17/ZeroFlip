"""macOS target profile.

Uses Spotlight (Cmd+Space) to launch apps. Note that the primary modifier is
GUI (the Command key), not CTRL: on macOS copy is Cmd+C, so a payload that
writes `MOD c` does the right thing here and on the other targets.
"""

NAME = "macos"
DESCRIPTION = "macOS (Spotlight, Command key)"

# Copy/paste/quit modifier - Command, not Control.
PRIMARY_MOD = "GUI"

# Open Spotlight, ready for an app name.
LAUNCHER = [
    "GUI SPACE",
    "DELAY 700",
]

# Open Terminal.app and wait for the prompt.
TERMINAL = [
    "GUI SPACE",
    "DELAY 700",
    "STRING Terminal",
    "DELAY 600",
    "ENTER",
    "DELAY 2500",
]

# Applications the payload builder offers, as (label, text to type into
# Spotlight). TERMINAL_APP names the one that is really "a terminal", so the
# builder can emit the portable TERMINAL command instead of LAUNCHER.
APPS = [
    ("Terminal", "Terminal"),
    ("TextEdit", "TextEdit"),
    ("Safari", "Safari"),
    ("Finder", "Finder"),
    ("Notes", "Notes"),
]
TERMINAL_APP = "Terminal"

# What this OS calls the box LAUNCHER opens, for prompts that offer it
# (GUI SPACE opens Spotlight).
LAUNCHER_NAME = "Spotlight"
