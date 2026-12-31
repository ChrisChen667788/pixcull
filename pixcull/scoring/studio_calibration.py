"""Per-project calibration with explicit positive AND negative labels, held out by shoot."""

import math
from collections import defaultdict

from pixcull.scoring.studio import LEVELS


def balanced(rows, threshold, below):
    truth = [0, 0]
    hit = [0, 0]
    for x, y, _ in rows:
        truth[y] += 1
        hit[y] += int((x < threshold if below else x >= threshold) == y)
    return sum(h / n for h, n in zip(hit, truth, strict=True)) / 2 if all(truth) else None


def _fit(examples, candidates, default, below):
    return max(candidates, key=lambda v: (balanced(examples, v, below) or 0, -abs(v - default)))


def propose(samples):
    result = {}
    for key, defaults in LEVELS.items():
        rows = samples.get(key, [])
        shoots = sorted({r[2] for r in rows})
        summary = {
            "n": len(rows),
            "positive": sum(r[1] for r in rows),
            "shoots": len(shoots),
            "levels": list(defaults),
            "adopted": False,
        }
        result[key] = summary
        if min(summary["positive"], len(rows) - summary["positive"]) < 10 or len(shoots) < 3:
            continue
        below = key == "blur"
        candidates = [defaults[1] * i / 20 for i in range(10, 31)]

        gains = []
        for shoot in shoots:
            train = [r for r in rows if r[2] != shoot]
            test = [r for r in rows if r[2] == shoot]
            base = balanced(test, defaults[1], below)
            if base is None or balanced(train, defaults[1], below) is None:
                continue
            gains.append(balanced(test, _fit(train, candidates, defaults[1], below), below) - base)
        summary["holdouts"] = len(gains)
        summary["fold_gains"] = gains
        summary["unverified"] = len(shoots) - len(gains)
        if len(gains) < 3 or len(gains) != len(shoots):
            continue
        summary["balanced_gain"] = sum(gains) / len(gains)
        optimal = _fit(rows, candidates, defaults[1], below)
        if min(gains) >= 0 and summary["balanced_gain"] >= 0.02 and optimal != defaults[1]:
            bound = 1 if key == "eyes" else 100 if key != "blur" else math.inf
            values = [round(min(bound, v * optimal / defaults[1]), 5) for v in defaults]
            if len(set(values)) == 3:
                summary.update(levels=values, adopted=True)
    return result


def evidence(rows, labels):
    samples = defaultdict(list)
    for index, checks in labels.items():
        row = rows[int(index)]
        m = row.get("metrics", {})
        for key, item in checks.items():
            value = m.get(key)
            if key in ("eyes", "blur"):
                i = item["person"]
                if i is None or not m.get("people") or i >= len(m["people"]):
                    continue
                value = m["people"][i].get("blink" if key == "eyes" else "sharpness")
            if type(value) in (int, float) and math.isfinite(value):
                samples[key].append((value, item["risk"], item["shoot"]))
    return propose(samples)


def batch(rows, source, labels, packet=None):
    """Exchange explicit decisions, bound to the measured file and face index."""
    import copy

    from pixcull.studio_proof import digest, token

    pending = copy.deepcopy(labels)
    templates = []
    if packet is None:
        keys = range(len(rows))
    else:
        if not isinstance(packet, list) or not packet or len(packet) > len(rows):
            raise ValueError("标注批次无效")
        keys = [entry["index"] for entry in packet]
        if any(type(i) is not int or not 0 <= i < len(rows) for i in keys) or len(set(keys)) != len(
            keys
        ):
            raise ValueError("标注索引重复或超出范围")
    for pos, i in enumerate(keys):
        row = rows[i]
        metrics = row.get("metrics", {})
        faces = metrics.get("people", [])
        identity = token(row["name"], digest(source(i)), [p.get("box") for p in faces])
        if packet is None:
            templates.append(
                {
                    "index": i,
                    "name": row["name"],
                    "identity": identity,
                    "faces": len(faces),
                    "decisions": {
                        k: labels.get(str(i), {}).get(
                            k, {"shoot": "", "person": None, "risk": None}
                        )
                        for k in LEVELS
                    },
                }
            )
            continue
        entry = packet[pos]
        if entry.get("identity") != identity or entry.get("name") != row["name"]:
            raise ValueError("原片或人脸定位改变，请重新导出标注模板")
        for k, mark in entry["decisions"].items():
            risk, shoot, person = mark["risk"], mark["shoot"], mark["person"]
            if risk is None:
                continue
            if (
                k not in LEVELS
                or type(risk) is not bool
                or not isinstance(shoot, str)
                or not 1 <= len(shoot.strip()) <= 64
                or (
                    k in ("eyes", "blur")
                    and (type(person) is not int or not 0 <= person < len(faces))
                )
            ):
                raise ValueError("请检查风险、场次和人脸序号")
            prior = pending.setdefault(str(i), {})
            value = {
                "risk": risk,
                "shoot": shoot.strip(),
                "person": person if k in ("eyes", "blur") else None,
            }
            if k in prior and prior[k] != value:
                raise ValueError("已有标注冲突，请先在照片上复核并清除该项")
            prior[k] = value
    return {"samples": templates} if packet is None else pending
