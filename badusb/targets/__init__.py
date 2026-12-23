"""Target OS profiles for ZeroFlip BadUSB.

A profile describes how one operating system is driven from a keyboard, so that
a single payload can run against any of them. Each profile module defines:

    NAME         short id, matching the module's file name
    DESCRIPTION  one line, shown in the menu
    PRIMARY_MOD  modifier the MOD command expands to - the one used for
                 copy/paste/quit (CTRL on Linux and Windows, GUI on macOS)
    LAUNCHER     DuckyScript lines that open the OS launcher / run box and
                 leave it ready for text to be typed into it
    TERMINAL     DuckyScript lines that open a terminal and leave it focused

Payloads written with MOD, LAUNCHER and TERMINAL are portable; payloads that
spell out keys directly are tied to whatever OS they were written for.

These are plain, editable files. If your desktop opens a terminal a different
way (KDE and XFCE differ from GNOME, for instance), edit TERMINAL in the
relevant profile rather than changing your payloads.
"""
