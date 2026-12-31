"""Project-local, opt-in preference evidence, independent of quality annotations."""

from collections import Counter

ROLES = ("photographer", "lead", "client", "delivery")


def status(state):
    return {
        "enabled": state.get("collectTaste", False),
        "role": state.get("tasteRole", ROLES[0]),
        "events": len(state.get("tasteLog", [])),
        "hasRules": bool(
            state.get("tasteRules")
            or state.get("tasteAsked")
            or state.get("tasteVersions")
            or state.get("tasteSources")
            or state.get("tasteQuiet")
        ),
    }


def configure(state, request):
    if request["action"] == "forgetTaste":
        if request.get("confirm") is not True:
            raise ValueError("请明确确认清除本项目偏好")
        for key in (
            "tasteLog",
            "tasteRole",
            "collectTaste",
            "tasteRules",
            "tasteAsked",
            "tasteQuiet",
            "tasteVersions",
            "tasteSources",
        ):
            state.pop(key, None)
        for frame in state["history"]:
            frame.pop("_taste", None)
        return
    role = request.get("role")
    if type(request.get("enabled")) is not bool or role not in ROLES:
        raise ValueError("请选择记录状态和意见来源")
    state.update(collectTaste=request["enabled"], tasteRole=role)


def record(state, request, before):
    """Record only an explicit interaction. Index is immutable within this inventory."""
    action = request["action"]
    if action not in ("manual", "pair", "tasteTrial"):
        return
    if not state.get("collectTaste") or request.get("origin") != "human":
        if action == "tasteTrial":
            raise ValueError("请先开启本项目偏好记录")
        return
    indices = list(dict.fromkeys(request["indices"]))
    shown = request.get("shown", [])
    if not isinstance(shown, list) or any(type(i) is not int for i in shown):
        raise ValueError("推荐展示记录无效")
    if not set(shown).issubset(indices) or (shown and not before["applied"]):
        raise ValueError("推荐展示与当前操作不符")
    event = {
        "origin": "human",
        "seq": state["revision"] + 1,
        "role": state["tasteRole"],
        "scene": state["settings"]["scene"],
        "action": action,
        "indices": indices,
        "shown": sorted(set(shown)),
        "choice": request["value"],
    }
    if action in ("pair", "tasteTrial") and request["value"] == "preferred":
        event["winner"] = request["winner"]
    state.setdefault("tasteLog", []).append(event)
    before["_taste"] = event["seq"]


def undo(state, frame):
    seq = frame.pop("_taste", None)
    if seq is not None:
        state["tasteLog"].append({"seq": state["revision"] + 1, "undo": seq})


def replay(events):
    """Last explicit decision per role. Relative judgments never imply an absolute reject."""
    return _replay(events)[0]


def _replay(events, trace_role=None):
    # Only the history viewer needs attribution. Track the last effective
    # decision for each frame across the full log, not just the visible page.
    owners = {}
    # Legacy opt-in logs predate the origin key. Only user gestures were recorded there.
    events = [e for e in events if e.get("origin", "human") == "human"]
    revoked = {event["undo"] for event in events if "undo" in event}
    result = {role: {"decisions": {}, "comparisons": []} for role in ROLES}
    for event in events:
        if "undo" in event or event["seq"] in revoked or event.get("intent") == "technical":
            continue
        role = result[event["role"]]
        choice = event["choice"]
        if choice == "preferred":
            role["comparisons"].append(
                {"indices": event["indices"], "winner": event["winner"], "seq": event["seq"]}
            )
            continue
        if choice == "different":
            continue
        for index in event["indices"]:
            key = str(index)
            if choice in ("maybe", None):
                role["decisions"].pop(key, None)
                if event["role"] == trace_role:
                    owners.pop(key, None)
            else:
                role["decisions"][key] = {"both": "keep", "neither": "cull"}.get(choice, choice)
                if event["role"] == trace_role:
                    owners[key] = event["seq"]
    return result, Counter(owners.values())


def _effect(event, revoked, count):
    if event["seq"] in revoked:
        return "undone"
    if event.get("intent") == "technical":
        return "technical"
    if event["choice"] == "preferred":
        return "comparison"
    if event["choice"] == "different":
        return "different"
    if event["choice"] in (None, "maybe"):
        return "cleared"
    if not count:
        return "superseded"
    return "active" if count == len(event["indices"]) else "partial"


def prompted(state):
    """Suppression only. Even an unanswered or revoked prompt should not be repeated."""
    role = state.get("tasteRole", ROLES[0])
    groups = list(state.get("tasteAsked", {}).get(role, []))
    for event in state.get("tasteLog", []):
        if (
            event.get("role") == role
            and event.get("origin", "human") == "human"
            and event.get("action") in ("pair", "tasteTrial")
        ):
            groups.append(event["indices"])
    return groups


def report(state):
    events = state.get("tasteLog", [])
    return {
        "schema": 1,
        "project": state["id"],
        "revision": state["revision"],
        "events": events,
        "roles": replay(events),
    }


def review(state, request):
    """A bounded, read-only view. Inspecting another role never switches the recorder."""
    role = request.get("role")
    page = request.get("page", 0)
    if role not in ROLES or type(page) is not int or page < 0:
        raise ValueError("请选择有效的意见来源和页码")
    events = [e for e in state.get("tasteLog", []) if e.get("origin", "human") == "human"]
    revoked = {e["undo"] for e in events if "undo" in e}
    rows = [e for e in reversed(events) if "undo" not in e and e["role"] == role]
    size = 5
    pages = max(1, (len(rows) + size - 1) // size)
    if page >= pages:
        raise ValueError("记录已变化，请返回第一页")
    by_role, current = _replay(events, role)
    result = by_role[role]
    decisions = list(result["decisions"].values())
    items = []
    for event in rows[page * size : (page + 1) * size]:
        indices = event["indices"]
        items.append(
            {
                **({"intent": event["intent"]} if "intent" in event else {}),
                "seq": event["seq"],
                "choice": event["choice"],
                "action": event.get("action", "manual"),
                "indices": indices[:4],
                "size": len(indices),
                "winner": event.get("winner"),
                "shown": len(event.get("shown", [])),
                "undone": event["seq"] in revoked,
                "effect": _effect(event, revoked, current[event["seq"]]),
                "current": current[event["seq"]],
            }
        )
    return {
        "project": state["id"],
        "revision": state["revision"],
        "role": role,
        "page": page,
        "pages": pages,
        "total": len(rows),
        "keep": decisions.count("keep"),
        "cull": decisions.count("cull"),
        "comparisons": len(result["comparisons"]),
        "undone": sum(e["seq"] in revoked for e in rows),
        "shown": sum(
            len(e.get("shown", []))
            for e in rows
            if e["seq"] not in revoked and e.get("intent") != "technical"
        ),
        "items": items,
    }
