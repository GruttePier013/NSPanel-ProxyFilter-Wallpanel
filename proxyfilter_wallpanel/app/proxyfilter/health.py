"""Warnings, failure counters and the self-test."""

import collections
import os
import time

import aiohttp

from .const import HEAVY_DOMAINS
from .homeassistant import discover_dashboards, discover_users
from .logs import log, warn


def compute_warnings(app):
    """Configuration problems a human should know about. [{level, text}], level warn|info."""
    w = []
    s = app["settings"].data
    found = {d["key"]: d for d in discover_dashboards(app["config_dir"])}
    if not s["dashboards"] and not app["args"].dashboard:
        w.append(("warn", "No dashboard selected. Nothing is protected: entities on your wall panel dashboard can be "
                          "blocked by the exclude list. Open the web UI and select the dashboard(s) your wall panel shows."))
    heavy = collections.Counter()
    for key in s["dashboards"]:
        d = found.get(key)
        if d is None:
            w.append(("warn", f"Selected dashboard “{key}” no longer exists in Home Assistant."))
        elif not d["exists"]:
            w.append(("warn", f"Dashboard “{d['title']}” has no saved configuration yet (auto-generated). "
                              f"It shows ALL entities, so the filter cannot know which ones are needed. "
                              f"Take control of the dashboard (⋮ → Edit → Take control) and save it."))
    for name, keys in app["allow"].dynamic.items():
        effect = ("Entities they show are blocked in include mode." if app["allow"].mode == "include" else
                  "Entities they show still pass unless the exclude list blocks them.")
        w.append(("warn", f"Dashboard file {name} has auto-entities filters on {', '.join(keys)}. Which entities "
                          f"those show is only known at runtime, so the add-on cannot protect them. {effect} "
                          f"Prefer entity_id wildcards, domain, area, device or integration filters."))
    for e in app["allow"].exact:
        dom = e.partition(".")[0]
        if dom in HEAVY_DOMAINS and "." in e:
            heavy[dom] += 1
    for dom, n in sorted(heavy.items()):
        w.append(("warn", f"Selected dashboard(s) contain {n} {dom}.* entit{'y' if n == 1 else 'ies'}. "
                          f"These can update very often and are always passed through; avoid them on a weak panel."))
    users = discover_users(app["config_dir"])
    ep = app["exclude_path"]
    if ep and app["allow"].mode == "exclude" and not os.path.isfile(ep):
        w.append(("warn", f"Exclude file \u201c{os.path.basename(ep)}\u201d could not be created in the add-on\u2019s config "
                          f"folder, so nothing is excluded yet. Check the add-on log."))
    if s["scope"] == "users" and not s["users"] and not app["args"].user:
        w.append(("warn", "No user selected: EVERY connection (phones, browsers, ...) is filtered. "
                          "Select the HA user the wall panel logs in with, or switch to \u201cdedicated port\u201d."))
    for u in (s["users"] if s["scope"] == "users" else []):
        if users and u.lower() not in {x.lower() for x in users}:
            w.append(("warn", f"Selected user “{u}” does not exist (renamed or deleted?). "
                              f"That user is NOT filtered."))
    if app["fwd"]["ok"] is False:
        w.append(("warn", "Home Assistant is not set up for reverse proxies, so it sees EVERY connection as coming from "
                          "this add-on (failed-login bans, 'local only' users and trusted networks cannot tell "
                          "clients apart). Add to configuration.yaml and restart Home Assistant:  http: "
                          "use_x_forwarded_for: true  trusted_proxies: [172.30.32.0/23]"))
    if not app["args"].local_only:
        w.append(("warn", "local_only is off: port 8124 accepts connections from public IP addresses. "
                          "Never port-forward it to the internet."))
    return [{"level": lv, "text": t} for lv, t in w]


def log_overlaps(app):
    for o in app["allow"].overlaps():
        log(f"exclude file  pattern {o['pattern']} also matches {o['count']} entities used on your dashboard(s) "
            f"- those stay visible: {', '.join(o['examples'])}")


def log_warnings(app):
    app["warnings"] = compute_warnings(app)
    for w in app["warnings"]:
        warn(w["text"])


def upstream_hint(upstream, exc, verify_ssl=True):
    """A short, actionable hint for the most common reasons Home Assistant cannot be reached."""
    if isinstance(exc, aiohttp.ClientConnectorCertificateError) or "CERTIFICATE_VERIFY_FAILED" in str(exc):
        return (". Home Assistant's certificate is not valid for this address (normal for http://homeassistant "
                "with your own domain certificate): turn off 'Verify SSL certificate'") if verify_ssl else ""
    if upstream.startswith("http://") and isinstance(exc, (aiohttp.ServerDisconnectedError,
                                                           aiohttp.ClientOSError, aiohttp.ClientPayloadError)):
        return (". If Home Assistant uses ssl_certificate in its http: settings, set the Home Assistant URL to "
                "https://homeassistant:8123 and turn off 'Verify SSL certificate'")
    return ""


def note_fail(app, name, exc):
    """Count consecutive failures of a background job / the upstream. Logs the first, then at 5, 20, 100, 500..."""
    f = app["fail"].setdefault(name, {"streak": 0, "total": 0, "last": ""})
    f["streak"] += 1
    f["total"] += 1
    f["last"] = f"{type(exc).__name__}: {exc}"[:200]
    n = f["streak"]
    if n == 1 or n in (5, 20) or (n >= 100 and n % 400 == 100):
        warn(f"{name} failed {n}\u00d7 in a row: {f['last']}")


def note_ok(app, name):
    f = app["fail"].get(name)
    if f and f["streak"]:
        if f["streak"] >= 3:
            log(f"{name} recovered after {f['streak']} failures")
        f["streak"] = 0


async def selftest(app):
    """Startup / on-demand checks. Returns [{ok, text}] and stores it in app['selftest']."""
    args, out = app["args"], []

    def add(ok, text):
        out.append({"ok": bool(ok), "text": text})
    try:
        async with app["session"].get(app["upstream"] + "/manifest.json",
                                      timeout=aiohttp.ClientTimeout(total=10)) as r:
            add(r.status < 500, f"Home Assistant reachable at {app['upstream']} (HTTP {r.status})")
    except Exception as exc:                                  # noqa: BLE001
        add(False, f"Home Assistant NOT reachable at {app['upstream']}: {type(exc).__name__}: {exc}"
            + upstream_hint(app["upstream"], exc, args.verify_ssl))
    st = os.path.join(args.config_dir, ".storage")
    add(os.access(st, os.R_OK), "Home Assistant .storage folder readable" if os.access(st, os.R_OK)
        else f"cannot read {st} (is the config folder mapped?)")
    dashes = discover_dashboards(args.config_dir)
    add(len(dashes) > 1 or dashes[0]["exists"], f"{len(dashes)} dashboard(s) found")
    sel = [k for k in app["settings"].data["dashboards"] if k not in {d["key"] for d in dashes}]
    if sel:
        add(False, f"selected dashboard(s) no longer exist: {', '.join(sel)}")
    ep = app["exclude_path"]
    if ep:
        ok = os.path.isfile(ep) and os.access(ep, os.R_OK | os.W_OK)
        add(ok, f"exclude file {os.path.basename(ep)} readable and writable" if ok
            else f"exclude file {ep} missing or not readable/writable")
    dd = os.path.dirname(app["settings"].path) or "."
    add(os.access(dd, os.W_OK), "add-on data folder writable" if os.access(dd, os.W_OK)
        else f"cannot write to {dd}: UI choices will be lost on restart")
    try:
        ver = tuple(int(x) for x in aiohttp.__version__.split(".")[:2])
    except ValueError:
        ver = (99, 0)
    add(ver >= (3, 8), f"aiohttp {aiohttp.__version__}" + ("" if ver >= (3, 8) else " is too old (3.8 or newer needed)"))
    bad = [o for o in out if not o["ok"]]
    app["selftest"] = {"at": int(time.time()), "checks": out}
    if bad:
        for o in bad:
            warn(f"self-test     {o['text']}")
        log(f"self-test     {len(out) - len(bad)}/{len(out)} checks OK, {len(bad)} need attention")
    else:
        log(f"self-test     all {len(out)} checks OK")
    return out
