"""Which entities reach the panel: dashboard scanning, the Allow filter, filtering of entity events."""

import collections
import fnmatch
import json
import os
import re

from .const import BUILTIN_ALLOW, ENTITY_RE, ID_RE
from .excludes import parse_pattern_line
from .homeassistant import registry_entities, REGISTRY_FILES
from .logs import warn


WILD_RE = re.compile(r"\b[a-z][a-z0-9_]*\.[a-z0-9_]*[*?][a-z0-9_*?]*")


REF_KEYS = {"device_id": "device", "device": "device", "devices": "device",
            "area": "area", "area_id": "area", "areas": "area"}


# auto-entities filter keys: those we can turn into entities, and card options that select nothing
AUTO_KNOWN = {"entity_id", "domain", "integration", "area", "device", "type", "options", "sort"}


def scan_dashboard(text):
    """What a dashboard needs: literal entity ids, wildcard patterns (auto-entities & co.),
    and the devices/areas it refers to (area cards, device actions).

    Returns (ids, wildcards, devices, areas, integrations, dynamic). auto-entities filters on domain and
    integration are resolved; filters that depend on runtime values (state, attributes, name, label, regex, ...)
    are returned in `dynamic` so the add-on can warn instead of silently assuming they show nothing."""
    ids = set(ENTITY_RE.findall(text))
    wild = set(WILD_RE.findall(text))
    ids -= {re.split(r"[*?]", w)[0] for w in wild}              # "sensor.climate_*" also yields the fragment "sensor.climate_"
    refs = {"device": set(), "area": set()}
    integrations, dynamic = set(), set()
    try:
        data = json.loads(text)
    except ValueError:
        data = None

    def auto_entities(card):
        flt = card.get("filter") if isinstance(card.get("filter"), dict) else {}
        if flt.get("template"):
            dynamic.add("template")
        for rule in flt.get("include") or ():
            if not isinstance(rule, dict):
                continue
            if isinstance(rule.get("domain"), str) and ID_RE.match(rule["domain"]):
                wild.add(rule["domain"] + ".*")
            if isinstance(rule.get("integration"), str):
                integrations.add(rule["integration"])
            eid = rule.get("entity_id")
            if isinstance(eid, str) and eid.startswith("/"):
                dynamic.add("entity_id regex")
            dynamic.update(k for k in rule if k not in AUTO_KNOWN)

    def walk(x, key=None):
        if isinstance(x, dict):
            if x.get("type") == "custom:auto-entities":
                auto_entities(x)
            for k, v in x.items():
                walk(v, k)
        elif isinstance(x, list):
            for v in x:
                walk(v, key)
        elif isinstance(x, str) and key in REF_KEYS:
            refs[REF_KEYS[key]].add(x)
    walk(data)
    return ids, wild, refs["device"], refs["area"], integrations, dynamic


class Allow:
    """Decides which entity ids reach the panel.

    ALWAYS pass: entities on the selected dashboards (literal ids, dashboard wildcards such as
    `sensor.climate_living_*`, and entities of devices/areas the dashboards refer to), built-ins and
    --allow patterns. These win over the exclude file.
    mode "include": everything else is dropped.
    mode "exclude": everything else passes unless it matches an exclude pattern.
    """

    def __init__(self, dashboards, patterns, mode="exclude", excludes=(), exclude_files=(), config_dir=None):
        self.dashboards = list(dashboards)
        self.exclude_files = list(exclude_files)
        self.static_excl = list(excludes)
        self.config_dir = config_dir
        self.mode = mode
        self.rx = self._rx(list(BUILTIN_ALLOW) + list(patterns))
        self.mtimes, self.exact, self.excl_pats, self.excl = {}, {}, [], None
        self.wild, self.wild_rx = [], None
        self.dynamic = {}                     # dashboard file -> auto-entities filters that depend on runtime values
        self.reload(force=True)

    @staticmethod
    def _rx(pats):
        return re.compile("|".join(fnmatch.translate(p) for p in pats)) if pats else None

    def set_dashboards(self, paths):
        self.dashboards = list(paths)
        return self.reload(force=True)

    def reload(self, force=False):
        """Re-read the watched files now; True when the filter changed."""
        state = self.read(force)
        return self.commit(state) if state else False

    def read(self, force=False):
        """Read the dashboards, exclude files and registries. Safe to run in a worker thread: it only reads
        this object. Returns the new state, or None when no watched file changed (and force is False)."""
        watch = self.dashboards + self.exclude_files
        if self.config_dir:
            watch += [os.path.join(self.config_dir, ".storage", f) for f in REGISTRY_FILES]
        mt = {}
        for p in watch:
            try:
                mt[p] = os.path.getmtime(p)
            except OSError:
                pass
        if not force and mt == self.mtimes:
            return None
        exact, pats, wild, devs, areas, integ, dynamic = {}, list(self.static_excl), set(), set(), set(), set(), {}
        for path in mt:
            try:
                if path in self.exclude_files:
                    with open(path, encoding="utf-8") as fh:
                        pats += [x for x in map(parse_pattern_line, fh) if x]
                elif path in self.dashboards:
                    with open(path, encoding="utf-8") as fh:
                        ids, w, d, a, i, dyn = scan_dashboard(fh.read())
                    for e in ids:
                        exact.setdefault(e, f"listed on dashboard {os.path.basename(path)}")
                    wild |= w
                    devs |= d
                    areas |= a
                    integ |= i
                    if dyn:
                        dynamic[os.path.basename(path)] = sorted(dyn)
            except (OSError, UnicodeDecodeError) as exc:
                warn(f"cannot read {path}: {exc}")
        for e, why in registry_entities(self.config_dir, devs, areas, integ).items():
            exact.setdefault(e, why)
        wild = sorted(wild)
        return mt, exact, pats, self._rx(pats), wild, self._rx(wild), dynamic

    def commit(self, state):
        """Make a state from read() the active filter (on the event loop); True when the filter changed."""
        mt, exact, pats, excl, wild, wild_rx, self.dynamic = state
        changed = exact != self.exact or pats != self.excl_pats or wild != self.wild
        self.mtimes, self.exact, self.excl_pats, self.excl = mt, exact, pats, excl
        self.wild, self.wild_rx = wild, wild_rx
        return changed

    def protected(self, entity_id):
        return (entity_id in self.exact or (self.rx is not None and self.rx.match(entity_id) is not None)
                or (self.wild_rx is not None and self.wild_rx.match(entity_id) is not None))

    def __call__(self, entity_id):
        if self.protected(entity_id):
            return True
        if self.mode == "include":
            return False
        return self.excl is None or self.excl.match(entity_id) is None

    def explain(self, e):
        """(passes, reason) - why this entity id does or does not reach the panel."""
        if e in self.exact:
            return True, f"passes (always): {self.exact[e]}"
        if self.rx is not None and self.rx.match(e):
            return True, "passes (always): built-in or extra allowed pattern"
        for w in self.wild:
            if fnmatch.fnmatchcase(e, w):
                return True, f"passes (always): matches the wildcard {w} used on a selected dashboard"
        if self.mode == "include":
            return False, "blocked: include mode and not used on a selected dashboard"
        for pat in self.excl_pats:
            if fnmatch.fnmatchcase(e, pat):
                return False, f"blocked by exclude pattern {pat}"
        return True, "passes: not used on a dashboard, but not excluded either"

    def overlaps(self):
        """Exclude patterns that also match protected dashboard entities (those stay visible)."""
        out = []
        for pat in self.excl_pats:
            hit = sorted(e for e in self.exact if fnmatch.fnmatchcase(e, pat))
            if hit:
                out.append({"pattern": pat, "count": len(hit), "examples": hit[:4]})
        return out


def filter_event(ev, allow, counts=None):
    """Filter one subscribe_entities event ({a: added, c: changed, r: removed})."""
    out = {}
    if counts is not None:
        if isinstance(counts, collections.Counter):
            counts = [counts]
        for e in ev.get("c", ()):
            for c in counts:
                c[e] += 1
    if "a" in ev:
        a = {k: v for k, v in ev["a"].items() if allow(k)}
        if a:
            out["a"] = a
    if "c" in ev:
        c = {k: v for k, v in ev["c"].items() if allow(k)}
        if c:
            out["c"] = c
    if "r" in ev:
        r = [k for k in ev["r"] if allow(k)]
        if r:
            out["r"] = r
    return out


def group_wildcards(entities):
    """[(entity, count)] -> {wildcard: [n_entities, n_events]} using the first word of the name."""
    groups = collections.defaultdict(lambda: [0, 0])
    for e, n in entities:
        dom, _, name = e.partition(".")
        key = f"{dom}.{name.split('_')[0]}_*" if "_" in name else e
        groups[key][0] += 1
        groups[key][1] += n
    return groups
