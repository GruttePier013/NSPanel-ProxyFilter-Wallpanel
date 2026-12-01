"""Log lines: timestamps, orange warnings, untrusted text made safe."""

import re
import time


ORANGE, RESET = "\033[38;5;208m", "\033[0m"


CTRL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def clean(text):
    """Make untrusted text (URL paths, headers, names) safe for the log: no line breaks, no ANSI codes."""
    return CTRL_RE.sub("?", str(text))


def log(msg):
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {clean(msg)}", flush=True)


def warn(msg):
    """Orange warning line (ANSI colour; the word WARNING keeps it visible without colour)."""
    print(f"{ORANGE}[{time.strftime('%Y-%m-%d %H:%M:%S')}] ⚠ WARNING  {clean(msg)}{RESET}", flush=True)
