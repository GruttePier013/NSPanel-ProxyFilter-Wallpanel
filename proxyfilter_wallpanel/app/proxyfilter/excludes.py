"""The exclude file: parsing, normalising, creating."""

import os

from .const import EXCLUDE_TEMPLATE, TOKEN_RE
from .homeassistant import atomic_write
from .logs import log, warn


def parse_pattern_line(line):
    """First token that looks like `domain.pattern`. Lets you paste report lines straight into the
    exclude file: '[2026-01-01 12:00:00]   19.0/min  sensor.example_x  [passed]' -> 'sensor.example_x'."""
    for tok in line.split("#", 1)[0].lower().split():
        if TOKEN_RE.match(tok) and not tok.endswith((".txt", ".yaml", ".yml", ".json")):
            return tok
    return None


def normalize_exclude(text):
    """Clean up the exclude file text. Returns (text, converted, errors, warnings)."""
    out, errors, warnings, converted = [], [], [], 0
    for i, line in enumerate(text.replace("\r\n", "\n").replace("\r", "\n").split("\n"), 1):
        s = line.strip()
        if not s or s.startswith("#"):
            out.append(line.rstrip())
            continue
        pat = parse_pattern_line(line)
        if pat is None:
            errors.append(f"line {i}: “{s[:60]}” is not an entity pattern such as sensor.example_* "
                          f"(start the line with # to make it a comment)")
            continue
        if pat != s.split("#", 1)[0].strip():
            converted += 1
        comment = ("  #" + line.split("#", 1)[1].rstrip()) if "#" in line else ""
        out.append(pat + comment)
        if set(pat.partition(".")[2]) <= {"*", "?"}:
            warnings.append(f"{pat} blocks every entity of that domain that is not on your dashboards")
    while out and not out[-1]:
        out.pop()
    return "\n".join(out) + "\n", converted, errors, warnings


def ensure_exclude_file(path):
    """Create the exclude file (with a generic template) in the add-on's own config folder if missing."""
    if not path:
        return
    try:
        if not os.path.exists(path):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            atomic_write(path, EXCLUDE_TEMPLATE)
            log(f"exclude file  {path} did not exist: created it with generic examples")
    except OSError as exc:
        warn(f"cannot create exclude file {path}: {exc}")


def read_exclude(path):
    """(text, exists)."""
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read(), True
    except (OSError, UnicodeDecodeError):
        return "", False
