"""Assignment review and explicit, scoped sports proofs. No inferred identities."""

from __future__ import annotations

import csv
import io
import re
from collections import Counter, defaultdict

from pixcull import studio, studio_access, studio_exchange, studio_field, studio_night
from pixcull.studio_proof import digest, token

_WEDDING = "任务,环节,主机,副机,亲属代号,称谓,最低,优先级"
_SPORT = "任务,场次,组别,道次,号码,选手代号,最低,权限"
_CHOICES = "任务,照片序号,机位,摄影师,意见,状态,动作,收件代号,备注"
_FLASH = "段号,待校序号,参考序号"
_CODE = re.compile(r"[a-zA-Z0-9_-]{1,24}")
_PHASE = ("起跑", "途中", "腾空", "交接", "冲线", "其他")


def _csv(text, header, count, limit, extras=()):
    if not isinstance(text, str) or len(text) > 500_000:
        raise ValueError("表格过大或格式不符")
    stream = csv.reader(io.StringIO(text.lstrip("\ufeff")), strict=True)
    count_rows = 0
    try:
        for n, row in enumerate(stream, 1):
            if not row or (len(row) == 1 and not row[0].strip()):
                continue
            if n == 1 and row[:count] == header.split(","):
                if (
                    len(row) > count + len(extras)
                    or tuple(row[count:]) != extras[: len(row) - count]
                ):
                    raise ValueError("可选列须依次为棒次、原号码")
                continue
            count_rows += 1
            if (
                count_rows > limit
                or not count <= len(row) <= count + len(extras)
                or any(len(v) > 100 or v and not v.isprintable() for v in row)
            ):
                raise ValueError(f"第 {n} 行格式异常，每行需要 {count} 列，最多 {limit} 条")
            yield n, [v.strip() for v in row]
    except csv.Error as exc:
        raise ValueError("请检查表格引号与分隔符") from exc


def _index(raw, total):
    if not re.fullmatch(r"[1-9][0-9]{0,7}", raw) or int(raw) > total:
        raise ValueError("请使用从 1 开始的项目原片序号")
    return int(raw) - 1


def _members(key, codes, names, n):
    ids, roles = codes.split("+"), names.split("+")
    known = [v for v in ids if v != "?"]
    if (
        len(ids) != len(roles)
        or len(set(known)) != len(known)
        or any(not _CODE.fullmatch(v) for v in known)
        or any(not v.strip() for v in roles)
    ):
        raise ValueError(f"第 {n} 行亲属代号、称谓须逐人对应，代号不可重复，待确认请填 ?")
    return [
        {
            "id": code if code != "?" else f"?{key}.{i}",
            "role": role.strip(),
            "confirmed": code != "?",
        }
        for i, (code, role) in enumerate(zip(ids, roles, strict=True), 1)
    ]


def _race_conflicts(tasks, text, checks):
    """Only the event organizer can disambiguate a roster. No automatic merges."""
    sheet = token("sport-roster-v1", text)
    by_number = Counter()
    rounds = defaultdict(set)
    by_lane = Counter()
    people = defaultdict(set)
    lookalikes = defaultdict(set)
    restricted = set()
    for t in tasks.values():
        scope = tuple(t["scope"][:2])
        by_number[tuple(t["scope"])] += 1
        bib = t["scope"][2]
        rounds[bib].add(t["stage"])
        if bib.isascii() and bib.isdigit():
            lookalikes[(*scope, bib.lstrip("0"))].add(bib)
        by_lane[(*scope, t["lane"])] += 1
        person = (*scope, t["identity"])
        people[person].add(t["scope"][2])
        if t["policy"] != "已授权":
            restricted.add(person)
    for t in tasks.values():
        scope = tuple(t["scope"][:2])
        person = (*scope, t["identity"])
        reasons = []
        if t["leg"]:
            reasons.append("接力第 " + t["leg"] + " 棒")
        if by_number[tuple(t["scope"])] > 1:
            reasons.append("同场同组重号")
        bib = t["scope"][2]
        # Reusing a bib in a different race is common. It is a routing cue,
        # not an identity match or a reason to approve/hold a photograph.
        t["bibRounds"] = len(rounds[bib])
        t["similar"] = sorted(lookalikes.get((*scope, bib.lstrip("0")), set()) - {bib})
        if t["similar"]:
            reasons.append("相似号码，核对前导零")
        if by_lane[(*scope, t["lane"])] > 1:
            reasons.append("同组同道")
        if t["previous"] or len(people[person]) > 1:
            reasons.append("换号" + (" · 原号 " + t["previous"] if t["previous"] else ""))
        t["warnings"] = reasons
        if reasons:
            t["check"] = token(sheet, t["key"], t["identity"])
        if person in restricted and t["policy"] == "已授权":
            t["issues"].append("同场同组同一选手有其他分发限制，请先核实授权")
    if not isinstance(checks, list) or len(checks) > len(tasks):
        raise ValueError("名册复核记录无效")
    for check in checks:
        if not isinstance(check, dict) or not isinstance(check.get("key"), str):
            raise ValueError("名册复核缺少任务代号")
        t = tasks.get(check["key"])
        reason = check.get("reason")
        if (
            not t
            or not t["warnings"]
            or "confirmed" in t
            or t["identity"] != check.get("identity")
            or check.get("ticket") != t["check"]
            or not isinstance(reason, str)
            or not reason.strip()
            or not reason.isprintable()
            or len(reason) > 100
        ):
            raise ValueError("名册复核已过期或代号、说明无效，请逐项核实")
        t["confirmed"] = reason.strip()
    for t in tasks.values():
        if t["warnings"] and not t.get("confirmed"):
            t["issues"].extend(t["warnings"] + ["需人工复核"])


def _roster(text, wedding, checks):
    tasks = {}
    extras = () if wedding else ("棒次", "原号码")
    for n, row in _csv(text, _WEDDING if wedding else _SPORT, 8, 300, extras):
        key, stage, a, b, c, d, minimum, policy = row[:8]
        if (
            not all(row[:8])
            or not _CODE.fullmatch(key)
            or key in tasks
            or not re.fullmatch("[1-9][0-9]{0,2}", minimum)
        ):
            raise ValueError(f"名册第 {n} 行请填全各项，任务代号须唯一，最低为 1–999")
        if wedding:
            if policy not in ("不可重拍", "重要", "普通") or a == b:
                raise ValueError(f"第 {n} 行请区分主副机位，并核对亲属代号和优先级")
        elif policy not in ("已授权", "禁发", "未成年", "待确认") or not _CODE.fullmatch(d):
            raise ValueError(f"第 {n} 行请明确授权情况与选手代号")
        tasks[key] = {
            "key": key,
            "stage": stage,
            "identity": c if wedding else d,
            "label": " · ".join((d, c) if wedding else (a, b + " 道", c + " 号", d)),
            "scope": [a, b] if wedding else [stage, a, c],
            "minimum": int(minimum),
            "policy": policy,
            "candidates": [],
            "issues": [],
        }
        if wedding:
            people = _members(key, c, d, n)
            tasks[key].update(
                members=people,
                identity="+".join(m["id"] for m in people),
                label=" / ".join(m["role"] + " · " + m["id"] for m in people),
            )
            if any(not m["confirmed"] for m in people):
                tasks[key]["issues"].append("含待确认亲属，独立列出，不计入已满足")
        else:
            leg, old = (row[8:] + ["", ""])[:2]
            if leg and not re.fullmatch("[1-9][0-9]?", leg):
                raise ValueError(f"第 {n} 行接力棒次须为 1–99，非接力请留空")
            if old and (old == c or not re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", old)):
                raise ValueError(f"第 {n} 行原号码无效或未变化")
            tasks[key].update(lane=b, leg=leg, previous=old)
    if not tasks:
        raise ValueError("请先导入至少一条拍摄任务")
    if not wedding:
        _race_conflicts(tasks, text, checks)
    return tasks


def _segments(raw, total, source):
    segments = defaultdict(list)
    frames = set()
    for n, (segment, left, right) in _csv(raw, _FLASH, 3, 512):
        a, b = (_index(v, total) for v in (left, right))
        if not _CODE.fullmatch(segment) or a == b or {a, b} & frames:
            raise ValueError(f"闪光表第 {n} 行段号无效或重复使用锚点")
        frames.update((a, b))
        pair = [source(i) for i in (a, b)]
        if (
            any(studio_field.capture_issue(p) or p["local"] is None or not p["camera"] for p in pair)
            or pair[0]["camera"] == pair[1]["camera"]
        ):
            raise ValueError(f"第 {n} 行缺机身或时钟，不能校准")
        segments[segment].append(pair)
    result, timeline, clocks_by_body = [], [], defaultdict(list)
    for name, pairs in segments.items():
        if len({(a["camera"], b["camera"]) for a, b in pairs}) != 1:
            raise ValueError("同一段的机位方向必须一致")
        clocks = [(a["local"], b["local"]) for a, b in pairs]
        if any(x <= a or y <= b for (a, b), (x, y) in zip(clocks, clocks[1:], strict=False)):
            raise ValueError("机身时钟可能重置或次序有误，请另起一段")
        mapping, _, _ = studio_field.align_captures(pairs, "local")
        reset = False
        for side, body in enumerate(pairs[0]):
            spans = clocks_by_body[body["camera"]]
            first, last = clocks[0][side], clocks[-1][side]
            reset |= bool(spans and first <= spans[-1][1])
            spans.append((first, last, name, mapping if side == 0 else None))
        timeline.append(
            {
                "ppm": round(mapping["ppm"], 2),
                "reset": reset,
                "startMs": round(clocks[0][1] * 1000),
                "endMs": round(clocks[-1][1] * 1000),
                "fitOnly": len(pairs) == 2,
            }
        )
        result.append(
            {
                "segment": name,
                "pairs": len(clocks),
                "offset": round(mapping["offset"], 3),
                "residual": round(mapping["error"] * 1000, 2),
                "midnight": any(
                    x // 86400 != y // 86400 for x, y in zip(clocks[0], clocks[-1], strict=True)
                ),
            }
        )

    def clock(info):
        # Never extrapolate past a flash or guess a segment after a body reset.
        t = info.get("local")
        if t is None or studio_field.capture_issue(info):
            return None
        matches = [
            (name, mapping)
            for first, last, name, mapping in clocks_by_body.get(info.get("camera"), ())
            if first <= t <= last
        ]
        if len(matches) != 1:
            return None
        segment, mapping = matches[0]
        return {"segment": segment, "ms": round(studio_field.corrected(t, mapping) * 1000)}

    return result, timeline, clock, set(clocks_by_body)


def _race_bursts(rows, window):
    """Anchor windows to the first frame and never bridge a clock reset or a task."""
    domains = defaultdict(list)
    for r in rows:
        r["burst"] = None
        if r["timeBase"]:
            ms = r["clock"]["ms"] if r["clock"] else round(r["utc"] * 1000)
            domains[r["timeBase"]].append((ms, r))
    burst = 0
    for domain in sorted(domains):
        start = None
        for ms, row in sorted(domains[domain], key=lambda pair: (pair[0], pair[1]["i"])):
            if start is None or ms - start > window * 1000:
                start = ms
                burst += 1
            row["burst"] = {"group": burst, "seconds": (ms - start) / 1000}


def _wedding_angles(task):
    rows = task["candidates"]
    main, side = task["scope"]
    angles = {main: set(), side: set()}
    for row in rows:
        if not row["disputed"]:
            angles[row["camera"]].add(row["digest"])
    side_only = angles[side] - angles[main]
    for row in rows:
        row["onlyAngle"] = (
            not row["disputed"]
            and row["camera"] == side
            and row["digest"] in side_only
            and len(side_only) == 1
        )
    task["missingCameras"] = [key for key, values in angles.items() if not values]
    task["unique"] = task["policy"] == "不可重拍" and len({r["digest"] for r in rows}) == 1


def review(req, total, source, excluded):
    if req.get("kind") not in ("wedding", "sport"):
        raise ValueError("请选择婚礼或赛事")
    wedding = req["kind"] == "wedding"
    tasks = _roster(req.get("roster"), wedding, req.get("rosterChecks", []))
    if not wedding:
        for n, (task, new, reason) in _csv(
            req.get("reductions", ""), "任务,调整后最低,说明", 3, 300
        ):
            t = tasks.get(task)
            if (
                not t
                or "originalMinimum" in t
                or not reason
                or not re.fullmatch("[1-9][0-9]{0,2}", new)
                or int(new) >= t["minimum"]
                or t["policy"] != "已授权"
            ):
                raise ValueError(f"减配第 {n} 行须为获授权任务，保留至少一张、低于原最低且需说明")
            t["originalMinimum"] = t["minimum"]
            t["minimum"] = int(new)
            t["reason"] = reason
    cap = req.get("cap")
    if type(cap) is not int or not 0 <= cap <= 100000:
        raise ValueError("请填写有效的总量上限")
    window = req.get("window", 3)
    if type(window) is not int or not 1 <= window <= 60:
        raise ValueError("请填写 1 至 60 秒的连拍时间窗")
    segments, timeline, clock, calibrated = _segments(req.get("flashes", ""), total, source)
    decisions = {}
    states = (
        ("在场", "缺席", "闭眼", "遮挡", "背影", "未知")
        if wedding
        else ("已核号", "未识别", "遮挡", "待核号", "逆光", "侧身", "多人同框", "同框待核")
    )
    for n, (task, frame, camera, by, vote, state, phase, recipient, note) in _csv(
        req.get("choices", ""), _CHOICES, 9, 3000
    ):
        if task not in tasks or not _CODE.fullmatch(by) or not camera:
            raise ValueError(f"候选第 {n} 行任务、摄影师代号、机位或状态不符")
        if wedding:
            observations = state.split("+")
            if len(observations) != len(tasks[task]["members"]) or any(
                observation not in states for observation in observations
            ):
                raise ValueError(f"候选第 {n} 行请按亲属顺序逐人填状态，多人用 + 连接")
        elif state not in states:
            raise ValueError(f"候选第 {n} 行任务、摄影师代号、机位或状态不符")
        if vote not in ("入选", "备选", "撤回", "驳回") or vote == "驳回" and not note:
            raise ValueError(f"候选第 {n} 行意见不符，驳回需备注")
        if wedding and camera not in tasks[task]["scope"]:
            raise ValueError(f"候选第 {n} 行不属于该任务机位")
        if not wedding and phase not in _PHASE:
            raise ValueError(f"候选第 {n} 行请明确动作")
        i = _index(frame, total)
        # Withdrawals only affect the same photographer, assignment and frame.
        key = (task, i, by)
        if vote == "撤回":
            decisions.pop(key, None)
        else:
            decisions[key] = (camera, vote, state, phase, recipient, note)
    groups = defaultdict(list)
    seen = defaultdict(set)
    for (task, i, by), choice in decisions.items():
        groups[task, i].append((by, *choice))
        if not wedding:
            seen[source(i)["digest"]].add(task)
    for (task, i), entries in groups.items():
        t = tasks[task]
        reasons = []
        info = source(i)
        votes = {x[2] for x in entries}
        if len({x[1:6] for x in entries}) > 1:
            reasons.append("摄影师意见或归属不一致")
        if i in excluded:
            reasons.append("项目禁止使用或已撤回")
        by, camera, vote, state, phase, recipient, _ = entries[0]
        if wedding:
            for member, observed in zip(t["members"], state.split("+"), strict=True):
                if observed != "在场":
                    who = (
                        member["role"] + " · " + member["id"] + " " if len(t["members"]) > 1 else ""
                    )
                    unknown = "未知 · " if observed in ("遮挡", "背影") else ""
                    reasons.append(who + unknown + observed)
        else:
            for observed in dict.fromkeys(x[3] for x in entries):
                if observed != states[0]:
                    reasons.append(
                        "未识别 · " + observed if observed in ("遮挡", "逆光", "侧身") else observed
                    )
            if t["policy"] != "已授权":
                reasons.append("分发受限 · " + t["policy"])
            if len(seen[info["digest"]]) != 1:
                reasons.append("多人同框或跨场次复用，需复核")
            if any(x[5] and x[5] != t["identity"] for x in entries):
                reasons.append("收件代号不符")
            if any(not x[5] for x in entries):
                reasons.append("未指定收件人")
        if "驳回" in votes:
            reasons.append("已驳回")
        t["candidates"].append(
            {
                "i": i,
                "camera": camera,
                "vote": vote,
                "state": state,
                "phase": phase,
                "voices": [{"by": v[0], "vote": v[2], "note": v[-1]} for v in entries],
                "issues": reasons,
                "worksheet": entries[0] if not wedding and len(entries) == 1 else None,
                "utc": None if studio_field.capture_issue(info) else info["utc"],
                "digest": info["digest"],
            }
        )
        candidate = t["candidates"][-1]
        candidate["clock"] = clock(info)
        candidate["sources"] = [
            {"by": v[0], "camera": v[1], "state": v[3], "phase": v[4], "recipient": v[5]}
            for v in entries
        ]
        if wedding:
            candidate["disputed"] = len({v[1] for v in entries}) > 1
        else:
            candidate["attempt"] = "入选" in votes
            candidate["timeBase"] = (
                "闪光段 " + candidate["clock"]["segment"]
                if candidate["clock"]
                else None
                if info.get("camera") in calibrated or candidate["utc"] is None
                else "UTC"
            )
    ordered = list(tasks.values())
    if wedding:
        ordered.sort(key=lambda t: ("不可重拍", "重要", "普通").index(t["policy"]))
    for t in ordered:
        rows = t["candidates"]
        rows.sort(
            key=lambda r: (
                t["scope"].index(r["camera"]) if wedding else _PHASE.index(r["phase"]),
                r["utc"] is None,
                r["utc"] or 0,
                r["i"],
            )
        )
        if not wedding:
            _race_bursts(rows, window)
        if wedding:
            _wedding_angles(t)
        accepted = set()
        for r in rows:
            fingerprint = r.pop("digest")
            if t["issues"] or r["issues"] or r["vote"] != "入选":
                continue
            if fingerprint in accepted:
                r["issues"].append("重复内容，不增加数量")
            else:
                accepted.add(fingerprint)
        if not wedding:
            t["held"] = sum(1 for r in rows if r["attempt"] and (r["issues"] or t["issues"]))
        t["count"] = len(accepted)
        t["short"] = max(0, t["minimum"] - len(accepted))
    selected = sum(t["count"] for t in ordered)
    required = sum(t["minimum"] for t in ordered)
    return {
        "tasks": ordered,
        "segments": segments,
        "timeline": timeline,
        "selected": selected,
        "excess": max(0, selected - cap) if cap else 0,
        "minimum": required,
        "gap": sum(t["short"] for t in ordered),
        "over": max(0, required - cap) if cap else 0,
        "wedding": wedding,
    }


def stage_timeline(req, total, source):
    """Share a time domain only between trusted shutter stamps or bounded stage anchors."""
    if "indices" not in req:
        raise ValueError("请先选中同场连拍")
    indices = studio._indices(req, total)
    window = req.get("windowMs")
    if (
        indices != req["indices"]
        or not 2 <= len(indices) <= 2000
        or type(window) is not int
        or not 1 <= window <= 1000
    ):
        raise ValueError("请选 2 至 2000 张不同连拍，时间窗为 1 至 1000 毫秒")
    selected = set(indices)
    flashes = req.get("flashes", "")

    def anchor(i):
        if i not in selected:
            raise ValueError("校时照片须包含在本次选区内")
        meta = source(i)
        if meta["precisionMs"] > window or meta["precisionMs"] >= 1000:
            raise ValueError("校时帧时间精度不足，请改用带亚秒的照片")
        return meta

    segments, rails, clock, _ = _segments(flashes, total, anchor)
    errors = {x["segment"]: x["residual"] for x in segments}
    cameras = {}
    rows = []
    for i in indices:
        meta = source(i)
        body = meta["camera"]
        row = {
            "i": i,
            "camera": cameras.setdefault(body, len(cameras) + 1) if body else None,
            "precisionMs": meta["precisionMs"],
        }
        rows.append(row)
        if not body:
            row["reason"] = "缺少机身标识"
        elif studio_field.capture_issue(meta):
            row["reason"] = "缺少可信拍摄时间，请改选原片"
        elif meta["precisionMs"] > window or meta["precisionMs"] >= 1000:
            row["reason"] = "拍摄时间精度不足"
        elif segments:
            when = clock(meta)
            if not when:
                row["reason"] = "不在唯一校时区间"
            elif errors[when["segment"]] > window:
                row["reason"] = "校时残差超过时间窗"
            else:
                row.update(when)
        elif meta["utc"] is not None:
            row.update(segment="UTC", ms=round(meta["utc"] * 1000))
        else:
            row["reason"] = "缺时区或拍摄时间，请提供校时帧"
    return {
        "rows": rows,
        "windowMs": window,
        "segments": [dict(x, fitOnly=r["fitOnly"]) for x, r in zip(segments, rails, strict=True)],
    }


def handle(req):
    def snapshot():
        p = studio._project(req["id"])
        state = studio._load(p / "state.json")
        items = studio._load(p / "inventory.json")
        if (
            type(req.get("revision")) is not int
            or state.get("task")
            or state["revision"] != req.get("revision")
            or studio._item_order(items) != req.get("itemOrder")
        ):
            raise ValueError("项目有变，请重新核对")
        return p, state, items

    with studio._LOCK:
        p, state, items = snapshot()
        before = token(state, items)
    if req["action"] == "eventBib":
        from pixcull import studio_bib

        results = studio_bib.inspect(p, req, len(items))
        with studio._LOCK:
            root, fresh, inventory = snapshot()
            if root != p or before != token(fresh, inventory):
                raise ValueError("核号时项目已变化，请重试")
        return results
    sync = req["action"] == "stageSync"
    excluded = set()
    brief = state.get("brief")
    if brief:
        # Saved approvals wrap the worksheet. Its forbidden set already includes withdrawals.
        excluded.update(brief["forbidden"])
        excluded.update(set(range(len(items))) - set(brief["indices"]))
    excluded.update(
        i
        for i in range(len(items))
        if studio_night.is_dark(state, i) or state["manual"].get(str(i)) == "cull"
    )
    cache = {}
    small = studio._output_guard(p, 1, False)
    large = studio._output_guard(p, len(items), True, operation="现场候选核对")

    def source(i):
        if i not in cache:
            guard = large if len(cache) >= 7 else small
            with guard():
                path = studio._source(p, state, items[i])
                stamp = studio_field._signature(path.stat())
                info = studio_field.describe(path)
                info["signature"] = stamp
                if not sync:
                    info["digest"] = digest(path)
                cache[i] = info
        return cache[i]

    result = (
        stage_timeline(req, len(items), source)
        if sync
        else review(req, len(items), source, excluded)
    )
    for i, info in cache.items():
        if studio_field._signature(studio._source(p, state, items[i]).stat()) != info["signature"]:
            raise ValueError("核对期间原片有变，请重试")
    issue = req["action"] == "eventIssue"
    with studio._LOCK, studio._project_writer(p, enabled=issue):
        root, fresh, inventory = snapshot()
        if root != p or before != token(fresh, inventory):
            raise ValueError("核对期间项目有变，请重试")
        if sync:
            return result
        if not result["wedding"]:
            return _media_review(p, state, items, cache, req, result, before, issue)
        if issue:
            raise ValueError("此入口仅适用于赛事名册")
    return result


def _media_review(p, state, items, cache, req, result, before, issue):
    from pixcull import studio_bib

    devices = studio_access.media_devices(p)
    binding = token(
        "event-proof-v1",
        before,
        cache,
        devices,
        {
            key: req.get(key)
            for key in (
                "kind",
                "roster",
                "choices",
                "flashes",
                "cap",
                "window",
                "reductions",
                "rosterChecks",
            )
        },
    )
    for t in result["tasks"]:
        for row in t["candidates"]:
            i = row["i"]
            row["evidence"] = studio_bib.evidence(
                req["id"], req["revision"], req["itemOrder"], i, cache[i]["signature"]
            )
        audience = studio_access.media_scope([*t["scope"][:2], t["identity"]])
        indices = [r["i"] for r in t["candidates"] if r["vote"] == "入选" and not r["issues"]]
        blocked = ""
        if t["policy"] != "已授权":
            blocked = "分发受限 · " + t["policy"]
        elif t["issues"] or t["count"] != len(indices) or t["held"]:
            blocked = "先处理入选照片中的冲突、归属和权限"
        elif t["short"] or not indices:
            blocked = "入选数量不足"
        elif result["over"] or result["excess"]:
            blocked = "先处理全场数量上限"
        elif len(indices) > 60:
            blocked = "单人评片超过 60 张，请精简候选"
        elif state.get("brief") and state["brief"]["revision"] != state["revision"]:
            blocked = "请先更新拍摄清单的批准版本"
        elif not devices.get(audience):
            blocked = "请在离线交接登记本场、本组、同收件代号的媒体席"
        audit = (
            []
            if blocked
            else [
                {"i": i, "ticket": token("sport-clear-v1", binding, t["key"], audience, i)}
                for i in indices
            ]
        )
        t["media"] = {
            "blocked": blocked,
            "devices": [] if blocked else devices[audience],
            "audit": audit,
        }
        if not issue or req.get("task") != t["key"]:
            continue
        device = req.get("device")
        if (
            blocked
            or req.get("stamp") != binding
            or req.get("confirm") is not True
            or device not in {d["id"] for d in devices[audience]}
            or req.get("indices") != indices
            or any(type(i) is not int for i in req["indices"])
        ):
            raise ValueError(blocked or "收件端、候选或名册已变化，请重新核对")

        if req.get("checked") != [item["ticket"] for item in audit]:
            raise ValueError("请逐张核对选手、收件代号和同框授权，再生成本次评片包")

        def source(i):
            path = studio._source(p, state, items[i])
            if studio_field._signature(path.stat()) != cache[i]["signature"]:
                raise ValueError("原片已变化，未生成评片包")
            return path

        studio_night.guard(state, indices)
        return studio_exchange.issue(
            p,
            state,
            indices,
            "media",
            source,
            studio._write,
            device=device,
            event=binding,
            event_hashes={i: cache[i]["digest"] for i in indices},
        )
    if issue:
        raise ValueError("本场任务不存在，请重新核对")
    result["stamp"] = binding
    return result
