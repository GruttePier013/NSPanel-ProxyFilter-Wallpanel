"""Proxyfilter for photo/wallpanel: a filtering reverse proxy for the Home Assistant frontend.

Modules, from the bottom up:
  const, logs           constants and log lines
  net                   client addresses, forwarding headers, local-network check
  homeassistant, users  reading Home Assistant's .storage; which user a connection is
  filtering, excludes   dashboard scanning, the Allow filter, the exclude file
  throttling            per-entity throttling
  health, monitoring    warnings, self-test, statistics and monitoring figures
  proxy_http, proxy_ws  the HTTP and websocket proxies
  core                  applying filter changes, background jobs
  webui                 the web UI API
  config, server        options and command line; starting and stopping
"""

from .config import apply_options, parse_args, upstream_problem
from .const import UP_MAX, VERSION
from .excludes import normalize_exclude, parse_pattern_line
from .filtering import Allow, scan_dashboard
from .health import note_fail, note_ok, upstream_hint
from .homeassistant import discover_dashboards, discover_users, registry_entities
from .logs import clean
from .net import _ip, client_chain, is_local
from .proxy_http import handler
from .server import main, start_servers
from .throttling import Throttle, merge_diff

__all__ = ["VERSION", "UP_MAX", "Allow", "Throttle", "_ip", "apply_options", "clean", "client_chain",
           "discover_dashboards", "discover_users", "handler", "is_local", "main", "merge_diff", "normalize_exclude",
           "note_fail", "note_ok", "parse_args", "parse_pattern_line", "registry_entities", "scan_dashboard",
           "start_servers", "upstream_hint", "upstream_problem"]
