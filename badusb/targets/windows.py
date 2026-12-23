"""Windows target profile.

Uses the Win+R run box, which is present on every modern Windows version and
does not depend on the Start menu layout. TERMINAL opens PowerShell; change it
to `cmd` if you would rather have the classic command prompt.
"""

NAME = "windows"
DESCRIPTION = "Windows 10/11 (Win+R run box)"

# Copy/paste/quit modifier.
PRIMARY_MOD = "CTRL"

# Open the run box, ready for a command or app name.
LAUNCHER = [
    "GUI r",
    "DELAY 700",
]

# Open PowerShell and wait for the prompt.
TERMINAL = [
    "GUI r",
    "DELAY 700",
    "STRING powershell",
    "ENTER",
    "DELAY 2500",
]
