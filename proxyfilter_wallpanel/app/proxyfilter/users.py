"""Which Home Assistant user a panel connection belongs to."""

import asyncio
import hashlib
import time

from .const import UP_MAX
from .logs import warn


def effective_users(app):
    s = app["settings"].data
    names = {u.lower() for u in s["users"]} if s["scope"] == "users" else set()
    return names | {u.strip().lower() for u in app["args"].user if u.strip()}


def user_matches(user, wanted):
    return bool(user) and (str(user.get("name", "")).lower() in wanted
                           or str(user.get("id", "")).lower() in wanted)


async def _whoami(app, token, headers=None):
    async with app["session"].ws_connect(app["up_ws"], max_msg_size=UP_MAX, headers=headers) as ws:
        await ws.receive_json()                                   # auth_required
        await ws.send_json({"type": "auth", "access_token": token})
        if (await ws.receive_json()).get("type") != "auth_ok":
            return None
        await ws.send_json({"id": 1, "type": "auth/current_user"})
        r = await ws.receive_json()
        return r.get("result") if r.get("success") else None


async def identify(app, token, headers=None):
    """Cached lookup of the HA user behind an access token (None = unknown -> fail open)."""
    key = hashlib.sha256(token.encode()).hexdigest()
    cache, now = app["user_cache"], time.time()
    hit = cache.get(key)
    if hit and hit[0] > now:
        return hit[1]
    try:
        user = await asyncio.wait_for(_whoami(app, token, headers), 10)
    except Exception as exc:                                      # noqa: BLE001 - fail open
        warn(f"user lookup failed ({type(exc).__name__}: {exc}); this connection is NOT filtered")
        return None
    if user:
        if len(cache) > 200:
            for k in [k for k, (t, _) in cache.items() if t <= now]:
                del cache[k]
        cache[key] = (now + 300, user)
    return user
