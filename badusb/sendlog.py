"""Append a record of every payload that is played, as an audit trail.

Authorized testing is much easier to account for afterwards if the device keeps
its own record of what it sent and when.

The log deliberately records *which* payload ran - its path, a short hash of its
contents, the target and the outcome - and never the keystrokes themselves. A
payload's text can contain sensitive material, and writing it to disk would turn
this into a keylogger. The hash is enough to prove which version of a payload ran
without keeping its content.

One JSON object per line, so the log greps and parses cleanly as it grows.
"""
import hashlib
import json
import os
import time

DEFAULT_PATH = "/var/log/zeroflip/badusb.log"


def payload_digest(text):
    """Short content hash identifying which version of a payload ran."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def make_entry(payload, text, status, target=None, layout="us", events=0,
               device="", user="", when=None):
    """Build a log entry. `when` is for tests; it defaults to now."""
    return {
        "time": when or time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "payload": payload,
        "sha256": payload_digest(text),
        "target": target or "",
        "layout": layout,
        "events": events,
        "status": status,
        "device": device,
        "user": user,
    }


def format_entry(entry):
    """Serialise one entry; keys sorted so lines are stable and diffable."""
    return json.dumps(entry, sort_keys=True)


def append(entry, path=DEFAULT_PATH):
    """Append an entry. Returns False if it could not be written.

    A failure here must never stop a payload, so the caller is expected to warn
    rather than abort.
    """
    try:
        directory = os.path.dirname(path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(format_entry(entry) + "\n")
        return True
    except OSError:
        return False


def read_entries(path=DEFAULT_PATH, limit=20):
    """Return the last `limit` entries, oldest first. Unreadable lines are skipped."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = f.readlines()
    except OSError:
        return []
    entries = []
    for line in lines[-limit:] if limit else lines:
        line = line.strip()
        if not line:
            continue
        try:
            entries.append(json.loads(line))
        except ValueError:
            continue
    return entries


def describe_entry(entry):
    """One readable line for a log entry."""
    return "%s  %-9s %-7s %s  (%s, %d events)" % (
        entry.get("time", "?"),
        entry.get("status", "?"),
        entry.get("target", "") or "-",
        entry.get("payload", "?"),
        entry.get("sha256", "?"),
        entry.get("events", 0),
    )
