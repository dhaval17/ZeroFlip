"""Small console prompts shared by the ZeroFlip BadUSB wizards.

Every prompt can be left: Ctrl-C and Ctrl-D raise Cancelled, and the list
prompts accept "b" to step back, which is how the rest of the ZeroFlip menu
behaves.
"""


class Cancelled(Exception):
    """The user left a wizard without finishing it."""


# Returned by a list prompt when the user asked to step back.
BACK = object()


def ask(prompt, default=""):
    """Ask for a line. Ctrl-D or Ctrl-C leaves the wizard."""
    suffix = " [%s]" % default if default else ""
    try:
        answer = input("  %s%s: " % (prompt, suffix)).strip()
    except (EOFError, KeyboardInterrupt):
        raise Cancelled()
    return answer or default


def ask_int(prompt, default):
    while True:
        raw = ask(prompt, str(default))
        try:
            return int(raw)
        except ValueError:
            print("  Enter a number.")


def ask_yes(prompt, default=True):
    answer = ask("%s [%s]" % (prompt, "Y/n" if default else "y/N")).lower()
    if not answer:
        return default
    return answer.startswith("y")


def ask_choice(prompt, options, default_index=0, back_label="back"):
    """Ask the user to pick from (label, note) options.

    Returns the chosen index, or BACK if they typed b - so every list can be
    stepped out of, the same way the rest of the menu works.
    """
    print()
    for i, (label, note) in enumerate(options):
        marker = " (default)" if i == default_index else ""
        print("   %2d) %-18s %s%s" % (i + 1, label, note, marker))
    print("    b) %s" % back_label)
    print()
    while True:
        raw = ask(prompt, str(default_index + 1))
        if raw.strip().lower() in ("b", "back"):
            return BACK
        try:
            index = int(raw) - 1
        except ValueError:
            print("  Enter a number, or b to go %s." % back_label)
            continue
        if 0 <= index < len(options):
            return index
        print("  Out of range.")
