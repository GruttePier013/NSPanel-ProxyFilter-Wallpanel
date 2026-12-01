"""Websocket proxy: the filtered entity stream to the panel."""

import asyncio
import json
import time
import traceback

import aiohttp
from aiohttp import WSMsgType, web

from .const import CONN_RESET, UP_MAX, WS_CLIENT_MAX
from .filtering import filter_event
from .health import note_fail, note_ok
from .logs import log, warn
from .monitoring import disconnect_cause
from .net import forward_headers, peer_of
from .throttling import Throttle
from .users import identify, user_matches


async def ws_proxy(request):
    app = request.app
    if len(app["clients"]) >= app["max_connections"]:
        app["health"]["refused"] += 1
        if time.time() - app["health"]["refused_at"] > 60:                  # one log line per minute at most
            app["health"]["refused_at"] = time.time()
            warn(f"too many websocket connections ({len(app['clients'])}, limit {app['max_connections']}): "
                 f"refusing {peer_of(request)}. Raise max_connections if you really use that many panels.")
        return web.Response(status=503, text="too many connections", headers={"Retry-After": "10"})
    client = web.WebSocketResponse(max_msg_size=WS_CLIENT_MAX, heartbeat=30)
    await client.prepare(request)
    sub_ids, seen = set(), set()
    throttle = Throttle()
    app["throttles"].add(throttle)
    stats, ui = app["stats"], app["ui"]
    users = app["users"]
    st = {"filter": False, "user": None, "token": None, "ent": None}

    def start_filtering():
        if not st["filter"]:
            st["filter"] = True
            if not app["filtered"]:
                app["rearm"]["v"] = True
            app["filtered"].add(client)
            app["seen"]["filtered"] = time.time()

    if not users:
        start_filtering()                                 # no user selected: filter everybody
    app["clients"].add(client)
    peer, t_start = peer_of(request), time.time()
    conn = {"in": 0, "out": 0}
    log(f"ws connect    {peer} ua={request.headers.get('User-Agent', '?')[:80]!r}")
    fwd = forward_headers(request)
    reason = "closed"
    try:
        async with app["session"].ws_connect(app["up_ws"], max_msg_size=UP_MAX, heartbeat=30, headers=fwd) as up:
            note_ok(app, "Home Assistant connection")

            async def c2u():
                async for m in client:
                    if m.type == WSMsgType.TEXT:
                        if users and st["token"] is None and '"access_token"' in m.data[:300]:
                            try:
                                j = json.loads(m.data)
                                if j.get("type") == "auth" and isinstance(j.get("access_token"), str):
                                    st["token"] = j["access_token"]       # only used after HA has accepted it
                            except (ValueError, AttributeError):
                                pass
                        if "subscribe_entities" in m.data:
                            try:
                                j = json.loads(m.data)
                                if j.get("type") == "subscribe_entities":
                                    sub_ids.add(j["id"])
                                    st["ent"] = j["id"]
                                    log(f"ws subscribe  {peer} subscribe_entities id={j['id']}")
                            except (ValueError, KeyError, AttributeError, TypeError):
                                pass
                        elif sub_ids and "unsubscribe_events" in m.data:
                            try:
                                j = json.loads(m.data)
                                if j.get("type") == "unsubscribe_events" and j.get("subscription") in sub_ids:
                                    sub_ids.discard(j["subscription"])
                                    seen.discard(j["subscription"])
                                    if st["ent"] == j["subscription"]:
                                        st["ent"] = max(sub_ids) if sub_ids else None
                            except (ValueError, AttributeError, TypeError):
                                pass
                        await up.send_str(m.data)
                    elif m.type == WSMsgType.BINARY:
                        await up.send_bytes(m.data)
                    else:
                        break

            def filter_msg(j):
                ev = j.get("event") if isinstance(j, dict) else None
                if not (st["filter"] and isinstance(ev, dict) and j.get("id") in sub_ids
                        and ("a" in ev or "c" in ev or "r" in ev)):
                    return j
                n_in = sum(len(ev.get(k, ())) for k in "acr")
                if "a" in ev:
                    app["known"].update(ev["a"])                  # all entity ids that exist in HA (for the UI lists)
                new = filter_event(ev, app["allow"], [app["counts"], ui["counts"]])
                if new and (app["throttle"] or throttle.pend):
                    throttle.apply(new, app["throttle"], time.monotonic())
                n_out = sum(len(new.get(k, ())) for k in "acr")
                for d in (stats, ui, app["totals"]):
                    d["in"] += n_in
                    d["out"] += n_out
                conn["in"] += n_in
                conn["out"] += n_out
                first = j["id"] not in seen
                seen.add(j["id"])
                if not new and not first:
                    return None
                j["event"] = new
                return j

            async def u2c():
                async for m in up:
                    if m.type == WSMsgType.TEXT:
                        data = m.data
                        if data[:40].replace(" ", "").startswith('{"type":"auth_'):
                            head = data[:40]
                            if '"auth_ok"' in head:
                                log(f"ws auth       {peer} OK")
                                if users and st["token"] and st["user"] is None:
                                    # HA accepted this token, so the extra lookup cannot trigger failed-login bans
                                    user = await identify(app, st["token"], fwd)
                                    st["user"], st["token"] = user or {}, None
                                    if user:
                                        hit = user_matches(user, users)
                                        log(f"ws user       {peer} {user.get('name')!r} -> "
                                            + ("FILTERED" if hit else "passthrough (not a selected user)"))
                                        if hit:
                                            start_filtering()
                                    else:
                                        log(f"ws user       {peer} unknown (lookup failed) -> passthrough")
                            elif '"auth_invalid"' in head:
                                log(f"ws auth       {peer} FAILED (auth_invalid)")
                        if st["filter"] and sub_ids and (data[:1] == "[" or '"event"' in data[:80]):
                            try:
                                j = json.loads(data)
                            except ValueError:
                                j = None
                            if isinstance(j, list):        # coalesced frame
                                out = [x for x in (filter_msg(x) for x in j) if x is not None]
                                if not out:
                                    continue
                                data = json.dumps(out, separators=(",", ":"))
                            elif isinstance(j, dict):
                                out = filter_msg(j)
                                if out is None:
                                    continue
                                data = json.dumps(out, separators=(",", ":"))
                        await client.send_str(data)
                    elif m.type == WSMsgType.BINARY:
                        await client.send_bytes(m.data)
                    else:
                        break

            async def flusher():
                """Send held (throttled) updates once their interval has passed."""
                while True:
                    await asyncio.sleep(0.5)
                    if not throttle.pend or st["ent"] is None:
                        continue
                    try:
                        due = throttle.flush(app["throttle"], time.monotonic())
                        if due:
                            for d in (stats, ui, conn, app["totals"]):
                                d["out"] += len(due)
                            await client.send_str(json.dumps(
                                {"id": st["ent"], "type": "event", "event": {"c": due}}, separators=(",", ":")))
                    except (ConnectionError, RuntimeError):
                        return                                     # connection is closing
                    except Exception as exc:                       # noqa: BLE001 - keep flushing, but say why
                        warn(f"throttle flush for {peer} failed: {type(exc).__name__}: {exc}")

            tasks = [asyncio.ensure_future(c2u()), asyncio.ensure_future(u2c())]
            fl = asyncio.ensure_future(flusher())
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            fl.cancel()
            for t in pending:
                t.cancel()
            side = "client" if tasks[0] in done else "upstream"
            reason = f"{side} closed (client code={client.close_code}, upstream code={up.close_code})"
            for t in done:
                exc = None if t.cancelled() else t.exception()
                if exc is not None:
                    reason = f"{side} closed, then error: {type(exc).__name__}: {exc}"
                    if not isinstance(exc, (ConnectionError, CONN_RESET)):
                        traceback.print_exception(exc)
    except aiohttp.ClientError as exc:
        reason = f"upstream error: {exc}"
        note_fail(app, "Home Assistant connection", exc)
    except ConnectionResetError as exc:
        reason = f"connection reset: {exc}"
    except asyncio.CancelledError:
        reason = "cancelled"
    finally:
        app["clients"].discard(client)
        app["filtered"].discard(client)
        app["throttles"].discard(throttle)
        app["throttle_closed"]["held"] += throttle.held
        app["throttle_closed"]["merged"] += throttle.merged
        await client.close()
        app["disconnects"][disconnect_cause(app, client, reason)] += 1
        app["filter_closed"].discard(client)
        log(f"ws disconnect {peer} after {time.time() - t_start:.0f}s ({reason}); "
            f"{'filtered' if st['filter'] else 'passthrough'}; "
            f"entity updates in={conn['in']} forwarded={conn['out']}")
    return client
