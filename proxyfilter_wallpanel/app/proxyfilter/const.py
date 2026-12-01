"""Constants shared by the modules."""

import re

import aiohttp


VERSION = "2.1.1"


HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
       "te", "trailers", "transfer-encoding", "upgrade", "host"}


BUILTIN_ALLOW = ["sun.sun", "zone.*", "person.*", "persistent_notification.*"]


HEAVY_DOMAINS = ("camera", "image", "media_player")


ENTITY_RE = re.compile(r"\b[a-z][a-z0-9_]*\.[a-z0-9_]+\b")


TOKEN_RE = re.compile(r"^[a-z][a-z0-9_]*\.[a-z0-9_*?]+$")


ID_RE = re.compile(r"^[a-z0-9_]{1,64}$")


ENTITY_ID_RE = re.compile(r"^[a-z][a-z0-9_]*\.[a-z0-9_]+$")


MAX_THROTTLE = 600                     # seconds


LOGIN_PATHS = ("/auth/token", "/auth/login_flow", "/auth/authorize", "/auth/revoke")


INGRESS_GATEWAY = "172.30.32.2"


FWD_HEADERS = {"x-forwarded-for", "x-forwarded-host", "x-forwarded-proto", "x-real-ip", "forwarded"}


# aiohttp 3.10+ has ClientConnectionResetError; older releases (Debian, older Alpine) raise ConnectionResetError
CONN_RESET = getattr(aiohttp, "ClientConnectionResetError", ConnectionResetError)


UP_MAX = 64 * 1024 * 1024              # largest message accepted from Home Assistant (a full state dump is a few MB)


DEFAULT_MAX_CONNECTIONS = 20           # simultaneous websocket connections through the proxy


UI_LIMITS = {"GET": 120, "POST": 60}   # web UI requests per minute (the page polls 12 times a minute)


WS_CLIENT_MAX = 16 * 1024 * 1024        # largest message a client may send us (HA itself allows far less)


EXCLUDE_TEMPLATE = """\
# Proxyfilter for photo/wallpanel - entities your wall panel does NOT need.
# (You can edit it here or in the add-on's web UI; the add-on keeps a .bak copy when saving from the UI.)
#
# One pattern per line. * and ? are wildcards. Everything after # is a comment.
# Entities used on the dashboards you selected are NEVER blocked, whatever is
# listed here: literal entity ids, wildcards such as sensor.climate_living_*, and the
# entities of devices/areas that the dashboards refer to.
#
# You can paste lines straight from the add-on log; the entity is extracted for you.
#
# Generic examples (remove the # to activate):
# sensor.example_inverter_*            # everything from one chatty device
# sensor.example_meter_phase_?_current # ? matches exactly one character
# binary_sensor.example_motion_*
# update.*                             # a whole domain
"""
