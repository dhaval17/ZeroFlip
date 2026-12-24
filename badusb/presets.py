#!/usr/bin/env python3
"""Presets: a saved target plus payload, so firing takes one keypress.

Choosing the target OS and hunting for a payload every time gets tedious when
you are running the same thing repeatedly. A preset remembers both - plus any
timing overrides - under a name:

    BadUSB > Presets        pick one and it fires
    ./zeroflip_badusb.py --preset "Mac hello"      the same, from a shell

Presets live outside the repo, in /var/lib/zeroflip, for the same reason
builder-made payloads do: they belong to the device, not to the project.

Payload paths are stored relative to payloads/, so a preset still makes sense if
the repo is cloned somewhere else.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from prompt import BACK, Cancelled, ask, ask_choice, ask_int  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
PAYLOAD_ROOT = os.path.join(HERE, "payloads")
DEFAULT_PATH = "/var/lib/zeroflip/badusb-presets.json"


# --- the store -------------------------------------------------------------

def load(path=DEFAULT_PATH):
    """Return the saved presets, or an empty list if there are none."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [p for p in data if isinstance(p, dict) and p.get("name")]


def save(presets, path=DEFAULT_PATH):
    """Write the presets. Returns False if they could not be written."""
    try:
        directory = os.path.dirname(path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(presets, f, indent=2, sort_keys=True)
            f.write("\n")
        return True
    except OSError:
        return False


def find(presets, name):
    """The preset with this name, case-insensitively, or None."""
    wanted = (name or "").strip().lower()
    for preset in presets:
        if preset.get("name", "").strip().lower() == wanted:
            return preset
    return None


def add(presets, preset):
    """Presets with `preset` added, replacing any of the same name."""
    kept = [p for p in presets if p.get("name", "").strip().lower()
            != preset["name"].strip().lower()]
    return kept + [preset]


def remove(presets, name):
    """Presets with `name` removed."""
    wanted = (name or "").strip().lower()
    return [p for p in presets if p.get("name", "").strip().lower() != wanted]


def payload_path(preset, payload_root=PAYLOAD_ROOT):
    """Absolute path of the payload a preset points at."""
    return os.path.join(payload_root, preset.get("payload", ""))


def is_missing(preset, payload_root=PAYLOAD_ROOT):
    """True if the preset points at a payload that is no longer there."""
    return not os.path.isfile(payload_path(preset, payload_root))


def describe(preset, payload_root=PAYLOAD_ROOT):
    """One readable line for a preset."""
    extras = []
    if preset.get("key_delay"):
        extras.append("%dms/key" % preset["key_delay"])
    if preset.get("start_delay") is not None:
        extras.append("%ss lead" % preset["start_delay"])
    if is_missing(preset, payload_root):
        extras.append("PAYLOAD MISSING")
    suffix = "  [%s]" % ", ".join(extras) if extras else ""
    return "%-24s %-8s %s%s" % (preset.get("name", "?"),
                                preset.get("target", "?"),
                                preset.get("payload", "?"), suffix)


def list_payloads(target, payload_root=PAYLOAD_ROOT):
    """Payloads a preset for `target` could use, relative to payloads/."""
    found = []
    for sub in ("any", target):
        directory = os.path.join(payload_root, sub)
        if not os.path.isdir(directory):
            continue
        for fn in sorted(os.listdir(directory)):
            if fn.endswith(".txt"):
                found.append(os.path.join(sub, fn))
    return found


# --- wizards ---------------------------------------------------------------

def _targets():
    names = []
    for fn in sorted(os.listdir(os.path.join(HERE, "targets"))):
        if fn.endswith(".py") and fn != "__init__.py":
            names.append(fn[:-3])
    return names


def add_wizard(path=DEFAULT_PATH, default_target=None):
    """Ask for a target, a payload and a name, then save a preset."""
    try:
        return _add_wizard(path, default_target)
    except Cancelled:
        print()
        print("  Left without saving a preset.")
        return 0


def _add_wizard(path, default_target):
    targets = _targets()
    print()
    print("  New preset")
    print("  ----------")
    print("  b goes back a step; Ctrl-C leaves without saving.")

    default_index = targets.index(default_target) if default_target in targets else 0

    step = 0
    target = targets[default_index]
    payload = None
    while step < 3:
        if step == 0:
            choice = ask_choice("Target OS", [(t, "") for t in targets],
                                default_index, back_label="back to the menu")
            if choice is BACK:
                return 0
            target = targets[choice]
            step = 1

        elif step == 1:
            options = list_payloads(target)
            if not options:
                print("  No payloads available for '%s'." % target)
                return 1
            choice = ask_choice("Payload", [(p, "") for p in options], 0)
            if choice is BACK:
                step = 0
                continue
            payload = options[choice]
            step = 2

        else:
            default_name = os.path.splitext(os.path.basename(payload))[0]
            name = ask("Name for this preset", "%s on %s" % (default_name, target))
            key_delay = ask_int("Milliseconds between characters (0 = payload's own)", 0)
            preset = {"name": name, "target": target, "payload": payload}
            if key_delay:
                preset["key_delay"] = key_delay

            presets = add(load(path), preset)
            if not save(presets, path):
                print("  Could not write %s" % path)
                return 1
            print()
            print("  Saved preset: %s" % describe(preset))
            return 0
    return 0


# --- CLI -------------------------------------------------------------------

def main(argv=None):
    p = argparse.ArgumentParser(description="Manage ZeroFlip BadUSB presets.")
    p.add_argument("--path", default=DEFAULT_PATH, help="preset file")
    p.add_argument("--list", action="store_true", help="print the presets")
    p.add_argument("--list-tsv", action="store_true",
                   help="print 'name<TAB>target<TAB>payload<TAB>missing' per preset")
    p.add_argument("--add", action="store_true", help="add one, by asking")
    p.add_argument("--delete", metavar="NAME", help="remove a preset")
    p.add_argument("--default-target", default=None,
                   help="target preselected when adding")
    args = p.parse_args(argv)

    presets = load(args.path)

    if args.list_tsv:
        for preset in presets:
            print("%s\t%s\t%s\t%d" % (preset.get("name", ""),
                                      preset.get("target", ""),
                                      preset.get("payload", ""),
                                      int(is_missing(preset))))
        return 0

    if args.list:
        if not presets:
            print("no presets yet in %s" % args.path)
        for preset in presets:
            print(describe(preset))
        return 0

    if args.delete:
        if not find(presets, args.delete):
            print("no preset called %r" % args.delete)
            return 1
        if not save(remove(presets, args.delete), args.path):
            print("could not write %s" % args.path)
            return 1
        print("removed preset %r" % args.delete)
        return 0

    if args.add:
        return add_wizard(args.path, args.default_target)

    p.error("nothing to do; pass --list, --add or --delete")


if __name__ == "__main__":
    raise SystemExit(main())
