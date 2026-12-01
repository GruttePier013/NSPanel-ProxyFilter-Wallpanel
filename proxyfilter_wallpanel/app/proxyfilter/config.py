"""Proxyfilter for photo/wallpanel - a filtering reverse proxy for the Home Assistant frontend.

The HA frontend subscribes to ALL entities (subscribe_entities). On a weak wall panel
that means every state change of every entity is processed, even if the dashboard only
shows a handful of them. This proxy sits in front of Home Assistant, passes everything
through unchanged (HTTP, login, static files) and filters only the entity stream of the
HA users you select, so the panel receives just what it needs.

* Entities used on the dashboards you select ALWAYS pass.
* Everything else passes, except what matches your exclude file ("exclude" mode),
  or nothing else passes ("include" mode).
* A small web UI (Home Assistant ingress) edits all of this.

Standalone usage (outside Home Assistant OS):
  pip install aiohttp
  python3 proxyfilter_wallpanel.py --upstream http://homeassistant.local:8123 \\
      --config-dir /config --data-dir ./data --exclude-file proxyfilter_exclude.txt
"""

import argparse
import json
import os
import shutil
from urllib.parse import urlsplit

from .const import DEFAULT_MAX_CONNECTIONS, ENTITY_ID_RE, MAX_THROTTLE, VERSION
from .homeassistant import atomic_write
from .logs import warn


class Settings:
    """UI-managed settings (selected dashboards, users, scope, throttles), kept in the add-on's private /data."""

    def __init__(self, path):
        self.path = path
        self.data = {"dashboards": [], "users": [], "scope": "port", "throttle": {}}
        self.prev_version = None                  # version that wrote the file (None = first start)
        self.load()

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as fh:
                raw = json.load(fh)
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            warn(f"settings file unreadable ({exc}); starting with empty settings. "
                 f"The broken file is kept as {self.path}.broken")
            try:
                shutil.copy(self.path, self.path + ".broken")
            except OSError:
                pass
            return
        raw = raw if isinstance(raw, dict) else {}
        self.prev_version = str(raw.get("version"))[:20] if raw.get("version") else "older"
        for k in ("dashboards", "users"):
            v = raw.get(k)
            self.data[k] = [str(x)[:100] for x in v][:50] if isinstance(v, list) else []
        thr = raw.get("throttle")
        if isinstance(thr, dict):
            self.data["throttle"] = {e: int(v) for e, v in thr.items()
                                     if isinstance(e, str) and ENTITY_ID_RE.match(e)
                                     and isinstance(v, int) and 1 <= v <= MAX_THROTTLE}
        if raw.get("scope") in ("port", "users"):
            self.data["scope"] = raw["scope"]

    def save(self):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        atomic_write(self.path, json.dumps({"version": VERSION, **self.data}, indent=2))


def apply_options(args, path):
    """Apply the add-on configuration (/data/options.json) to the parsed arguments."""
    with open(path, encoding="utf-8") as fh:
        o = json.load(fh)
    base = os.path.realpath(args.exclude_dir)

    def under(rel):
        full = os.path.realpath(os.path.join(base, rel.strip().lstrip("/")))
        if full != base and not full.startswith(base + os.sep):
            raise SystemExit(f"path outside the add-on config folder is not allowed: {rel!r}")
        return full

    for key, attr in (("upstream", "upstream"), ("mode", "mode")):
        if o.get(key):
            setattr(args, attr, o[key])
    if o.get("exclude_file"):
        args.exclude_file.append(under(o["exclude_file"]))
    for key, attr in (("min_per_minute", "min_per_min"), ("min_per_hour", "min_per_hr"),
                      ("heavy_per_minute", "heavy_per_min")):
        if o.get(key) is not None:
            setattr(args, attr, float(o[key]))
    if o.get("top") is not None:
        args.top = int(o["top"])
    if o.get("max_connections") is not None:
        args.max_connections = int(o["max_connections"])
    if o.get("verbose"):
        args.verbose = True
    if o.get("local_only") is not None:
        args.local_only = bool(o["local_only"])
    if o.get("verify_ssl") is not None:
        args.verify_ssl = bool(o["verify_ssl"])
    args.trusted_proxy += [str(x) for x in (o.get("trusted_proxies") or [])]


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--upstream", default=None, help="e.g. http://homeassistant:8123")
    ap.add_argument("--options", help="add-on options.json")
    ap.add_argument("--config-dir", default="/homeassistant", help="HA config folder")
    ap.add_argument("--data-dir", default="/data", help="where the UI settings are stored")
    ap.add_argument("--listen", default="0.0.0.0:8124", help="proxy address")
    ap.add_argument("--exclude-dir", default="/config", help="the add-on's own config folder (holds the exclude file)")
    ap.add_argument("--local-only", dest="local_only", action="store_true", default=True,
                    help="refuse connections from public IP addresses (default)")
    ap.add_argument("--allow-public", dest="local_only", action="store_false",
                    help="also accept connections from public IP addresses (not recommended)")
    ap.add_argument("--no-verify-ssl", dest="verify_ssl", action="store_false", default=True,
                    help="do not verify the certificate of an https:// upstream (own-domain certificate on homeassistant)")
    ap.add_argument("--trusted-proxy", action="append", default=[],
                    help="CIDR of a reverse proxy in front of this one whose X-Forwarded-For is honoured")
    ap.add_argument("--ui-listen", default="0.0.0.0:8099", help="web UI address (ingress)")
    ap.add_argument("--ui-open", action="store_true", help="allow the web UI from any address (testing only)")
    ap.add_argument("--mode", choices=["include", "exclude"], default="exclude")
    ap.add_argument("--exclude-file", action="append", default=[], help="exclude patterns file (created with examples if missing)")
    ap.add_argument("--exclude", action="append", default=[], help="extra fnmatch pattern to drop")
    ap.add_argument("--allow", action="append", default=[], help="extra fnmatch pattern that always passes")
    ap.add_argument("--dashboard", action="append", default=[], help="extra lovelace JSON file to scan")
    ap.add_argument("--user", action="append", default=[], help="extra HA user (name or id) to filter")
    ap.add_argument("--min-per-min", type=float, default=2.0)
    ap.add_argument("--min-per-hr", type=float, default=120.0)
    ap.add_argument("--max-connections", type=int, default=DEFAULT_MAX_CONNECTIONS,
                    help="maximum simultaneous websocket connections through the proxy")
    ap.add_argument("--heavy-per-min", type=float, default=20.0, help="warn for dashboard entities above this rate")
    ap.add_argument("--fast-count", type=int, default=10)
    ap.add_argument("--slow-report", type=int, default=3600)
    ap.add_argument("--top", type=int, default=25)
    ap.add_argument("--report", type=int, default=60)
    ap.add_argument("--reload", type=int, default=30)
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args(argv)
    if args.options:
        apply_options(args, args.options)
    if not args.upstream:
        ap.error("upstream is required (--upstream or the add-on option)")
    problem = upstream_problem(args.upstream)
    if problem:
        ap.error(f"Home Assistant URL {args.upstream!r}: {problem}")
    for msg in sanitize_numbers(args):
        warn(msg)
    return args


def upstream_problem(url):
    """Why the Home Assistant URL cannot work, or None."""
    try:
        u = urlsplit(url.strip())
        port = u.port                                     # raises ValueError for a port outside 0..65535
    except ValueError as exc:
        return f"not a valid URL ({exc})"
    if u.scheme not in ("http", "https"):
        return "must start with http:// or https://"
    if not u.hostname:
        return "has no host name (example: http://homeassistant:8123)"
    if port == 0:
        return "port 0 is not valid"
    if u.path not in ("", "/") or u.query or u.fragment:
        return "must be only scheme, host and port (example: http://homeassistant:8123)"
    return None


# option -> (attribute, lowest, highest); values outside are clamped with a warning
NUMBER_LIMITS = {"max_connections": ("max_connections", 1, 200), "top": ("top", 0, 200),
                 "heavy_per_minute": ("heavy_per_min", 0.1, 100000), "min_per_minute": ("min_per_min", 0, 100000),
                 "min_per_hour": ("min_per_hr", 0, 10000000), "report interval": ("report", 1, 3600),
                 "reload interval": ("reload", 1, 3600)}


def sanitize_numbers(args):
    """Clamp numeric settings to sensible limits (the Supervisor checks the add-on options; the command line not)."""
    msgs = []
    for name, (attr, lo, hi) in NUMBER_LIMITS.items():
        v = getattr(args, attr)
        if v != v or v < lo or v > hi:                     # v != v: NaN
            new = lo if v != v or v < lo else hi
            msgs.append(f"{name} = {v} is outside {lo}..{hi}; using {new}")
            setattr(args, attr, type(lo)(new) if isinstance(v, int) else float(new))
    return msgs
