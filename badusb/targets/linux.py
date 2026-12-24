"""Linux target profile.

Assumes a GNOME-style desktop, where tapping the Super (GUI) key opens the
Activities search and typing an app name launches it. On a desktop that does
not work that way, change TERMINAL - on many desktops `CTRL ALT t` opens a
terminal directly (see payloads/linux/demo_ctrl_alt_t.txt).
"""

NAME = "linux"
DESCRIPTION = "Linux (GNOME-style Activities search)"

# Copy/paste/quit modifier.
PRIMARY_MOD = "CTRL"

# Open the Activities search, ready for an app name.
LAUNCHER = [
    "GUI",
    "DELAY 700",
]

# Open a terminal and wait for it to be ready for typing.
TERMINAL = [
    "GUI",
    "DELAY 700",
    "STRING terminal",
    "DELAY 500",
    "ENTER",
    "DELAY 2500",
]

# Applications the payload builder offers, as (label, text to type into the
# launcher). TERMINAL_APP names the one that is really "a terminal", so the
# builder can emit the portable TERMINAL command instead of LAUNCHER.
APPS = [
    ("Terminal", "terminal"),
    ("Text Editor", "text editor"),
    ("Files", "files"),
    ("Firefox", "firefox"),
    ("Settings", "settings"),
]
TERMINAL_APP = "Terminal"

# What this OS calls the box LAUNCHER opens, for prompts that offer it
# (GUI opens the Activities search).
LAUNCHER_NAME = "Activities search"
