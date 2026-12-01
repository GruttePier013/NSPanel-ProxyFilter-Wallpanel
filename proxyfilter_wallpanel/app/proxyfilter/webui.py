"""Web UI (ingress): state for the page and the JSON API."""

import collections
import fnmatch
import os
import shutil
import time

from aiohttp import web

from .const import ENTITY_ID_RE, EXCLUDE_TEMPLATE, INGRESS_GATEWAY, MAX_THROTTLE, UI_LIMITS, VERSION
from .core import apply_changes
from .excludes import ensure_exclude_file, normalize_exclude, read_exclude
from .filtering import group_wildcards
from .health import log_warnings, selftest
from .homeassistant import atomic_write, discover_dashboards, discover_users
from .logs import log, warn
from .monitoring import monitor_state
from .users import effective_users


def build_state(app):
    allow, ui, s = app["allow"], app["ui"], app["settings"].data
    secs = max(ui["secs"], 1)
    rows = ui["counts"].most_common()
    thr = app["opts"]["heavy_per_minute"]
    cand = [(e, n) for e, n in rows if allow(e) and not allow.protected(e)]
    dropped = [(e, n) for e, n in rows if not allow(e)]
    thrott = app["throttle"]
    heavy = [{"entity": e, "rate": round(n * 60 / secs, 1)} for e, n in rows
             if allow.protected(e) and n * 60 / secs >= thr and e not in thrott]
    in_rate = dict(rows)
    busy = [{"entity": e, "rate": round(n * 60 / secs, 1), "protected": allow.protected(e), "seconds": thrott.get(e, 0)}
            for e, n in [r for r in rows if allow(r[0])][:15] if n * 60 / secs >= 0.5]
    min_rate = 1.0
    wild = sorted(group_wildcards(cand).items(), key=lambda kv: -kv[1][1])
    ago = None if not app["seen"]["filtered"] else int(time.time() - app["seen"]["filtered"])
    return {
        "version": VERSION,
        "mode": allow.mode,
        "panel_port": app["args"].listen.rpartition(":")[2],
        "settings": s,
        "dashboards": [{k: d[k] for k in ("key", "title", "url_path", "exists")}
                       for d in discover_dashboards(app["config_dir"])],
        "users": discover_users(app["config_dir"]),
        "warnings": app["warnings"],
        "selftest": app.get("selftest"),
        "health": {"refused": app["health"]["refused"], "max_connections": app["max_connections"],
                   "failures": {k: v for k, v in app["fail"].items() if v["total"]}},
        "heavy": heavy,
        "busy": busy,
        "throttled": [{"entity": e, "seconds": v, "rate": round(in_rate.get(e, 0) * 60 / secs, 1)}
                      for e, v in sorted(thrott.items())],
        "status": {
            "clients": len(app["clients"]), "filtered": len(app["filtered"]),
            "seconds_since_filtered": ago,
            "in_per_min": round(ui["in"] * 60 / secs, 1), "out_per_min": round(ui["out"] * 60 / secs, 1),
            "dashboard_entities": len(allow.exact), "exclude_patterns": len(allow.excl_pats),
            "measured_seconds": ui["secs"],
        },
        "exclude": {"name": os.path.basename(app["exclude_path"] or ""), "exists": bool(app["exclude_path"]) and os.path.isfile(app["exclude_path"])},
        "candidates": [{"entity": e, "rate": round(n * 60 / secs, 1)} for e, n in cand
                       if n * 60 / secs >= min_rate][:40],
        "wildcards": [{"pattern": k, "entities": c, "rate": round(n * 60 / secs, 1)}
                      for k, (c, n) in wild if n * 60 / secs >= min_rate and c > 1][:15],
        "dropped_per_min": round(sum(n for _, n in dropped) * 60 / secs, 1),
        "monitor": monitor_state(app),
    }


def make_ui(app):
    page_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ui", "index.html")

    recent = {"GET": collections.deque(), "POST": collections.deque()}

    @web.middleware
    async def guard(request, handler):
        if request.remote not in (INGRESS_GATEWAY, "127.0.0.1", "::1") and not app["args"].ui_open:
            return web.Response(status=403, text="Open this page from the Home Assistant sidebar.")
        kind = "POST" if request.method == "POST" else "GET"
        q, now = recent[kind], time.time()
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= UI_LIMITS[kind]:                             # rate limit: a runaway tab cannot flood the add-on
            return web.json_response({"ok": False, "error": "too many requests, slow down"}, status=429,
                                     headers={"Retry-After": "10"})
        q.append(now)
        if request.method == "POST" and request.content_type != "application/json":
            return web.json_response({"ok": False, "error": "bad content type"}, status=415)
        try:
            return await handler(request)
        except web.HTTPException:
            raise
        except Exception as exc:                                  # noqa: BLE001 - UI must never crash the proxy
            warn(f"UI error on {request.path}: {type(exc).__name__}: {exc}")
            return web.json_response({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, status=500)

    async def index(_):
        with open(page_path, encoding="utf-8") as fh:
            html = fh.read().replace("__VERSION__", VERSION)
        return web.Response(text=html, content_type="text/html", headers={"Cache-Control": "no-store"})

    async def state(_):
        return web.json_response(build_state(app))

    async def body(request, limit=100):
        try:
            data = await request.json()
        except ValueError:
            raise web.HTTPBadRequest(text="invalid JSON") from None
        return data

    async def set_dashboards(request):
        keys = (await body(request)).get("keys")
        known = {d["key"] for d in discover_dashboards(app["config_dir"])}
        if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
            return web.json_response({"ok": False, "error": "keys must be a list"}, status=400)
        keep = [k for k in app["settings"].data["dashboards"] if k not in known and k in keys]  # keep stale pills removable
        keys = list(dict.fromkeys([k for k in keys if k in known] + keep))
        app["settings"].data["dashboards"] = keys
        app["settings"].save()
        changed = await apply_changes(app)
        log(f"settings      dashboards = {keys or 'none'}")
        log_warnings(app)
        return web.json_response({"ok": True, "changed": changed, "state": build_state(app)})

    async def set_users(request):
        names = (await body(request)).get("names")
        if not isinstance(names, list) or not all(isinstance(k, str) for k in names):
            return web.json_response({"ok": False, "error": "names must be a list"}, status=400)
        names = list(dict.fromkeys(n.strip()[:100] for n in names if n.strip()))[:20]
        app["settings"].data["users"] = names
        app["settings"].save()
        app["users"] = effective_users(app)
        log(f"settings      selected users = {names or 'none'}")
        log_warnings(app)
        await apply_changes(app, close_all=True)          # everybody re-identifies
        return web.json_response({"ok": True, "state": build_state(app)})

    async def set_scope(request):
        scope = (await body(request)).get("scope")
        if scope not in ("port", "users"):
            return web.json_response({"ok": False, "error": "scope must be port or users"}, status=400)
        app["settings"].data["scope"] = scope
        app["settings"].save()
        app["users"] = effective_users(app)
        log(f"settings      filter scope = {'everything on this port' if scope == 'port' else 'selected users'}")
        log_warnings(app)
        await apply_changes(app, close_all=True)
        return web.json_response({"ok": True, "state": build_state(app)})

    async def run_selftest(_):
        await selftest(app)
        return web.json_response({"ok": True, "state": build_state(app)})

    async def set_throttle(request):
        b = await body(request)
        entity, secs = b.get("entity"), b.get("seconds")
        if not (isinstance(entity, str) and ENTITY_ID_RE.match(entity)) or isinstance(secs, bool) \
                or not isinstance(secs, int) or not 0 <= secs <= MAX_THROTTLE:
            return web.json_response({"ok": False, "error": "need an entity id and 0-600 seconds"}, status=400)
        thr = app["settings"].data["throttle"]
        if secs == 0:
            thr.pop(entity, None)
        elif entity in thr or len(thr) < 100:
            thr[entity] = secs
        else:
            return web.json_response({"ok": False, "error": "at most 100 throttled entities"}, status=400)
        app["settings"].save()
        log(f"settings      throttle {entity} = {secs or 'off'}")
        return web.json_response({"ok": True, "state": build_state(app)})

    async def lists(request):
        kind = request.query.get("kind")
        allow, ui = app["allow"], app["ui"]
        secs, counts, known = max(ui["secs"], 1), ui["counts"], app["known"]
        if kind == "dashboard":
            items = [{"entity": e, "reason": r, "rate": round(counts.get(e, 0) * 60 / secs, 1),
                      "known": (e in known) if known else None} for e, r in sorted(allow.exact.items())]
            return web.json_response({"ok": True, "items": items, "wildcards": allow.wild,
                                      "known_count": sum(1 for i in items if i["known"]) if known else None})
        if kind == "exclude":
            items = []
            for pat in allow.excl_pats:
                hit = [(e, n) for e, n in counts.items() if fnmatch.fnmatchcase(e, pat) and not allow.protected(e)]
                items.append({"pattern": pat, "seen": len(hit),
                              "rate": round(sum(n for _, n in hit) * 60 / secs, 1)})
            return web.json_response({"ok": True, "items": items})
        return web.json_response({"ok": False, "error": "kind must be dashboard or exclude"}, status=400)

    async def get_exclude(_):
        path = app["exclude_path"]
        if not path:
            return web.json_response({"ok": False, "error": "no exclude file configured"}, status=404)
        ensure_exclude_file(path)
        text, exists = read_exclude(path)
        _, _, errors, warnings = normalize_exclude(text)
        return web.json_response({"ok": True, "text": text, "exists": exists, "template": EXCLUDE_TEMPLATE,
                                  "errors": errors, "warnings": warnings, "overlaps": app["allow"].overlaps()})

    async def put_exclude(request):
        path = app["exclude_path"]
        if not path:
            return web.json_response({"ok": False, "error": "no exclude file configured"}, status=404)
        text = (await body(request)).get("text")
        if not isinstance(text, str) or len(text) > 200_000:
            return web.json_response({"ok": False, "error": "text missing or too large"}, status=400)
        new, converted, errors, warnings = normalize_exclude(text)
        if errors:
            return web.json_response({"ok": False, "errors": errors}, status=400)
        backup = None
        if os.path.exists(path):
            backup = path + ".bak"
            shutil.copy(path, backup)
        atomic_write(path, new)
        changed = await apply_changes(app)
        n = len(app["allow"].excl_pats)
        log(f"settings      exclude file saved from the UI: {n} patterns, {converted} line(s) converted")
        for wmsg in warnings:
            warn(f"exclude file: {wmsg}")
        return web.json_response({"ok": True, "text": new, "converted": converted, "warnings": warnings,
                                  "patterns": n, "changed": changed, "backup": os.path.basename(backup or ""),
                                  "overlaps": app["allow"].overlaps()})

    async def explain(request):
        entity = request.query.get("entity", "").strip().lower()
        if not ENTITY_ID_RE.match(entity):
            return web.json_response({"ok": False, "error": "enter an entity id such as sensor.example_temperature"}, status=400)
        passes, why = app["allow"].explain(entity)
        return web.json_response({"ok": True, "entity": entity, "passes": passes, "reason": why})

    async def normalize(request):
        """Clean up lines you want to add (nothing is written anywhere)."""
        text = (await body(request)).get("text")
        if not isinstance(text, str) or len(text) > 200_000:
            return web.json_response({"ok": False, "error": "text missing or too large"}, status=400)
        new, converted, errors, warnings = normalize_exclude(text)
        return web.json_response({"ok": not errors, "text": new, "converted": converted,
                                  "errors": errors, "warnings": warnings})

    async def secure_headers(_, response):
        response.headers.update({
            "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                                       "connect-src 'self'; img-src data:; base-uri 'none'; form-action 'none'"})

    ui = web.Application(middlewares=[guard], client_max_size=300_000)
    ui.on_response_prepare.append(secure_headers)
    ui.router.add_get("/", index)
    ui.router.add_get("/api/state", state)
    ui.router.add_post("/api/dashboards", set_dashboards)
    ui.router.add_post("/api/users", set_users)
    ui.router.add_post("/api/scope", set_scope)
    ui.router.add_post("/api/throttle", set_throttle)
    ui.router.add_get("/api/exclude", get_exclude)
    ui.router.add_post("/api/exclude", put_exclude)
    ui.router.add_post("/api/exclude/normalize", normalize)
    ui.router.add_get("/api/explain", explain)
    ui.router.add_get("/api/list", lists)
    ui.router.add_post("/api/selftest", run_selftest)
    return ui
