"""Per-entity throttling of entity updates."""


def merge_diff(old, new):
    """Merge two subscribe_entities change diffs ({"+": added/changed, "-": removed}) of one entity."""
    if not old:
        return new
    plus = dict(old.get("+", {}))
    minus = {k: list(v) if isinstance(v, list) else v for k, v in old.get("-", {}).items()}
    for k, v in new.get("+", {}).items():
        if k == "a" and isinstance(v, dict) and isinstance(plus.get("a"), dict):
            plus["a"] = {**plus["a"], **v}
        else:
            plus[k] = v
    for k, v in new.get("-", {}).items():
        if isinstance(v, list):
            minus[k] = sorted(set(minus.get(k, [])) | set(v))
            if k == "a" and isinstance(plus.get("a"), dict):          # removed again after being set
                plus["a"] = {a: b for a, b in plus["a"].items() if a not in v}
        else:
            minus[k] = v
    if isinstance(plus.get("a"), dict) and isinstance(minus.get("a"), list):
        minus["a"] = [x for x in minus["a"] if x not in plus["a"]]
    minus = {k: v for k, v in minus.items() if v}
    out = {}
    if plus:
        out["+"] = plus
    if minus:
        out["-"] = minus
    return out


class Throttle:
    """Throttling state of one panel connection.

    An entity in the throttle list gets at most one update per interval. Updates that come too soon are held and
    merged (the latest value always wins) and sent by flush() once the interval has passed. The number of held
    entities is bounded by the throttle list, so a connection can never pile up more than one diff per entity.
    """

    def __init__(self):
        self.last, self.pend = {}, {}         # entity -> monotonic time of the last update sent / held diff
        self.held = self.merged = 0           # updates held back / held updates merged into an earlier one

    def apply(self, new, thr, now):
        """Throttle a filtered subscribe_entities event in place; returns it."""
        for e in new.get("a", ()):            # full state replaces whatever was held
            self.pend.pop(e, None)
            if e in thr:
                self.last[e] = now
        for e in new.get("r", ()):            # removed entity: drop what was held, start fresh if it comes back
            self.pend.pop(e, None)
            self.last.pop(e, None)
        c = new.get("c")
        if c:
            for e in [x for x in c if x in thr]:
                if now - self.last.get(e, -1e9) >= thr[e]:
                    if e in self.pend:
                        c[e] = merge_diff(self.pend.pop(e), c[e])
                    self.last[e] = now
                else:                         # too soon: hold, merge, send later
                    self.held += 1
                    if e in self.pend:
                        self.merged += 1
                    self.pend[e] = merge_diff(self.pend.get(e), c.pop(e))
            if not c:
                del new["c"]
        return new

    def flush(self, thr, now):
        """Held diffs whose interval has passed (or whose throttle was removed); they count as sent."""
        due = {}
        for e in list(self.pend):
            if e not in thr or now - self.last.get(e, 0) >= thr[e]:
                due[e] = self.pend.pop(e)
                self.last[e] = now
        return due
