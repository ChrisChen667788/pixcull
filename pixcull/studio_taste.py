"""Local style controls and transparent, reversible within-group ranking previews."""

import hashlib
import json
import math
import sqlite3
import uuid
from contextlib import closing
from itertools import combinations

from pixcull.studio_preference import prompted, replay

AXES = ("detail", "frontal", "laugh", "area")
LOCAL = ("group", "project")
SHARED = ("purpose", "personal", "team")
DEFAULTS = dict.fromkeys(AXES, 0)


def _measurement(value):
    # JSON measurements may be absent or invalid after a failed detector run.
    if type(value) not in (int, float) or value < 0:
        return None
    try:
        return float(value) if math.isfinite(value) else None
    except OverflowError:
        return None


def evidence(row):
    metrics = row.get("metrics")
    if not isinstance(metrics, dict) or metrics.get("error"):
        return {}
    features = {}
    detail = _measurement(metrics.get("detail"))
    if detail is not None:
        features["detail"] = min(1.0, math.log1p(detail) / 8)

    people = metrics.get("people")
    if not isinstance(people, list) or not people:
        return features
    i = row.get("subject")
    if i is None:
        face = max(
            (p for p in people if isinstance(p, dict)),
            key=lambda p: _measurement(p.get("area")) or 0,
            default={},
        )
    elif type(i) is int and 0 <= i < len(people) and isinstance(people[i], dict):
        face = people[i]
    else:
        # An explicit subject disappeared. Another person's expression is not evidence.
        return features
    for key in ("frontal", "laugh", "area"):
        raw = face.get(key)
        value = float(raw) if type(raw) is bool and key != "area" else _measurement(raw)
        if value is not None:
            features[key] = min(1.0, value)
    return features


def _copy_map(view, checkpoint):
    """Keep identity independent of gallery filtering and stack display order."""
    copies = {}
    for group in view.get("groups", []):
        if group["kind"] == "duplicate" and group["indices"]:
            ids = group["indices"]
            copies.update(dict.fromkeys(ids, ids[0]))
    # A manually split stack may no longer be present in the visible groups.
    # Only a known content digest establishes identity, never a similarity hash.
    seen = {}
    for i, row in enumerate(view["rows"]):
        if checkpoint and i % 1024 == 0:
            checkpoint()
        sig = row.get("signature") or (row.get("metrics") or {}).get("signature") or {}
        digest = sig.get("digest")
        if isinstance(digest, str) and digest:
            owner = seen.setdefault(digest, copies.get(i, i))
            if i != owner:
                copies[i] = owner
    return copies


def _split(votes, copies):
    """One trial gets one vote. Reserve its entire exposure set, including copies."""
    trials = {}
    for pos, delta, ids, winner in votes.values():
        if pos not in trials:
            trials[pos] = ([], ids, winner)
        trials[pos][0].append(delta)
    independent, reserved = [], set()
    # Most recent independent trials have priority. Never reuse a losing frame
    # in another trial, or turn one N-way choice into N-1 validation results.
    for pos in reversed(trials):
        deltas, ids, winner = trials[pos]
        identities = {copies.get(i, i) for i in ids}
        if reserved.isdisjoint(identities):
            reserved.update(identities)
            mean = {k: sum(d.get(k, 0) for d in deltas) / len(deltas) for k in AXES}
            independent.append((pos, mean, ids, winner))
    return [v[1] for v in independent[3:]], independent[:3]


def _validate(rows, check, weights, candidate):
    """Compare actual rankers, without letting the manual lock reveal the winner."""
    combined = {k: weights[k] + candidate[k] for k in AXES}
    base = proposed = losses = 0
    for _, _, ids, winner in check:
        # Use the same, stable photo order for ties in both runs.
        group = sorted(ids)
        if not all(
            isinstance(rows[i].get("score"), (int, float)) and math.isfinite(rows[i]["score"])
            for i in group
        ):
            return "unscored", None
        sample = {i: {**rows[i], "manual": None} for i in group}
        before = order(sample, group, weights)[1][0] == winner
        after = order(sample, group, combined)[1][0] == winner
        base += before
        proposed += after
        losses += before and not after
    stats = {
        "checked": len(check),
        "baseWins": base,
        "candidateWins": proposed,
        "regressions": losses,
    }
    if losses:
        return "regression", stats
    if proposed <= base:
        return "noGain", stats
    return "candidate", stats


def learn(rows, comparisons, allowed, *, baseline=None, checkpoint=None, copies=None):
    """A pair votes once. In the interactive preview require gains over the user's own rules."""
    copies = copies or {}
    votes = {}
    for pos, event in enumerate(comparisons):
        if checkpoint and pos % 64 == 0:
            checkpoint()
        ids = event["indices"]
        winner = event["winner"]
        if winner not in ids or len(set(ids)) < 2 or not allowed.issuperset(ids):
            continue
        # Comparing two renditions of one file is not independent feedback.
        # Retain the actual indices for scoring and the photographer's undo log.
        if len({copies.get(i, i) for i in ids}) != len(ids):
            continue
        a = evidence(rows[winner])
        for other in ids:
            if other == winner:
                continue
            b = evidence(rows[other])
            delta = {k: a[k] - b[k] for k in a.keys() & b.keys()}
            if any(abs(x) > 0.001 for x in delta.values()):
                pair = tuple(sorted((copies.get(winner, winner), copies.get(other, other))))
                votes.pop(pair, None)
                votes[pair] = (pos, delta, ids, winner)
    n = len(votes)
    out = {"n": n, "weights": DEFAULTS.copy(), "reason": "insufficient"}
    train, check = _split(votes, copies)
    out["independent"] = len(train) + len(check)
    if n < 8:
        return out
    if len(train) < 5:
        return {**out, "reason": "overlap"}
    weights = {k: sum(v.get(k, 0) for v in train) / len(train) for k in AXES}
    margins = [sum(weights[k] * v.get(k, 0) for k in AXES) for _, v, _, _ in check]
    if sum(m > 0 for m in margins) < 2 or sum(margins) <= 0:
        return {**out, "reason": "drift"}
    scale = max(sum(abs(w) for w in weights.values()), 0.2)
    candidate = {k: round(2 * v / scale, 4) for k, v in weights.items()}
    if baseline is not None:
        reason, stats = _validate(rows, check, baseline, candidate)
        if stats:
            out["validation"] = stats
        if reason != "candidate":
            return {**out, "reason": reason}
    return {**out, "weights": candidate, "reason": "candidate"}


def normalize(value):
    if (
        not isinstance(value, dict)
        or set(value) != set(AXES)
        or any(type(x) is not int or abs(x) > 3 for x in value.values())
    ):
        raise ValueError("四项调整均需为 −3 到 +3 的整数")
    return value


def target(state, req, indices):
    scope = req["scope"]
    role = state.get("tasteRole", "photographer")
    name = ""
    if scope not in LOCAL + SHARED:
        raise ValueError("请选择明确的偏好范围")
    if scope == "group":
        if len(indices) < 2:
            raise ValueError("仅此组至少需要两张照片")
        name = hashlib.sha256(json.dumps(sorted(indices)).encode()).hexdigest()
    if scope in ("purpose", "team"):
        name = req.get("context", "")
        if not isinstance(name, str):
            raise ValueError("请填写用途或团队名称")
        name = name.strip()
        if not name or len(name) > 40 or not name.isprintable():
            raise ValueError("请填写 1–40 字的用途或团队名称")
    return role + "|" + scope + "|" + name


def rules(p, state, req, indices, write):
    # Shared templates live outside the per-project writer lock. Keep reads
    # lock-free: the book is published by an atomic file replacement.
    if req["scope"] not in SHARED or req["op"] in ("list", "read"):
        return _rules(p, state, req, indices, write)
    guard = p.parent / "taste-writes.sqlite3"
    if guard.is_symlink():
        raise ValueError("共享偏好存储路径异常，未保存")
    try:
        with closing(sqlite3.connect(guard, timeout=0.3)) as connection:
            connection.execute("BEGIN IMMEDIATE")
            return _rules(p, state, req, indices, write)
    except sqlite3.Error as exc:
        if getattr(exc, "sqlite_errorcode", None) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise ValueError("另一项目正在保存共享偏好，调整仍保留，请稍后重试。") from None
        raise ValueError("无法核实共享偏好写入权限，未保存。") from None


def _rules(p, state, req, indices, write):
    scope, op = req["scope"], req["op"]
    external = scope in SHARED
    path = p.parent / "taste-rules.json" if external else p / "state.json"
    if path.is_symlink():
        raise ValueError("偏好存储路径异常")
    if external:
        book = json.loads(path.read_bytes()) if path.exists() else {}
    else:
        book = state.get("tasteRules", {}) if op == "read" else state.setdefault("tasteRules", {})
    if op == "list":
        if scope not in ("team", "purpose"):
            raise ValueError("请先选择用途或团队范围")
        role = state.get("tasteRole", "photographer")
        prefix = f"{role}|{scope}|"
        names = sorted(key.removeprefix(prefix) for key in book if key.startswith(prefix))
        return {"scope": scope, "role": role, "names": names}
    key = target(state, req, indices)
    current = book.get(key, {})
    if op != "read":
        if req.get("version") != current.get("version", ""):
            raise ValueError("规则已在其他窗口变更，请重新读取")
        if external and req.get("confirmFuture") is not True:
            raise ValueError("跨项目复用请另行确认")
        if op == "clear":
            if req.get("confirm") is not True:
                raise ValueError("请确认忘记这一范围的规则")
            book.pop(key, None)
        elif op in ("save", "undo"):
            value = normalize(req["weights"]) if op == "save" else current.get("prior")
            if value is None:
                raise ValueError("没有可恢复的规则")
            if len(book) >= 256 and key not in book:
                raise ValueError("请先清理不使用的规则")
            item = {"weights": normalize(value), "version": uuid.uuid4().hex}
            if op == "save":
                item["prior"] = current.get("weights", DEFAULTS)
            book[key] = item
        else:
            raise ValueError("无效规则操作")
        write(
            path,
            json.dumps(book if external else state, ensure_ascii=False, allow_nan=False).encode(),
        )
        current = book.get(key, {})
    return {
        "scope": scope,
        "weights": current.get("weights", DEFAULTS),
        "version": current.get("version", ""),
        "canUndo": "prior" in current,
        "hasRules": bool(state.get("tasteRules") or state.get("tasteAsked")),
    }


def order(rows, indices, weights):
    features = {i: evidence(rows[i]) for i in indices}
    common = set.intersection(*(set(v) for v in features.values())) if features else set()
    base = {i: rows[i].get("score") for i in indices}

    def sort_key(i, adjust):
        score = base[i]
        row = rows[i]
        penalty = {"keep": 0, "maybe": 2, "cull": 3}.get(row.get("manual"), 1)
        offset = (
            sum(weights.get(k, 0) * (features[i][k] - 0.5) for k in sorted(common)) * 0.04
            if adjust
            else 0
        )
        return penalty, score is None, -(score + offset if score is not None else 0)

    baseline = sorted(indices, key=lambda i: sort_key(i, False))
    ranked = sorted(indices, key=lambda i: sort_key(i, True))
    return baseline, ranked


def preview(state, view, req, indices, *, checkpoint=None):
    from pixcull.studio_style_lab import can_ask, factors

    target(state, req, indices)
    weights = normalize(req["weights"])
    role = state.get("tasteRole", "photographer")
    rows = view["rows"]
    enabled = bool(state.get("collectTaste"))
    scene = state.get("settings", {}).get("scene")
    log = [
        event
        for event in state.get("tasteLog", [])
        if "undo" in event or scene is None or event.get("scene", scene) == scene
    ]
    pairs = replay(log)[role]["comparisons"] if enabled else []
    allowed = set(indices)
    model = {"reason": "off", "weights": DEFAULTS.copy(), "n": 0}
    copies = _copy_map(view, checkpoint) if enabled else {}
    if enabled and req.get("learn") is True:
        model = learn(
            rows,
            pairs,
            allowed if req["scope"] == "group" else set(range(len(rows))),
            baseline=weights,
            checkpoint=checkpoint,
            copies=copies,
        )
    combined = {k: weights[k] + model["weights"][k] for k in AXES}
    groups = []
    reserved = set()

    def canonical(ids):
        return sorted({copies.get(i, i) for i in ids})

    seen = prompted(state) + [x["indices"] for x in pairs] if enabled else []
    asked = {pair for ids in seen for pair in combinations(canonical(ids), 2)}
    shown = set()
    candidates = (
        view.get("groups", [])
        if req["scope"] != "group"
        else [{"kind": "group", "indices": indices}]
    )
    for position, g in enumerate(candidates):
        if checkpoint and position % 32 == 0:
            checkpoint()
        if g["kind"] == "duplicate":
            continue
        members = [i for i in g["indices"] if i in allowed and i not in reserved]
        if len(members) < 2:
            continue
        reserved.update(members)
        baseline, ranked = order(rows, members, combined)
        margin = None
        if all(rows[i].get("score") is not None for i in ranked[:2]):
            margin = abs(rows[ranked[0]]["score"] - rows[ranked[1]]["score"])
        changed = sum(a != b for a, b in zip(baseline, ranked, strict=True))
        groups.append(
            {
                "kind": g["kind"],
                "base": baseline,
                "ranked": ranked,
                "changes": changed,
                "margin": margin,
                **(
                    {"factors": factors(rows, members, ranked, combined)}
                    if margin is not None and margin <= 0.03
                    else {}
                ),
            }
        )
    clarify = []
    for g in sorted(
        groups,
        key=lambda g: (
            g["base"][0] == g["ranked"][0],
            g["margin"] if g["margin"] is not None else 10,
        ),
    ):
        pair = g["ranked"][:2]
        identity = canonical(pair)
        if (
            g["margin"] is not None
            and (g["base"][0] != g["ranked"][0] or g["margin"] <= 0.03)
            and len(identity) == 2
            and shown.isdisjoint(identity)
            and tuple(identity) not in asked
            and not any(rows[i].get("manual") for i in pair)
        ):
            shown.update(identity)
            clarify.append(pair)
            if len(clarify) == 3:
                break
    return {
        "groups": groups,
        "model": model,
        "learn": model["reason"] == "candidate",
        "clarify": clarify[: can_ask(state)]
        if state.get("collectTaste") and role not in state.get("tasteAsked", {})
        else [],
    }


def _holdout_order(doc, weights):
    """Only replace slots from the same group. Unassigned frames stay put."""
    rows = doc["rows"]
    base, candidate = order(rows, list(range(len(rows))), weights)
    if "groups" not in doc:
        return base, candidate
    by_frame = {i: position for position, i in enumerate(base)}
    picks = base.copy()
    for group in doc["groups"]:
        slots = sorted(by_frame[i] for i in group)
        _, ranked = order(rows, [base[slot] for slot in slots], weights)
        for slot, index in zip(slots, ranked, strict=True):
            picks[slot] = index
    return base, picks


def evaluate(shoots, axis, *, checkpoint=None):
    """Block by whole shoot or photographer. Never fit on a held-out label."""
    if axis not in ("photographer", "shoot"):
        raise ValueError("请选择场次或摄影师留出")
    results = []
    # Same photographer can have many test shoots. The model may be reused
    # only if the exact training cohort (including asset exclusions) is equal.
    # Keep the cache local to this axis, genre and snapshot.
    models = {}
    assets = [set(s.get("assets", ())) for s in shoots]
    for k, doc in enumerate(shoots):
        if checkpoint:
            checkpoint()
        cohort = tuple(
            j for j, other in enumerate(shoots)
            if other[axis] != doc[axis] and other["shoot"] != doc["shoot"]
            and assets[j].isdisjoint(assets[k])
        )
        model = models.get(cohort)
        if model is None:
            train, pairs = [], []
            for j in cohort:
                other = shoots[j]
                offset = len(train)
                train.extend(other["rows"])
                for example in other["comparisons"]:
                    pairs.append(
                        {
                            "indices": [offset + i for i in example["indices"]],
                            "winner": offset + example["winner"],
                        }
                    )
            model = learn(train, pairs, set(range(len(train))), checkpoint=checkpoint)
            if axis == "photographer" and len(models) < 128:
                models[cohort] = model
        report = {"shoot": doc["shoot"], "fit": model["reason"], "evidence": model["n"]}
        report["independent"] = model["independent"]
        report["groupCount"] = len(doc["groups"]) if "groups" in doc else None
        for mode, weights in (("base", DEFAULTS), ("candidate", model["weights"])):
            baseline, picks = _holdout_order(doc, weights)
            base_pos = {i: pos for pos, i in enumerate(baseline)}
            trial_pos = {i: pos for pos, i in enumerate(picks)}
            wins = 0
            changed = 0
            count = 0
            for example in doc["comparisons"]:
                if "groups" in doc:
                    base = sorted(example["indices"], key=base_pos.__getitem__)
                    ranked = sorted(example["indices"], key=trial_pos.__getitem__)
                else:
                    # Legacy snapshots record pairwise tests, without membership data.
                    base, ranked = order(doc["rows"], example["indices"], weights)
                wins += ranked[0] == example["winner"]
                changed += ranked != base
                count += 1
            predicted = set(picks[: doc["limit"]])
            protected = set(doc["critical"]).intersection(baseline[: doc["limit"]])
            expected = set(doc["keep"])
            report[mode] = {
                "winRate": wins / count if count else None,
                "pairs": count,
                "f1": 2 * len(predicted & expected) / (len(predicted) + len(expected))
                if predicted or expected
                else None,
                "criticalMisses": len(set(doc["critical"]) - predicted),
                "newCriticalMisses": len(protected - predicted),
                "movedFrames": sum(a != b for a, b in zip(baseline, picks, strict=True)),
                "changed": changed,
            }
        results.append(report)
    return results
