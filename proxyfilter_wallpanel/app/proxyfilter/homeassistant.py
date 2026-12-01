"""Reading Home Assistant's .storage: dashboards, users, registries, time zone."""

import json
import os
import time

from .const import ID_RE


def read_json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def atomic_write(path, text):
    tmp = f"{path}.tmp{os.getpid()}"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def discover_dashboards(config_dir):
    """Dashboards that exist in this HA instance (UI/storage mode)."""
    st = os.path.join(config_dir, ".storage")
    out = [{"key": "lovelace", "title": "Default dashboard (Overview)", "url_path": "(default)"}]
    data = read_json(os.path.join(st, "lovelace_dashboards")) or {}
    for it in ((data.get("data") or {}).get("items") or []):
        key = it.get("id")
        if isinstance(key, str) and ID_RE.match(key):
            out.append({"key": key, "title": it.get("title") or key, "url_path": it.get("url_path") or key})
    for d in out:
        d["file"] = os.path.join(st, "lovelace" if d["key"] == "lovelace" else f"lovelace.{d['key']}")
        d["exists"] = os.path.isfile(d["file"])
    return out


def discover_users(config_dir):
    """Display names of the real (non-system, active) HA users. Only names are read."""
    data = read_json(os.path.join(config_dir, ".storage", "auth")) or {}
    names = {u["name"] for u in ((data.get("data") or {}).get("users") or [])
             if isinstance(u, dict) and u.get("name") and not u.get("system_generated") and u.get("is_active", True)}
    return sorted(names, key=str.lower)


def apply_timezone(config_dir):
    tz = ((read_json(os.path.join(config_dir, ".storage", "core.config")) or {}).get("data") or {}).get("time_zone")
    if tz:
        os.environ["TZ"] = tz
        try:
            time.tzset()
        except AttributeError:
            pass


REGISTRY_FILES = ("core.entity_registry", "core.device_registry")


def registry_entities(config_dir, devices, areas, integrations=()):
    """{entity id: reason} for entities that belong to a device/area/integration the dashboards refer to."""
    if not config_dir or not (devices or areas or integrations):
        return {}
    st = os.path.join(config_dir, ".storage")
    ents = ((read_json(os.path.join(st, "core.entity_registry")) or {}).get("data") or {}).get("entities") or []
    devs = ((read_json(os.path.join(st, "core.device_registry")) or {}).get("data") or {}).get("devices") or []
    dev_area = {d.get("id"): d.get("area_id") for d in devs if isinstance(d, dict)}
    out = {}
    for e in ents:
        eid = e.get("entity_id") if isinstance(e, dict) else None
        if not isinstance(eid, str):
            continue
        dev = e.get("device_id")
        area = e.get("area_id") or dev_area.get(dev)
        if dev and dev in devices:
            out[eid] = "its device is used on a selected dashboard"
        elif e.get("platform") in integrations:
            out[eid] = f"its integration ({e.get('platform')}) is listed by auto-entities on a selected dashboard"
        elif area and area in areas:
            out[eid] = f"its area ({area}) is used on a selected dashboard"
    return out
