#!/usr/bin/env python3
"""Build a payload by answering a few questions.

    BadUSB > Create a payload

asks which machine the payload is for, which application to open, what to type
and how fast, then writes a DuckyScript file with a name/description header and
checks that it compiles before saving.

`build_payload` is a pure function - answers in, payload text out - so the
generation is unit-tested without any prompting or hardware.
"""
import argparse
import importlib
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import keymaps.us as default_keymap  # noqa: E402
from duckyscript import compile_script, DuckyError  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
PAYLOAD_ROOT = os.path.join(HERE, "payloads")


def list_targets():
    names = []
    for fn in sorted(os.listdir(os.path.join(HERE, "targets"))):
        if fn.endswith(".py") and fn != "__init__.py":
            names.append(fn[:-3])
    return names


def load_target(name):
    return importlib.import_module("targets.%s" % name)


def slugify(name, fallback="payload"):
    """A safe file name stem from a payload's name."""
    slug = re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")
    return slug or fallback


def build_payload(name, description, text="", app=None, use_terminal=False,
                  press_enter=True, default_delay=20, key_delay=0,
                  open_delay=2500):
    """Return the text of a payload built from the wizard's answers.

    app is the text to type into the target's launcher, or None to type wherever
    the cursor already is. use_terminal emits the portable TERMINAL command
    instead, for when the chosen application is the target's terminal.
    """
    lines = []
    if name:
        lines.append("REM NAME: %s" % name)
    if description:
        lines.append("REM DESCRIPTION: %s" % description)
    lines.append("REM Built with the ZeroFlip payload builder.")

    if default_delay:
        lines.append("DEFAULT_DELAY %d" % default_delay)
    if key_delay:
        lines.append("STRING_DELAY %d" % key_delay)

    opened = False
    if use_terminal:
        lines.append("TERMINAL")
        opened = True
    elif app:
        lines.append("LAUNCHER %s" % app)
        opened = True
    # TERMINAL already waits for its prompt; LAUNCHER does not.
    if opened and not use_terminal and open_delay:
        lines.append("DELAY %d" % open_delay)

    for part in text.split("\n"):
        if part:
            lines.append("STRING %s" % part)
            if press_enter:
                lines.append("ENTER")

    return "\n".join(lines) + "\n"


def payload_dir(target, app, use_terminal):
    """Portable payloads live in any/; app-specific ones under their target."""
    if app and not use_terminal:
        return os.path.join(PAYLOAD_ROOT, target)
    return os.path.join(PAYLOAD_ROOT, "any")


def check(text, target_name):
    """Compile the payload so bad characters are caught before it is saved."""
    target = load_target(target_name)
    return compile_script(text, default_keymap, target)


# --- interactive wizard ----------------------------------------------------

class Cancelled(Exception):
    """The user left the wizard without saving."""


# Returned by a prompt when the user asked to step back.
BACK = object()


def _ask(prompt, default=""):
    """Ask for a line. Ctrl-D or Ctrl-C leaves the wizard."""
    suffix = " [%s]" % default if default else ""
    try:
        answer = input("  %s%s: " % (prompt, suffix)).strip()
    except (EOFError, KeyboardInterrupt):
        raise Cancelled()
    return answer or default


def _ask_int(prompt, default):
    while True:
        raw = _ask(prompt, str(default))
        try:
            return int(raw)
        except ValueError:
            print("  Enter a number.")


def _ask_yes(prompt, default=True):
    answer = _ask("%s [%s]" % (prompt, "Y/n" if default else "y/N")).lower()
    if not answer:
        return default
    return answer.startswith("y")


def _ask_choice(prompt, options, default_index=0, back_label="back"):
    """Ask the user to pick from (label, note) options.

    Returns the chosen index, or BACK if they typed b - so every list in the
    wizard can be stepped out of, the same way the rest of the menu works.
    """
    print()
    for i, (label, note) in enumerate(options):
        marker = " (default)" if i == default_index else ""
        print("   %2d) %-18s %s%s" % (i + 1, label, note, marker))
    print("    b) %s" % back_label)
    print()
    while True:
        raw = _ask(prompt, str(default_index + 1))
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


def wizard(default_target=None):
    """Run the wizard, returning an exit status. Never raises Cancelled."""
    try:
        return _wizard(default_target)
    except Cancelled:
        print()
        print("  Left the payload builder; nothing was saved.")
        return 0


def _wizard(default_target=None):
    targets = list_targets()
    print()
    print("  Create a payload")
    print("  ----------------")
    print("  b goes back a step; Ctrl-C leaves without saving.")

    default_index = targets.index(default_target) if default_target in targets else 0
    target_options = [(name, getattr(load_target(name), "DESCRIPTION", ""))
                      for name in targets]

    target_name = targets[default_index]
    app = None
    use_terminal = False
    text = ""
    press_enter = False
    key_delay = 0
    open_delay = 2500
    name = "New payload"
    description = ""

    # Walked as steps rather than straight through, so "b" can step back - and
    # "b" at the first question returns to the menu.
    step = 0
    while step < 4:
        if step == 0:
            choice = _ask_choice("Target OS", target_options, default_index,
                                 back_label="back to the menu")
            if choice is BACK:
                return 0
            target_name = targets[choice]
            step = 1

        elif step == 1:
            target = load_target(target_name)
            apps = list(getattr(target, "APPS", []))
            terminal_app = getattr(target, "TERMINAL_APP", None)
            app_options = [("(none)", "type wherever the cursor already is")]
            app_options += [(label, "opens via the %s launcher" % target_name)
                            for label, _ in apps]
            app_options.append(("(other)", "name an application yourself"))

            choice = _ask_choice("Application to open", app_options, 0)
            if choice is BACK:
                step = 0
                continue
            app = None
            use_terminal = False
            if choice == len(app_options) - 1:
                app = _ask("Application name to type into the launcher") or None
            elif choice > 0:
                label, launcher_text = apps[choice - 1]
                if terminal_app and label == terminal_app:
                    use_terminal = True  # portable: works on every target
                else:
                    app = launcher_text
            step = 2

        elif step == 2:
            print()
            text = _ask("Text to type (leave empty for none)")
            press_enter = _ask_yes("Press Enter after it", True) if text else False
            key_delay = _ask_int(
                "Milliseconds between characters (0 = as fast as possible)", 0)
            if app and not use_terminal:
                open_delay = _ask_int(
                    "Milliseconds to wait for the application to open", 2500)
            step = 3

        else:
            print()
            name = _ask("Name", "New payload")
            description = _ask("Description", "")
            step = 4

    text_out = build_payload(
        name=name, description=description, text=text, app=app,
        use_terminal=use_terminal, press_enter=press_enter,
        key_delay=key_delay, open_delay=open_delay,
    )

    # 5. Check it compiles before writing anything.
    try:
        events = check(text_out, target_name)
    except DuckyError as e:
        print()
        print("  The payload does not compile: %s" % e)
        print("  Nothing was saved.")
        return 1

    directory = payload_dir(target_name, app, use_terminal)
    path = os.path.join(directory, slugify(name) + ".txt")

    print()
    print("  ---- %s ----" % os.path.relpath(path, PAYLOAD_ROOT))
    for line in text_out.rstrip("\n").split("\n"):
        print("  %s" % line)
    print("  ---- %d keystroke events ----" % len(events))
    print()

    if os.path.exists(path) and not _ask_yes("%s exists; overwrite it" % path, False):
        print("  Nothing was saved.")
        return 1
    if not _ask_yes("Save it", True):
        print("  Nothing was saved.")
        return 1

    os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text_out)
    print("  Saved %s" % path)
    print("  It will appear in the payload picker for the '%s' target." % target_name)
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description="Build a ZeroFlip BadUSB payload.")
    p.add_argument("--wizard", action="store_true", help="ask the questions")
    p.add_argument("--default-target", default=None,
                   help="target preselected in the wizard")
    p.add_argument("--list-apps", metavar="TARGET",
                   help="print 'label<TAB>launcher<TAB>is_terminal' for a target")
    args = p.parse_args(argv)

    if args.list_apps:
        target = load_target(args.list_apps)
        terminal_app = getattr(target, "TERMINAL_APP", None)
        for label, launcher in getattr(target, "APPS", []):
            print("%s\t%s\t%d" % (label, launcher, int(label == terminal_app)))
        return 0

    if args.wizard:
        return wizard(args.default_target)

    p.error("nothing to do; pass --wizard or --list-apps")


if __name__ == "__main__":
    raise SystemExit(main())
