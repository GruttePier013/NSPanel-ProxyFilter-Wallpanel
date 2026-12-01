"""Starting and stopping the proxy and the web UI."""

import asyncio
import collections
import ipaddress
import os
import signal
import sys
import time
from urllib.parse import urlsplit

import aiohttp
from aiohttp import web

from .config import parse_args, Settings
from .const import VERSION
from .core import background, forward_prober, reloader, resolve_dashboards
from .excludes import ensure_exclude_file
from .filtering import Allow
from .health import log_overlaps, log_warnings, selftest
from .homeassistant import apply_timezone
from .logs import log, warn
from .monitoring import latency_monitor, report
from .proxy_http import handler
from .users import effective_users
from .webui import make_ui


async def make_app(args):
    settings = Settings(os.path.join(args.data_dir, "settings.json"))
    if settings.prev_version and settings.prev_version != VERSION:
        log(f"update        updated from {settings.prev_version} to {VERSION}; your dashboards, scope, throttles "
            f"and exclude file are kept")
    try:
        settings.save()                                   # records the running version
    except OSError as exc:
        warn(f"cannot write settings to {settings.path}: {exc}")
    exclude_path = args.exclude_file[0] if args.exclude_file else None
    ensure_exclude_file(exclude_path)
    up = urlsplit(args.upstream)
    app = web.Application(client_max_size=1024)   # bodies are streamed, never buffered
    app["args"], app["settings"], app["config_dir"] = args, settings, args.config_dir
    app["exclude_path"] = exclude_path
    app["opts"] = {"min_per_minute": args.min_per_min, "min_per_hour": args.min_per_hr,
                   "heavy_per_minute": args.heavy_per_min}
    app["upstream"] = args.upstream.rstrip("/")
    app["up_host"] = up.netloc
    app["up_ws"] = ("wss" if up.scheme == "https" else "ws") + "://" + up.netloc + "/api/websocket"
    app["stats"] = {"in": 0, "out": 0}                # since the last statistics report
    app["totals"] = {"in": 0, "out": 0}               # since the add-on started (monitoring)
    app["ui"] = {"in": 0, "out": 0, "secs": 0, "counts": collections.Counter()}
    app["seen"] = {"filtered": 0}
    app["clients"], app["filtered"] = set(), set()
    app["throttles"] = set()                          # Throttle state of every open connection (monitoring)
    app["throttle_closed"] = {"held": 0, "merged": 0}  # totals of connections that have closed
    app["disconnects"] = collections.Counter()
    app["filter_closed"] = set()                      # connections we closed because the filter changed
    app["started"] = time.monotonic()
    app["cpu"] = {"cpu": time.process_time(), "at": time.monotonic(), "pct": None}
    app["latency"] = {"last_ms": None, "error": None, "samples": collections.deque(maxlen=10)}
    app["users"] = effective_users(app)
    app["user_cache"] = {}
    app["known"] = set()
    app["throttle"] = settings.data["throttle"]        # entity id -> minimum seconds between updates
    app["blocked_at"] = 0
    app["max_connections"] = args.max_connections
    app["health"] = {"refused": 0, "refused_at": 0}
    app["fail"] = {}
    app["fwd"] = {"ok": None}                         # None = not probed yet, True/False after the probe
    app["trusted_nets"] = []
    for net in args.trusted_proxy:
        try:
            app["trusted_nets"].append(ipaddress.ip_network(net.strip(), strict=False))
        except ValueError:
            warn(f"ignoring invalid trusted proxy address {net!r}")
    app["rearm"] = {"v": False}
    app["counts"] = collections.Counter()
    app["warnings"] = []
    app["reload_lock"] = asyncio.Lock()
    app["allow"] = Allow([], args.allow, args.mode, args.exclude, args.exclude_file, args.config_dir)
    app["allow"].set_dashboards(resolve_dashboards(app))
    app["session"] = aiohttp.ClientSession(auto_decompress=False,
                                           connector=aiohttp.TCPConnector(ssl=None if args.verify_ssl else False),
                                           timeout=aiohttp.ClientTimeout(total=None, sock_connect=10))
    app.router.add_route("*", "/{tail:.*}", handler)

    async def start_bg(a):
        a["bg"] = [background(selftest(a), "self-test"),
                   background(forward_prober(a), "forwarding probe"),
                   background(report(a, args.report, args.top, args.fast_count, args.slow_report), "statistics report"),
                   background(reloader(a, args.reload), "reload"),
                   background(latency_monitor(a), "latency monitor")]

    async def stop_bg(a):
        for t in a["bg"]:
            t.cancel()
        await a["session"].close()

    app.on_startup.append(start_bg)
    app.on_cleanup.append(stop_bg)
    log(f"Proxyfilter for photo/wallpanel {VERSION}")
    log(f"mode          {args.mode}; dashboard entities that always pass: {len(app['allow'].exact)}; "
        f"exclude patterns: {len(app['allow'].excl_pats)}")
    log("filtered for  " + (f"users {sorted(app['users'])} (everybody else: passthrough)"
                           if app["users"] else "every connection on this port (dedicated panel port)"))
    log(f"listening     proxy {args.listen} -> {args.upstream}; web UI {args.ui_listen}")
    if not args.verify_ssl and up.scheme == "https":
        log("upstream      SSL certificate of Home Assistant is not verified (verify_ssl off)")
    log_overlaps(app)
    log_warnings(app)
    return app


async def start_servers(args):
    """Start proxy + UI. Returns (runners, proxy_app)."""
    apply_timezone(args.config_dir)
    app = await make_app(args)
    runners = []
    for application, addr in ((app, args.listen), (make_ui(app), args.ui_listen)):
        runner = web.AppRunner(application, access_log=None)
        await runner.setup()
        host, _, port = addr.rpartition(":")
        await web.TCPSite(runner, host or "0.0.0.0", int(port)).start()
        runners.append(runner)
    return runners, app


async def amain(args):
    runners, papp = await start_servers(args)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass
    await stop.wait()
    log("stopping      closing connections")
    # Close open panel connections first and never wait long: Supervisor kills the container after ~10 s,
    # which Home Assistant reports as an add-on error.
    for c in list(papp["clients"]):
        try:
            await asyncio.wait_for(c.close(code=1001, message=b"add-on stopping"), 1)
        except Exception:                                  # noqa: BLE001
            pass
    for r in runners:
        try:
            await asyncio.wait_for(r.cleanup(), 3)
        except Exception:                                  # noqa: BLE001
            pass
    log("stopped")


def main():
    try:
        asyncio.run(amain(parse_args()))
    except KeyboardInterrupt:
        pass
    sys.stdout.flush()
    os._exit(0)                                           # clean exit code even if a stray task lingers
