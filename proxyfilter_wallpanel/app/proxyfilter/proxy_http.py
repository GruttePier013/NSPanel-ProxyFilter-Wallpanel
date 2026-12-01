"""HTTP proxy and the request entry point (local-only check, health endpoint)."""

import time

import aiohttp
from aiohttp import web

from .const import HOP, LOGIN_PATHS
from .health import note_fail, note_ok
from .logs import log, warn
from .net import _ip, is_local, peer_of, upstream_headers
from .proxy_ws import ws_proxy


async def http_proxy(request):
    app = request.app
    raw = request.rel_url.raw_path_qs
    if not raw.startswith("/"):
        return web.Response(status=400, text="bad request target")
    url = app["upstream"] + raw
    headers = upstream_headers(request)
    body = request.content if request.can_read_body else None      # streamed: no buffering of big uploads
    peer = peer_of(request)
    path = request.path                       # never log the query string (may hold codes/tokens)
    resp = None
    try:
        async with app["session"].request(
                request.method, url, headers=headers, data=body,
                allow_redirects=False) as r:    # the session has auto_decompress=False (aiohttp 3.8 has no per-request option)
            note_ok(app, "Home Assistant connection")
            resp = web.StreamResponse(status=r.status, reason=r.reason)
            for k, v in r.headers.items():
                if k.lower() not in HOP:
                    resp.headers.add(k, v)
            await resp.prepare(request)
            async for chunk in r.content.iter_chunked(65536):
                await resp.write(chunk)
            await resp.write_eof()
            if request.app["args"].verbose or r.status >= 400 or path.startswith(LOGIN_PATHS):
                tag = "login" if path.startswith(LOGIN_PATHS) else "http "
                log(f"{tag}         {peer} {request.method} {path} -> {r.status}")
            return resp
    except ConnectionError as exc:
        if request.app["args"].verbose:
            log(f"http          {peer} {request.method} {path} client aborted ({type(exc).__name__})")
        return resp if resp is not None else web.Response(status=499)
    except aiohttp.ClientError as exc:
        note_fail(app, "Home Assistant connection", exc)
        if resp is not None and resp.prepared:            # headers already sent: just end the response
            log(f"http          {peer} {request.method} {path} upstream error while streaming: {exc}")
            return resp
        log(f"http          {peer} {request.method} {path} -> 502 upstream error: {exc}")
        return web.Response(status=502, text=f"upstream error: {exc}")


async def handler(request):
    app = request.app
    if app["args"].local_only:
        if not is_local(_ip(request.remote)):
            if time.time() - app["blocked_at"] > 60:                    # one log line per minute at most
                app["blocked_at"] = time.time()
                warn(f"refused a connection from public address {request.remote} (local_only is on)")
            return web.Response(status=403, text="forbidden")
    if request.path == "/__health":
        return web.json_response({"status": "ok"})
    if request.path == "/api/websocket" and request.headers.get("Upgrade", "").lower() == "websocket":
        return await ws_proxy(request)
    return await http_proxy(request)
