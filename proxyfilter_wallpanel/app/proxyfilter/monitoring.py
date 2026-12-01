"""Statistics reports and the monitoring figures (latency, memory, CPU, disconnects)."""

import asyncio
import os
import sys
import time

import aiohttp

from .filtering import group_wildcards
from .logs import log, warn


async def report(app, every, top, fast_count, slow_every):
    """Per-minute reports for the first `fast_count` reports after startup or after a panel
    (re)connects from idle, then one report per `slow_every` seconds."""
    fast_left = fast_count
    active = elapsed = 0
    ui = app["ui"]
    while True:
        for _ in range(every):
            await asyncio.sleep(1)
            if app["filtered"]:
                active += 1
                ui["secs"] += 1
                if ui["secs"] >= 1800:                    # decay: the UI shows roughly the last 15-30 min
                    ui["secs"] //= 2
                    ui["in"] //= 2
                    ui["out"] //= 2
                    for k in list(ui["counts"]):
                        ui["counts"][k] //= 2
                        if not ui["counts"][k]:
                            del ui["counts"][k]
            if app["rearm"]["v"]:
                app["rearm"]["v"] = False
                fast_left = fast_count
        elapsed += every
        slow = fast_left <= 0
        if slow and elapsed < slow_every:
            continue
        if not active:
            elapsed = 0
            continue
        s, counts, allow = app["stats"], app["counts"], app["allow"]
        unit, factor = ("hr", 3600) if slow else ("min", 60)

        def rate(n):
            return n * factor / active

        tag = "hourly" if slow else f"{fast_count - fast_left + 1}/{fast_count}"
        log(f"stats {tag:<7} entity updates in={s['in']} forwarded={s['out']} "
            f"dropped={s['in'] - s['out']} clients={len(app['filtered'])} "
            f"(last {elapsed}s, connected {active}s)")
        if counts:
            rows = counts.most_common()
            heavy = [(e, n * 60 / active) for e, n in rows if allow.protected(e)
                     and e not in app["throttle"] and n * 60 / active >= app["opts"]["heavy_per_minute"]]
            for e, r in heavy[:10]:
                warn(f"heavy dashboard entity: {e} updates {r:.0f}x/min and always passes the filter. "
                     f"Remove it from the wall panel dashboard if the panel feels slow.")
        if top and counts:
            dropped = [(e, n) for e, n in rows if not allow(e)]
            keep = [(e, n) for e, n in rows if allow(e)]
            protected = [(e, n) for e, n in keep if allow.protected(e)]
            cand = [(e, n) for e, n in keep if not allow.protected(e)]
            if allow.mode == "exclude":
                src = ", ".join(os.path.basename(f) for f in allow.exclude_files) or "exclude patterns"
            else:
                src = "include mode (not on a selected dashboard)"
            log(f"~{rate(sum(n for _, n in dropped)):.1f}/{unit} [dropped] {len(dropped)} entities from {src}")
            thr = app["opts"]["min_per_hour" if slow else "min_per_minute"]

            def block(title, items, mark):
                shown = [(e, n) for e, n in items if rate(n) >= thr][:top]
                hidden = len(items) - len([1 for _, n in items if rate(n) >= thr])
                log(f"~{rate(sum(n for _, n in items)):.1f}/{unit} {title}: {len(items)} entities"
                    + (f" ({hidden} below {thr:g}/{unit} hidden)" if hidden else ""))
                for e, n in shown:
                    log(f"{rate(n):8.1f}/{unit}  {e}  [{mark}]")

            block("[passed] dashboard entities (always pass)", protected, "dashboard")
            block("[passed] not on a dashboard or exclude list (candidates for the exclude file)", cand, "passed")
            wild = [(k, c, n) for k, (c, n) in sorted(group_wildcards(cand).items(), key=lambda kv: -kv[1][1])
                    if rate(n) >= thr]
            if wild:
                log("suggested wildcards for the candidates above:")
                for k, c, n in wild[:top]:
                    log(f"{rate(n):8.1f}/{unit}  {k}  [{c} entities]")
        if not slow:
            fast_left -= 1
            if fast_left == 0:
                log("stats         per-minute reports done; from now one report per hour "
                    "(a panel reconnecting after idle re-enables per-minute reports)")
        s["in"] = s["out"] = 0
        counts.clear()
        active = elapsed = 0


def memory_mb():
    """Resident memory of this process in MB (Linux /proc; elsewhere the peak from getrusage)."""
    try:
        with open("/proc/self/status", encoding="ascii") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    return round(int(line.split()[1]) / 1024, 1)
    except (OSError, ValueError, IndexError):
        pass
    try:
        import resource
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return round(peak / (1024 * 1024 if sys.platform == "darwin" else 1024), 1)
    except (ImportError, OSError):
        return None


def cpu_percent(app):
    """CPU used by this add-on since the previous sample (at least 5 s apart), in % of one core."""
    cpu, now = time.process_time(), time.monotonic()
    prev = app["cpu"]
    if now - prev["at"] >= 5:
        prev["pct"] = round(100 * (cpu - prev["cpu"]) / (now - prev["at"]), 1)
        prev["cpu"], prev["at"] = cpu, now
    return prev["pct"]


async def latency_monitor(app, every=60):
    """Round trip to Home Assistant (a small static file), every minute."""
    lat = app["latency"]
    while True:
        t0 = time.monotonic()
        try:
            async with app["session"].get(app["upstream"] + "/manifest.json",
                                          timeout=aiohttp.ClientTimeout(total=10)) as r:
                await r.read()
            ms = round((time.monotonic() - t0) * 1000)
            lat["samples"].append(ms)
            lat["last_ms"], lat["error"] = ms, None
        except Exception as exc:                          # noqa: BLE001 - reported in the UI
            lat["last_ms"], lat["error"] = None, type(exc).__name__
        await asyncio.sleep(every)


def disconnect_cause(app, client, reason):
    if client in app["filter_closed"]:
        return "filter changed (panel reconnects)"
    if reason.startswith("client closed"):
        return "closed by the panel"
    if reason.startswith("upstream closed"):
        return "closed by Home Assistant"
    if reason.startswith("upstream error"):
        return "Home Assistant unreachable"
    return "other (reset, error, shutdown)"


def monitor_state(app):
    thr = list(app["throttles"])
    lat, closed = app["latency"], app["throttle_closed"]
    samples = list(lat["samples"])
    return {
        "uptime_seconds": int(time.monotonic() - app["started"]),
        "clients": len(app["clients"]), "filtered": len(app["filtered"]),
        "latency_ms": lat["last_ms"], "latency_error": lat["error"],
        "latency_avg_ms": round(sum(samples) / len(samples)) if samples else None,
        "memory_mb": memory_mb(), "cpu_percent": cpu_percent(app),
        "updates_in": app["totals"]["in"], "forwarded": app["totals"]["out"],
        "dropped": max(app["totals"]["in"] - app["totals"]["out"], 0),
        "throttle_held": closed["held"] + sum(t.held for t in thr),
        "throttle_merged": closed["merged"] + sum(t.merged for t in thr),
        "throttle_pending": sum(len(t.pend) for t in thr),
        "disconnects": dict(app["disconnects"].most_common()),
    }
