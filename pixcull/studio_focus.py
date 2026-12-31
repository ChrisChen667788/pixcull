"""Conservative focus sweeps. EXIF SubjectDistance and focal length are different signals."""

from statistics import median


def _distance(row):
    # EXIF reserves zero for unknown and 0xffffffff for infinity.
    value = row.get("focus")
    return value if value is not None and 0 < value < 0xFFFFFFFF else None


def _boundary(a, b, gap):
    for k in ("camera", "model", "zone", "focal"):
        if a.get(k) != b.get(k):
            return k
    t1, t2 = a.get("local"), b.get("local")
    if t1 is not None and t2 is not None:
        if t2 < t1:
            return "rewind"
        if t2 - t1 > gap:
            return "gap"
    return None


def _classify(rows, reason):
    ids = [r["i"] for r in rows]
    distances = [_distance(r) for r in rows]
    reliable = all(
        r.get("camera") and r.get("local") is not None and (r.get("focal") or 0) > 0 for r in rows
    )
    ev = [r["ev"] for r in rows if r.get("ev") is not None]
    changing = bool(ev and max(ev) - min(ev) >= 0.24)
    complete = len(ev) == len(rows)
    direction = 0
    gaps = []
    kind = "unknown"
    if len(rows) == 1:
        kind = "single"
    elif None not in distances:
        delta = [b - a for a, b in zip(distances, distances[1:], strict=False)]
        steps = [abs(v) for v in delta if v]
        if not steps:
            kind = "exposure" if changing else ("burst" if complete else "unknown")
        elif changing:
            kind = "mixed"
        elif len(steps) >= 2:
            direction = 1 if distances[-1] > distances[0] else -1
            kind = "focus"
            # Sparse or nonuniform metadata is not a calibrated rail. Require
            # at least three other consistent intervals to flag a candidate.
            if len(steps) >= 4:
                typical = median(steps)
                if sum(0.8 * typical <= v <= 1.2 * typical for v in steps) >= max(
                    3, 0.7 * len(steps)
                ):
                    gaps = [
                        [ids[k], ids[k + 1]] for k, v in enumerate(delta) if abs(v) > 1.7 * typical
                    ]
    elif changing:
        kind = "exposure" if len({v for v in distances if v is not None}) <= 1 else "mixed"
    return {
        "indices": ids,
        "boundary": reason,
        "kind": kind,
        "direction": direction,
        "unverified": not reliable or not complete or None in distances,
        "gaps": gaps,
    }


def sweeps(rows, gap, split):
    """Do not reorder the photographer's sequence or share the turn frame across sweeps."""
    output, current = [], []
    trend = 0
    reason = "start"
    for row in rows:
        if current:
            last = current[-1]
            why = "split" if row["i"] in split else _boundary(last, row, gap)
            a, b = _distance(last), _distance(row)
            direction = 0 if a is None or b is None else (b > a) - (b < a)
            if not why and direction and trend and direction != trend:
                why = "restart" if b == _distance(current[0]) else "reverse"
            if why:
                output.append(_classify(current, reason))
                current, trend, reason = [], 0, why
            else:
                trend = direction or trend
        current.append(row)
    if current:
        output.append(_classify(current, reason))
    return output


def coverage(group, records, excluded=()):
    """Report possible reshoot locations, without inferring missing distances or lens steps."""
    ids = group["indices"]
    active = [i for i in ids if i not in excluded]
    values = {}
    for i in ids:
        r = records[i]
        v = (r.get("sample") or {}).get("sharp")
        # A clipped sample or an unregistered point cannot support a comparison.
        if r.get("mapping") and v and not r["sample"].get("partial"):
            values[i] = v
    use = [i for i in active if i in values]
    ranked = sorted(use, key=values.get, reverse=True)
    out = {
        "state": "unknown",
        "best": None,
        "gaps": [],
        "retained": active,
        "comparable": len(use),
        "loss": None,
        "confidence": "unknown",
    }
    if group["kind"] != "focus" or len(use) < 3 or len(use) != len(active):
        return out
    maximum = values[ranked[0]]
    out["loss"] = round(100 * (1 - maximum / max(values.values())), 1)
    if maximum < values[ranked[-1]] * 1.15:
        return out
    winners = [i for i in use if values[i] >= 0.93 * maximum]
    out["best"] = ranked[0]
    out["confidence"] = "limited" if group["unverified"] or len(winners) > 1 else "relative"

    def mark(kind, left, right):
        out["gaps"].append({"kind": kind, "refs": [i for i in (left, right) if i is not None]})

    # A gap belongs to an interval of the original sweep. Dropping either
    # neighbor must not silently turn missing evidence into a covered region.
    index = {i: n for n, i in enumerate(ids)}
    original = max(values.values())
    steps = [
        (index[a], index[b])
        for a, b in group["gaps"]
        if a in winners or b in winners or max(values.get(a, 0), values.get(b, 0)) >= 0.93 * original
    ]

    def has_step(left, right):
        return any(left <= a and b <= right for a, b in steps)

    def lost(start, end):
        return any(values.get(i, 0) > maximum * 1.08 for i in ids[start:end])

    first, last = index[active[0]], index[active[-1]]
    if active[0] in winners or lost(0, first) or has_step(0, first):
        mark("start", None, active[0])
    if active[-1] in winners or lost(last + 1, len(ids)) or has_step(last, len(ids) - 1):
        mark("end", active[-1], None)
    for a, b in zip(active, active[1:], strict=False):
        if lost(index[a] + 1, index[b]):
            mark("excluded", a, b)
        elif has_step(index[a], index[b]):
            mark("step", a, b)
    out["state"] = "check" if out["gaps"] else "interior"
    return out
