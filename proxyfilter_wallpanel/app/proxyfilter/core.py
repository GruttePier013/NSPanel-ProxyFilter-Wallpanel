"""Applying filter changes and the background jobs that keep the filter current."""

import asyncio

import aiohttp

from .health import log_overlaps, log_warnings, note_fail, note_ok
from .homeassistant import discover_dashboards
from .logs import log, warn


async def probe_forwarding(app):
    """Does Home Assistant accept X-Forwarded-For from us? (http: use_x_forwarded_for + trusted_proxies)"""
    try:
        async with app["session"].get(app["upstream"] + "/manifest.json", headers={"X-Forwarded-For": "203.0.113.7"},
                                      timeout=aiohttp.ClientTimeout(total=10)) as r:
            if r.status >= 500:                           # Home Assistant not ready: inconclusive, try again later
                return
            ok = 200 <= r.status < 400                     # 400 = refused; anything else proves nothing either
    except Exception:                                     # noqa: BLE001 - unreachable: try again later
        return
    if ok != app["fwd"]["ok"]:
        app["fwd"]["ok"] = ok
        if ok:
            log("upstream      Home Assistant accepts forwarded client addresses: panels are seen with their real IP")
        else:
            log_warnings(app)


def resolve_dashboards(app):
    """Files of the selected dashboards (+ --dashboard from the command line)."""
    found = {d["key"]: d["file"] for d in discover_dashboards(app["config_dir"])}
    return [found[k] for k in app["settings"].data["dashboards"] if k in found] + list(app["args"].dashboard)


async def apply_changes(app, close_all=False):
    """Re-read dashboards/exclude file; make connected panels reconnect if the filter changed."""
    allow = app["allow"]
    async with app["reload_lock"]:                # one reload at a time (timer, web UI)
        # Dashboards and registries can be several MB: read them in a worker thread so that the
        # proxy keeps forwarding while they are parsed.
        paths = await asyncio.to_thread(resolve_dashboards, app)
        force = allow.dashboards != paths
        if force:
            allow.dashboards = list(paths)
        state = await asyncio.to_thread(allow.read, force)
        changed = allow.commit(state) if state else False
    if changed or close_all:
        targets = list(app["clients"] if close_all else app["filtered"])
        log(f"filter changed: {len(allow.exact)} dashboard entities, {len(allow.wild)} dashboard wildcards, "
            f"{len(allow.excl_pats)} exclude patterns; reconnecting {len(targets)} client(s)")
        log_overlaps(app)
        app["filter_closed"].intersection_update(app["clients"])
        for c in targets:                     # frontend reconnects and resubscribes -> fresh full state
            app["filter_closed"].add(c)
            await c.close(code=1012, message=b"filter changed")
    return changed


def background(coro, name):
    """Start a background task; if it ever stops with an error, say so in the log instead of failing silently."""
    task = asyncio.ensure_future(coro)

    def done(t):
        if not t.cancelled() and t.exception() is not None:
            exc = t.exception()
            warn(f"background task '{name}' stopped: {type(exc).__name__}: {exc}. Restart the add-on if this repeats.")
    task.add_done_callback(done)
    return task


async def forward_prober(app):
    """Probe at startup, then every minute until it works (HA may start later than this add-on)."""
    while True:
        try:
            await probe_forwarding(app)
            note_ok(app, "forwarding probe")
        except Exception as exc:                          # noqa: BLE001
            note_fail(app, "forwarding probe", exc)
        await asyncio.sleep(60 if not app["fwd"]["ok"] else 900)


async def reloader(app, every):
    while True:
        await asyncio.sleep(every)
        try:
            await apply_changes(app)
            note_ok(app, "reload")
        except Exception as exc:                          # noqa: BLE001 - never let the loop die
            note_fail(app, "reload", exc)
