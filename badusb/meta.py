"""Read the optional metadata header from a payload.

A payload can describe itself with comment lines at the top. They are ordinary
`REM` comments, so the payload stays valid DuckyScript and other tooling is
unaffected:

    REM NAME: Hello
    REM DESCRIPTION: Types a greeting wherever the cursor is
    REM AUTHOR: someone

Scanning stops at the first real command, so a `REM` further down a payload is
just a comment and cannot change its name. The first occurrence of each field
wins. `DESC` is accepted as a short form of `DESCRIPTION`.
"""

# Header key (upper case) -> the name we report it under.
FIELDS = {
    "NAME": "name",
    "DESCRIPTION": "description",
    "DESC": "description",
    "AUTHOR": "author",
}


def read_metadata(text):
    """Return the payload's header fields as a dict; missing ones are absent."""
    meta = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue

        parts = line.split(None, 1)
        if parts[0].upper() != "REM":
            break  # the header ends at the first command

        body = parts[1] if len(parts) > 1 else ""
        key, sep, value = body.partition(":")
        if not sep:
            continue  # a plain comment, not a field
        field = FIELDS.get(key.strip().upper())
        if field and field not in meta:
            meta[field] = value.strip()
    return meta


def display_name(text, filename):
    """The payload's name, falling back to its file name."""
    name = read_metadata(text).get("name", "")
    return name or filename
