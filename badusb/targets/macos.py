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
