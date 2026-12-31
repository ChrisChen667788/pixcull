"""Portable, per-shoot comparisons. Files contain neither photo identities nor team records."""

import json
import math
import re

from pixcull import studio_taste as taste
from pixcull.studio_proof import token

_SCHEMA = "pixcull.personal.history.1"
_LIMIT = 512 * 1024
_INVALID = "历史文件格式不符。请使用本机导出的个人比片副本。"


def _source(state):
    return token(_SCHEMA, state["id"], state["settings"]["scene"])[:24]


def _point(row):
    score = row.get("score")
    if score is None or not math.isfinite(score):
        return None
    features = taste.evidence(row)
    # detail is saturated by the ranker above exp(8) - 1. No face geometry is portable.
    if "detail" in features:
        features["detail"] = min(3000, max(0, row["metrics"]["detail"]))
    return [score, *(features.get(key) for key in taste.AXES)]


def snapshot(state, votes, score_subset, checkpoint):
    if not votes:
        raise ValueError("本题材还没有可迁移的个人比片。请先记录明确的组内首选")
    if len(votes) > 512 or any(not 2 <= len(v["indices"]) <= 60 for v in votes):
        raise ValueError("每份副本最多 512 组，每组 2–60 张。未导出不完整副本")
    needed = {i for v in votes for i in v["indices"]}
    measured = score_subset(needed)
    points = {i: _point(row) for i, row in measured.items()}
    usable = [v for v in votes if all(points[i] is not None for i in v["indices"])]
    if not usable:
        raise ValueError("没有评分完整的比片。请先完成本项目的检测")
    keys = sorted({i for v in usable for i in v["indices"]})
    mapped = {i: j for j, i in enumerate(keys)}
    checkpoint()
    packet = {
        "schema": _SCHEMA,
        "scene": state["settings"]["scene"],
        "source": _source(state),
        "points": [points[i] for i in keys],
        "groups": [[mapped[v["winner"]], *sorted(mapped[i] for i in v["indices"])] for v in usable],
    }
    _validate(state, packet, exporting=True)
    return {"packet": packet, "skipped": len(votes) - len(usable)}


def _validate(state, doc, *, exporting=False):
    if (
        not isinstance(doc, dict)
        or set(doc) != {"schema", "scene", "source", "points", "groups"}
        or doc["schema"] != _SCHEMA
        or not isinstance(doc["source"], str)
        or not re.fullmatch("[a-f0-9]{24}", doc["source"])
    ):
        raise ValueError(_INVALID)
    if doc["scene"] != state["settings"]["scene"]:
        raise ValueError("这份比片与当前题材不同。请在相同题材的项目回放")
    if not exporting and doc["source"] == _source(state):
        raise ValueError("这是本项目的副本，请在另一项目中回放")
    points, groups = doc["points"], doc["groups"]
    if (
        not isinstance(points, list)
        or not 2 <= len(points) <= 2048
        or not isinstance(groups, list)
        or not 1 <= len(groups) <= 512
    ):
        raise ValueError(_INVALID)
    for point in points:
        if not isinstance(point, list) or len(point) != 5 or point[0] is None:
            raise ValueError(_INVALID)
        for value, upper in zip(point, (2, 3000, 1, 1, 1), strict=True):
            if value is not None and (type(value) not in (int, float) or not 0 <= value <= upper):
                raise ValueError(_INVALID)
    used = set()
    for group in groups:
        if (
            not isinstance(group, list)
            or not 3 <= len(group) <= 61
            or any(type(i) is not int or not 0 <= i < len(points) for i in group)
            or group[0] not in group[1:]
            or group[1:] != sorted(set(group[1:]))
        ):
            raise ValueError(_INVALID)
        used.update(group[1:])
    if len(used) != len(points) or len(json.dumps(doc, indent=2)) > _LIMIT:
        raise ValueError(_INVALID)


def _unique(entries):
    if len(dict(entries)) != len(entries):
        raise ValueError(_INVALID)
    return dict(entries)


def _read(state, raw):
    if not isinstance(raw, str) or len(raw.encode("utf-8")) > _LIMIT:
        raise ValueError("请选择 512 KiB 以内的个人比片副本")
    try:
        doc = json.loads(raw, object_pairs_hook=_unique)
    except (ValueError, RecursionError) as exc:
        raise ValueError(_INVALID) from exc
    _validate(state, doc)
    return doc


def change_source(state, req):
    book = state.get("tasteSources", {})
    key = req.get("source")
    if req["mode"] == "removeSource":
        if not isinstance(key, str) or key not in book:
            raise ValueError("来源已变化，请重新读取")
        del book[key]
        if not book:
            state.pop("tasteSources")
        return
    doc = _read(state, req.get("snapshot"))
    if req.get("review") != token(doc, state["id"], state["revision"]) or key != doc["source"]:
        raise ValueError("副本或项目已变化，请先重新回放")
    if key in book:
        raise ValueError("此来源已保存。如需更新，请先移除旧副本")
    if len(book) >= 8:
        raise ValueError("本项目最多保存 8 个来源，请先移除旧副本")
    state.setdefault("tasteSources", {})[key] = doc


def _windows(rows, votes, base, trial):
    """Most recent three independent comparisons, with earlier independent controls."""
    windows = []
    reserved = set()
    for number in range(len(votes) - 1, -1, -1):
        ids = votes[number]["indices"]
        if not reserved.isdisjoint(ids):
            continue
        reserved.update(ids)
        winner = votes[number]["winner"]
        wins = [taste.order(rows, ids, w)[1][0] == winner for w in (base, trial)]
        windows.append((number + 1, wins))
        if len(windows) == 6:
            break

    def counts(samples):
        return {
            "positions": [n for n, _ in reversed(samples)],
            "hits": [sum(w[i] for _, w in samples) for i in (0, 1)],
            "regressions": sum(w[0] and not w[1] for _, w in samples),
        }

    return {"earlier": counts(windows[3:]), "latest": counts(windows[:3])}


def inspect(state, req, indices, score_subset, checkpoint, base, trial):
    if "snapshot" in req:
        if "source" in req:
            raise ValueError("每次只能选择一份副本")
        doc = _read(state, req["snapshot"])
    else:
        key = req.get("source")
        if not isinstance(key, str) or key not in state.get("tasteSources", {}):
            raise ValueError("来源已变化，请重新选择历史文件")
        doc = state["tasteSources"][key]
        _validate(state, doc)
        if key != doc["source"]:
            raise ValueError(_INVALID)
    rows = []
    for score, detail, frontal, laugh, area in doc["points"]:
        face = {"frontal": frontal, "laugh": laugh, "area": area}
        rows.append({"score": score, "metrics": {"detail": detail, "people": [face]}})
    votes = [{"indices": ids, "winner": winner} for winner, *ids in doc["groups"]]
    model = taste.learn(rows, votes, set(range(len(rows))), baseline=trial, checkpoint=checkpoint)
    result = {
        "source": doc["source"],
        "groups": len(votes),
        "photos": len(rows),
        "saved": doc["source"] in state.get("tasteSources", {}),
        "review": token(doc, state["id"], state["revision"]),
        "model": model,
        **_windows(rows, votes, base, trial),
    }
    if indices:
        local = score_subset(set(indices))
        if any(r.get("score") is None for r in local.values()):
            raise ValueError("所选照片评分不完整。请先完成检测，或只回放历史")
        weights = {k: trial[k] + model["weights"][k] for k in taste.AXES}
        result["before"] = taste.order(local, indices, trial)[1]
        result["after"] = taste.order(local, indices, weights)[1]
    return result
