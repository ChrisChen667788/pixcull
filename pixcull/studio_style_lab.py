"""Personal rule snapshots. No project paths, faces or team choices are portable."""

from datetime import datetime

from pixcull import studio_taste as taste
from pixcull.studio_preference import replay
from pixcull.studio_proof import token

_SCHEMA = "pixcull.personal.weights.1"
_DEFAULT = {"cap": 3, "from": 0, "until": 0, "quiet": False}


def can_ask(s, at=None):
    rules = s.get("tasteQuiet", _DEFAULT)
    start, end = rules["from"], rules["until"]
    local = at or datetime.now()
    now = local.hour * 60 + local.minute
    silent = start <= now < end if start <= end else now >= start or now < end
    return 0 if silent or rules["quiet"] else rules["cap"]


def factors(rows, members, ranked, weights):
    """Same common-feature set and multiplier as studio_taste.order."""
    a, b = ranked[:2]
    if any(rows[i].get("manual") or rows[i].get("score") is None for i in (a, b)):
        return []
    evidence = {i: taste.evidence(rows[i]) for i in members}
    common = set.intersection(*(set(x) for x in evidence.values()))
    impacts = []
    for key in sorted(common):
        left, right = evidence[a][key], evidence[b][key]
        score = (left - right) * weights.get(key, 0) * 0.04
        if abs(score) > 1e-8:
            impacts.append({"field": key, "values": [left, right], "effect": score})
    return sorted(impacts, key=lambda x: -abs(x["effect"]))[:3]


def _personal(s):
    if s.get("tasteRole", "photographer") != "photographer":
        raise ValueError("请切换到摄影师来源。个人档案不读取团队意见。")


def _weights(s, key):
    if key == "base":
        return taste.DEFAULTS.copy()
    if not isinstance(key, str) or key not in s.get("tasteVersions", {}):
        raise ValueError("个人版本有变，请重新读取")
    return taste.normalize(s["tasteVersions"][key])


def read(s):
    _personal(s)
    return {
        "versions": list(s.get("tasteVersions", {})),
        "sources": [
            {"id": key, "groups": len(doc["groups"]), "scene": doc["scene"]}
            for key, doc in s.get("tasteSources", {}).items()
        ],
        "quiet": s.get("tasteQuiet", _DEFAULT),
        "scene": s["settings"]["scene"],
    }


def _scope(s):
    scene = s["settings"]["scene"]
    return [
        e
        for e in s.get("tasteLog", [])
        if "undo" in e or (e.get("role") == "photographer" and e.get("scene") == scene)
    ]


def compare(s, rows, indices, req, *, score_subset=None):
    _personal(s)
    base = _weights(s, req.get("base"))
    trial = _weights(s, req.get("trial"))
    if len(indices) < 2 or len(indices) > 60:
        raise ValueError("请选择同组 2–60 张照片")
    left = taste.order(rows, indices, base)[1]
    right = taste.order(rows, indices, trial)[1]
    votes = replay(_scope(s))["photographer"]["comparisons"]
    checked = []
    seen = set()
    for v in reversed(votes):
        ids = sorted(v["indices"])
        if seen.intersection(ids):
            continue
        if score_subset:
            missing = set(ids).difference(rows)
            if len(rows) + len(missing) > 2048:
                break
            if missing:
                rows.update(score_subset(missing))
        if any(
            i < 0
            or (i not in rows if isinstance(rows, dict) else i >= len(rows))
            or rows[i].get("score") is None
            for i in ids
        ):
            continue
        seen.update(ids)
        # Historic verdicts must not reveal the winning photo to the ranker.
        samples = [{**rows[i], "manual": None} for i in ids]
        checked.append(
            [
                ids[taste.order(samples, list(range(len(ids))), weights)[1][0]] == v["winner"]
                for weights in (base, trial)
            ]
        )
        if len(checked) >= 3:
            break
    return {
        "base": left,
        "trial": right,
        "factors": factors(rows, indices, right, trial),
        "recent": len(checked),
        "wins": [sum(r[i] for r in checked) for i in (0, 1)],
    }


def export(s, req):
    _personal(s)
    return {"schema": _SCHEMA, "weights": _weights(s, req.get("version"))}


def change(s, req):
    _personal(s)
    if req.get("confirm") is not True:
        raise ValueError("请确认本次个人偏好操作")
    op = req.get("mode")
    if op in ("migrate", "removeSource"):
        from pixcull.studio_style_history import change_source

        change_source(s, req)
    elif op == "quiet":
        settings = req.get("settings")
        if (
            not isinstance(settings, dict)
            or set(settings) != set(_DEFAULT)
            or type(settings["quiet"]) is not bool
            or type(settings["cap"]) is not int
            or not 1 <= settings["cap"] <= 3
            or any(
                type(settings[k]) is not int or not 0 <= settings[k] < 1440
                for k in ("from", "until")
            )
        ):
            raise ValueError("请选择每轮 1–3 组和有效静默时段")
        s["tasteQuiet"] = settings
    elif op in ("save", "import"):
        packet = req.get("packet")
        if (
            not isinstance(packet, dict)
            or set(packet) != {"schema", "weights"}
            or packet["schema"] != _SCHEMA
        ):
            raise ValueError("只接受个人规则文件，不能包含团队记录或照片")
        weights = taste.normalize(packet["weights"])
        version = token(_SCHEMA, weights)[:12]
        versions = s.setdefault("tasteVersions", {})
        if version not in versions and len(versions) >= 24:
            raise ValueError("已保存 24 个版本，请先移除旧规则")
        versions[version] = weights
    elif op == "remove":
        version = req.get("version")
        _weights(s, version)
        if version == "base":
            raise ValueError("基础排序不可移除")
        del s["tasteVersions"][version]
    elif op in ("technical", "composition", "forget"):
        seq = req.get("seq")
        events = s.get("tasteLog", [])
        hit = next(
            (
                e
                for e in events
                if e.get("seq") == seq
                and e.get("role") == "photographer"
                and e.get("origin", "human") == "human"
                and "undo" not in e
            ),
            None,
        )
        if type(seq) is not int or hit is None:
            raise ValueError("请选择个人记录")
        if op == "forget":
            s["tasteLog"] = [e for e in events if seq not in (e.get("seq"), e.get("undo"))]
            for frame in s.get("history", []):
                if frame.get("_taste") == seq:
                    frame.pop("_taste")
        else:
            hit["intent"] = op
    else:
        raise ValueError("请选择个人偏好操作")


def session(s, req, indices, score_subset, checkpoint):
    """Read personal comparisons only on demand. Never scan other local projects."""
    _personal(s)
    if req["action"] == "tasteReplay":
        if not 2 <= len(indices) <= 60:
            raise ValueError("请选择同组 2–60 张照片")
        return compare(s, score_subset(set(indices)), indices, req, score_subset=score_subset)

    from pixcull import studio_style_history as history

    if req.get("mode") == "export":
        votes = replay(_scope(s))["photographer"]["comparisons"]
        return history.snapshot(s, votes, score_subset, checkpoint)
    if req.get("mode") != "inspect" or (indices and not 2 <= len(indices) <= 60):
        raise ValueError("请选择历史来源，试排时选择同组 2–60 张照片")
    base = _weights(s, req.get("base"))
    trial = _weights(s, req.get("trial"))
    return history.inspect(s, req, indices, score_subset, checkpoint, base, trial)
