"""Explicit offline handoffs. Only opaque IDs, rendered previews and permitted controls leave Studio."""

from __future__ import annotations

import base64
import io
import json
import secrets
from collections import Counter
from datetime import UTC, datetime

from PIL import Image

from pixcull import studio_access, studio_edit
from pixcull.studio_proof import digest, token

PROOF_SIDE = 960
MARKS = {
    "client": {"keep", "no", "maybe"},
    "agency": {"keep", "no", "maybe"},
    "assistant": {"keep", "cull", "maybe"},
    "editor": {"revise", "done"},
    "cutter": {"include", "alternate", "omit"},
    "media": {"include", "alternate", "omit"},
    "second": {"keep", "maybe", "reshoot"},
}
PICKS = {"keep": "keep", "maybe": "maybe", "cull": "cull"}


# A field may be omitted (no proposal) or explicitly cleared. Votes never
# grant permission to change a field. Only the lead chooses what to apply.
PROPOSALS = {
    "assistant": {
        "mark": {"★", "★★", "★★★", "★★★★", "★★★★★", "clear"},
        "flag": {"⚑", "拒绝", "clear"},
    },
    "editor": {"aspect": set(studio_edit.ASPECTS)},
}
FLAGS = {"⚑", "拒绝"}


def current_fields(state, i):
    key = str(i)
    tag = state.get("labels", {}).get(key)
    return {
        "mark": tag if tag and tag not in FLAGS else "clear",
        "flag": state.get("reviewFlags", {}).get(key) or (tag if tag in FLAGS else "clear"),
        "aspect": state.get("edits", {}).get(key, {}).get("aspect", "original"),
    }


def merge_fields(state, i, chosen):
    key = str(i)
    values = current_fields(state, i) | chosen
    for name, target in (("flag", "reviewFlags"), ("mark", "labels")):
        entries = state[target]
        if values[name] == "clear":
            entries.pop(key, None)
        else:
            entries[key] = values[name]
    if "aspect" in chosen:
        recipe = dict(state["edits"].get(key, {}))
        if chosen["aspect"] == "original":
            recipe.pop("aspect", None)
        else:
            recipe["aspect"] = chosen["aspect"]
        studio_edit.validate(recipe)
        if recipe:
            state["edits"][key] = recipe
        else:
            state["edits"].pop(key, None)


def directory(p):
    root = p / "handoffs"
    if root.is_symlink():
        raise ValueError("交接存储位置不可用")
    root.mkdir(mode=0o700, exist_ok=True)
    return root


def store(p, key, record, write):
    write(directory(p) / (key + ".json"), json.dumps(record, ensure_ascii=False).encode())


AUDIENCES = {"family", "brand", "private"}


def _batches(p):
    for file in sorted(
        directory(p).glob("*.json"), key=lambda f: f.lstat().st_mtime_ns, reverse=True
    ):
        if not file.is_symlink() and file.is_file():
            yield file.stem, json.loads(file.read_bytes())


def _retired(batches):
    # Keep this edge even after a replacement is revoked. Old approvals must
    # never revive on undo, failure to download, or a later change of audience.
    return {data["replaces"] for _, data in batches if data.get("replaces")}


def _check_approval(s, data):
    if data.get("event") and data["issued"] != s["revision"]:
        raise ValueError("赛事项目版本已变化，请重新核对名册和收件范围")
    if not data.get("audience") and not data.get("rush"):
        return
    brief = s.get("brief")
    if (
        not brief
        or brief["revision"] != s["revision"]
        or data["issued"] != s["revision"]
        or data.get("approval") != brief["token"]
    ):
        raise ValueError("此范围对应的批准版本已变化，请重新确认清单并生成新批次")


def _check_rush_sources(state, indices, source):
    from pixcull.studio_field import _signature

    for i in indices:
        if state.get("_rushSources", {}).get(str(i)) != _signature(source(i).stat()):
            raise ValueError("快修原片与批准时不一致或缺少核对记录，请重新检查清单")


def _preview_info(photo, recipe):
    with Image.open(io.BytesIO(photo)) as rendered:
        if rendered.getexif().get(274, 1) != 1:
            raise ValueError("交接预览须先统一方向，请重新生成")
        return {
            "source": "recipe" if recipe else "original-render",
            "size": list(rendered.size),
            "generated": datetime.now(UTC).isoformat(timespec="seconds"),
        }


def _contract(p, role, request):
    import re

    if (
        role not in ("client", "agency")
        or not isinstance(request, dict)
        or set(request) != {"code", "limit"}
        or not isinstance(request["code"], str)
        or not re.fullmatch("[A-Za-z0-9_-]{1,24}", request["code"])
        or type(request["limit"]) is not int
        or not 1 <= request["limit"] <= 9999
    ):
        raise ValueError("请核对本机合同代号和限选总数")
    contract = {"code": request["code"].upper(), "limit": request["limit"]}
    for _, batch in _batches(p):
        other = batch.get("contract")
        if other and other["code"] == contract["code"] and other != contract:
            raise ValueError(f"本合同限选总数为 {other['limit']} 张，请核对后再生成")
    return contract


def _selection_budget(p, key, contract, history, rows):
    # Accepted picks count once per original, including those from closed
    # batches. Never expose other recipients' votes to the offline page.
    others = {
        row["i"]
        for batch, data in _batches(p)
        if batch != key and data.get("contract") == contract
        for row in history.get(batch, {}).values()
        if row["vote"] == "keep"
    }
    here = {row["i"] for row in history.get(key, {}).values() if row["vote"] == "keep"}
    for row in rows:
        i = row["i"]
        row["quotaDelta"] = 0 if i in others else int(row["vote"] == "keep") - int(i in here)
    return {**contract, "used": len(others | here)}


def issue(
    p,
    s,
    indices,
    role,
    source,
    write,
    *,
    audience=None,
    replaces=None,
    reason="",
    urgent=None,
    repeat=None,
    device=None,
    event=None,
    event_hashes=None,
    quota=None,
    contract=None,
    compact=False,
):
    if not isinstance(role, str) or role not in MARKS or not 1 <= len(indices) <= 60:
        raise ValueError("每份离线包限 1–60 张，请分批创建")
    if role == "media" and (not event or not device or not event_hashes):
        raise ValueError("媒体席仅支持从赛事名册逐人核对后生成加密评片包")
    if device is not None:
        studio_access.require(p, device, role)
    brief = s.get("brief")
    scope = {}
    if audience is not None:
        if not isinstance(audience, str) or audience not in AUDIENCES or role != "client":
            raise ValueError("此交接角色或可见范围无效")
        if not brief or not brief.get("token"):
            raise ValueError("请先确认拍摄清单中的允许范围与禁发项")
        batches = list(_batches(p))
        retired = _retired(batches)
        active = [
            key
            for key, data in batches
            if data["active"] and key not in retired and data.get("audience") == audience
        ]
        if active != ([replaces] if replaces is not None else []):
            raise ValueError("该范围已有其他批次或批次已变化，请重新核对后替换")
        if (
            not isinstance(reason, str)
            or len(reason) > 180
            or not reason.isprintable()
            or (active and not reason.strip())
        ):
            raise ValueError("替换时请填写不超过 180 字的本机说明")
        scope = {
            "audience": audience,
            "approval": brief["token"],
            "replaces": replaces,
            "reason": reason.strip(),
        }
    elif replaces is not None or reason:
        raise ValueError("请选择要替换的可见范围")
    if brief and (
        brief["revision"] != s["revision"]
        or not set(indices).issubset(brief["indices"])
        or set(indices).intersection(brief["forbidden"])
    ):
        raise ValueError("仅可交接已批准方案内的照片，请重新核对清单")
    if quota is not None:
        if (
            role not in ("client", "agency")
            or type(quota) is not int
            or not 1 <= quota <= len(indices)
        ):
            raise ValueError("请在本批照片数内填写正整数限选额度")
        scope["quota"] = quota
    if contract is not None:
        scope["contract"] = _contract(p, role, contract)
        scope["quota"] = min(scope.get("quota", len(indices)), scope["contract"]["limit"])
    if type(compact) is not bool or (
        compact and (device or role not in ("client", "editor", "agency"))
    ):
        raise ValueError("轻量预览仅限未配对的客户、代理与修图师")
    if compact:
        scope["compact"] = True
    if event:
        scope["event"] = event
    if urgent:
        if role != "editor" or audience or not brief or urgent["approval"] != brief.get("token"):
            raise ValueError("请先批准快修范围")
        _check_rush_sources(s, indices, source)
        scope.update(approval=brief["token"], rush=urgent)
    key = repeat or secrets.token_hex(16)
    previous = receipt(p, key) if repeat else None
    if previous and (
        not urgent or previous.get("rush") != urgent or previous["issued"] != s["revision"]
    ):
        raise ValueError("快修版本有变，不能重复下载")
    aliases = {frame["index"]: ref for ref, frame in previous["frames"].items()} if previous else {}
    from pixcull import studio

    base = {}
    public = []
    guard = studio._output_guard(p, len(indices), len(indices) >= 8, operation="离线预览")
    for i in indices:
        with guard():
            path = source(i)
            before = digest(path)
            if role == "media" and before != event_hashes.get(i):
                raise ValueError("原片与赛事核对结果不符，未生成评片包")
            recipe = s.get("edits", {}).get(str(i), {})
            preview = studio_edit.jpeg(path, recipe, 360 if compact else PROOF_SIDE, cache=False)
            if digest(source(i)) != before:
                raise ValueError("原片在生成离线包期间发生变化")
        alias = aliases.get(i) or secrets.token_hex(12)
        base[alias] = {
            "index": i,
            "hash": before,
            "recipe": recipe,
            "fields": current_fields(s, i),
            "manual": s["manual"].get(str(i)),
        }
        if previous and "frame" in previous["frames"][alias]:
            base[alias]["frame"] = previous["frames"][alias]["frame"]
        elif not previous and role in ("client", "agency", "editor"):
            base[alias]["frame"] = secrets.token_hex(12)
        public.append(
            {
                "ref": alias,
                **({"frame": base[alias]["frame"]} if "frame" in base[alias] else {}),
                "photo": base64.b64encode(preview).decode("ascii"),
                "preview": _preview_info(preview, recipe),
            }
        )
    if urgent:
        _check_rush_sources(s, indices, source)
    record = {"role": role, "issued": s["revision"], "frames": base, "active": True, **scope}
    pack = {"batch": key, "role": role, "frames": public}
    for name in ("quota", "compact"):
        if name in scope:
            pack[name] = scope[name]
    if device is not None:
        pack = studio_access.seal(p, device, record, pack)
    if role == "media":
        # Validate earlier frames too. The event source checks identity and change
        # time against the reviewed originals without another full RAW read.
        for i in indices:
            source(i)
    if previous:
        if previous != record:
            raise ValueError("快修原片或配方变化，不能重复下载")
    else:
        store(p, key, record, write)
    return pack


def receipt(p, key):
    if not isinstance(key, str) or len(key) != 32 or any(c not in "0123456789abcdef" for c in key):
        raise ValueError("无效的交接编号")
    path = directory(p) / (key + ".json")
    if path.is_symlink() or not path.is_file():
        raise ValueError("交接编号不属于当前项目")
    data = json.loads(path.read_bytes())
    if not data["active"] or (data.get("audience") and key in _retired(_batches(p))):
        raise ValueError("此交接已撤回或替换，不再接收反馈")
    return data


def revoke(p, key, write, reason=""):
    data = receipt(p, key)
    if not isinstance(reason, str) or not reason.isprintable() or len(reason) > 180:
        raise ValueError("撤回说明最多 180 字")
    metadata = {
        k: data[k]
        for k in ("role", "issued", "audience", "replaces", "reason", "rush", "contract")
        if k in data
    }
    store(p, key, {**metadata, "active": False, "withdrawal": reason.strip()}, write)


def _disagree(a, b):
    # Culling and retouching have independent decisions. A reshoot, however,
    # must be reconciled with an accepted frame or completed edit.
    if not a or not b or a == b:
        return False
    # Editorial use and image selection are separate choices. Only compare
    # editorial votes with one another; an explicit cull cannot be included silently.
    editorial = MARKS["cutter"]
    if a in editorial or b in editorial:
        return (a in editorial and b in editorial) or (
            "include" in (a, b) and bool({a, b} & {"cull", "reshoot", "no"})
        )
    if "reshoot" in (a, b):
        return a in {"done", "keep"} or b in {"done", "keep"}
    if a in {"revise", "done"} or b in {"revise", "done"}:
        return {a, b} == {"revise", "done"}
    return {a, b} != {"no", "cull"}


def _refs(values, allowed):
    return (
        isinstance(values, list)
        and all(isinstance(v, str) and v in allowed for v in values)
        and len(values) == len(set(values))
    )


def _vote_id(row):
    extras = {k: row[k] for k in ("rank", "region") if k in row}
    return token(row["vote"], row["note"], row.get("changes", {}), *([extras] if extras else []))


def detail(p, s, req, source):
    """A separate, opt-in, single-frame detail file. Never downgrade device grants."""
    from pixcull import studio, studio_night

    studio._check_media_guard(s)
    key = req["batch"]
    data = receipt(p, key)
    _check_approval(s, data)
    ref = req.get("ref")
    if (
        not data.get("compact")
        or data.get("device")
        or not isinstance(ref, str)
        or ref not in data["frames"]
        or data["issued"] != s["revision"]
    ):
        raise ValueError("本批次不可生成细节，请重新核对范围")
    base = data["frames"][ref]
    i = base["index"]
    studio_night.guard(s, [i])
    path = source(i)
    if digest(path) != base["hash"] or s.get("edits", {}).get(str(i), {}) != base["recipe"]:
        raise ValueError("画幅或原片已变化，请重新交接")
    with studio._output_guard(p, 1, False)():
        photo = studio_edit.jpeg(path, base["recipe"], 1600, cache=False)
    if digest(source(i)) != base["hash"] or receipt(p, key) != data:
        raise ValueError("交接记录或照片有变")
    return {
        "schema": "pixcull.detail.1",
        "batch": key,
        "ref": ref,
        "frame": base["frame"],
        "preview": _preview_info(photo, base["recipe"]),
        "photo": base64.b64encode(photo).decode("ascii"),
    }


def _extras(answer, base, quota):
    result = {}
    if "rank" in answer:
        rank = answer["rank"]
        if not quota or answer["vote"] != "maybe" or type(rank) is not int or not 1 <= rank <= 60:
            raise ValueError("候补顺序无效")
        result["rank"] = rank
    if "region" in answer:
        region = answer["region"]
        if (
            not base.get("frame")
            or not isinstance(region, dict)
            or set(region) != {"frame", "box"}
            or region["frame"] != base["frame"]
        ):
            raise ValueError("标注画幅不符，请重新定位")
        box = region["box"]
        if (
            not isinstance(box, list)
            or len(box) != 4
            or any(type(n) not in (int, float) or not 0 <= n <= 1 for n in box)
            or box[0] >= box[2]
            or box[1] >= box[3]
        ):
            raise ValueError("标注区域无效")
        result["region"] = region
    return result


def _check_limit(votes, quota):
    if quota and sum(x["vote"] == "keep" for x in votes) > quota:
        raise ValueError("超过本批限选额度，请同时采纳换出与换入意见")
    ranks = [x["rank"] for x in votes if "rank" in x]
    if len(set(ranks)) != len(ranks):
        raise ValueError("候补顺序重复，请一并核对换片意见")


def _round_info(feedback):
    """The reviewer chooses a label. Only per-photo ancestry can establish a match."""
    if not isinstance(feedback, dict):
        raise ValueError("请选择 PixCull 离线意见文件")
    keys = {"schema", "batch", "role", "answers"}
    if feedback.get("schema") == "pixcull.review.v1" and set(feedback) == keys:
        return None
    info = feedback.get("round")
    if (
        feedback.get("schema") != "pixcull.review.v2"
        or set(feedback) != keys | {"round"}
        or feedback.get("role") not in ("client", "agency")
        or not isinstance(info, dict)
        or set(info) != {"number", "name", "kind"}
        or type(info["number"]) is not int
        or not 1 <= info["number"] <= 999
        or not isinstance(info["name"], str)
        or not 1 <= len(info["name"]) <= 32
        or not info["name"].isprintable()
        or info["name"] != info["name"].strip()
        or info["kind"] not in ("snapshot", "delta")
        or (info["kind"] == "delta" and info["number"] < 2)
    ):
        raise ValueError("评片轮次或意见文件格式无效")
    return info


def _round_change(answer, prior, info):
    """Treat an untrusted ancestry claim as a hint, never as permission to adopt."""
    import re

    def valid(value):
        return isinstance(value, str) and re.fullmatch("[a-f0-9]{24}", value)

    version, parent = answer["version"], answer["parent"]
    if (
        not valid(version)
        or (parent is not None and (not valid(parent) or parent == version))
        or (info["number"] == 1 and parent is not None)
    ):
        raise ValueError("评片版本无效")
    if not prior:
        return "missing" if parent else "new"
    archived = prior.get("pastVersions", {})
    if version == prior.get("version") or version in archived:
        expected = archived.get(version, _vote_id(prior))
        if expected != _vote_id(answer):
            raise ValueError("同一评片版本的内容不一致，请重新导出")
        return "replay"
    if _vote_id(answer) == _vote_id(prior):
        return "replay"
    if (
        parent and parent == prior.get("version")
        and info["number"] > prior["round"]["number"]
    ):
        return "next"
    return "parallel"


def review(p, s, req, source):
    feedback = req["feedback"]
    if not isinstance(feedback, dict) or "batch" not in feedback:
        raise ValueError("请选择 PixCull 离线意见文件")
    key = feedback["batch"]
    data = receipt(p, key)
    if "device" in data:
        feedback = studio_access.unseal(p, data, feedback)
    review_round = _round_info(feedback)
    if feedback["batch"] != key:
        raise ValueError("交接批次不匹配")
    _check_approval(s, data)
    role = data["role"]
    if role != feedback["role"]:
        raise ValueError("交接角色不匹配")
    answers = feedback["answers"]
    if not isinstance(answers, list) or not 0 < len(answers) <= 60:
        raise ValueError("没有有效意见")
    seen = set()
    rows = []
    history = s.get("handoffVotes", {})
    # Votes stay with their original batches. Never copy another reviewer's
    # free text, batch IDs or project notes into the comparison.
    peers = {}
    field_peers = {}
    for batch, entries in history.items():
        if batch != key:
            for entry in entries.values():
                who = entry["role"]
                peers.setdefault(entry["i"], set()).add((who, entry["vote"]))
                # A retained local value can hide an earlier proposal. Compare
                # only authorized field values, never another batch's text.
                for name, value in entry.get("changes", {}).items():
                    if value in PROPOSALS.get(who, {}).get(name, ()):
                        field_peers.setdefault((entry["i"], name), set()).add((who, value))
    required = {"ref", "vote", "note"}
    optional = {"rank", "region"}
    if review_round:
        required.update(("version", "parent"))
    else:
        optional.add("changes")
    for answer in answers:
        if not isinstance(answer, dict) or set(answer) - optional != required:
            raise ValueError("意见字段不完整")
        ref, vote, note = answer["ref"], answer["vote"], answer["note"]
        if (
            not isinstance(ref, str)
            or not isinstance(vote, str)
            or ref not in data["frames"]
            or ref in seen
            or vote not in MARKS[role]
            or not isinstance(note, str)
            or len(note) > 300
            or (note and not note.isprintable())
        ):
            raise ValueError("交接内容重复、越权或备注无效")
        seen.add(ref)
        base = data["frames"][ref]
        i = base["index"]
        extra = _extras(answer, base, data.get("quota"))
        changes = answer.get("changes", {})
        if (
            not isinstance(changes, dict)
            or ("changes" in answer and (not changes or "fields" not in base))
            or any(
                not isinstance(v, str) or v not in PROPOSALS.get(role, {}).get(k, set())
                for k, v in changes.items()
            )
        ):
            raise ValueError("此批次不允许该字段或修改值无效")
        current = current_fields(s, i)
        comparisons = {
            name: {
                "base": base["fields"][name],
                "local": current[name],
                "incoming": value,
                "parallel": base["fields"][name] != current[name],
            }
            for name, value in changes.items()
        }
        for name, field in comparisons.items():
            alternatives = [
                {"role": who, "value": value}
                for who, value in sorted(field_peers.get((i, name), ()))
                if value != field["incoming"]
            ]
            if alternatives:
                field["opposing"] = alternatives
        local = s["manual"].get(str(i))
        prior = history.get(key, {}).get(ref)
        lineage = _round_change(answer, prior, review_round) if review_round else None
        try:
            old_recipe = base["recipe"].copy()
            recipe = s.get("edits", {}).get(str(i), {}).copy()
            if "aspect" in changes and not extra.get("region"):
                # Only this exact edit is subject to a separate merge decision.
                for version in (recipe, old_recipe):
                    version.pop("aspect", None)
            stale = base["hash"] != digest(source(i)) or recipe != old_recipe
        except (ValueError, OSError):
            stale = True
        opposing = [
            {"role": who, "vote": choice}
            for who, choice in sorted(peers.get(i, ()))
            if _disagree(vote, choice)
        ]
        if stale:
            status = "stale"
        elif lineage == "replay" or (
            not lineage and prior and _vote_id(answer) in {_vote_id(prior), *prior.get("superseded", [])}
        ):
            status = "duplicate"
        elif (
            (prior and lineage != "next")
            or lineage == "missing"
            or (lineage and local != base["manual"])
            or any(r["parallel"] or r.get("opposing") for r in comparisons.values())
            or opposing
            or _disagree(local, vote)
            or (role == "assistant" and local != base["manual"] and local != vote)
        ):
            status = "conflict"
        else:
            status = "review"
        rows.append(
            {
                "i": i,
                "ref": ref,
                "base": base["manual"],
                "current": local,
                "vote": vote,
                "note": note,
                "status": status,
                **extra,
                **({"lineage": lineage, "version": answer["version"], "parent": answer["parent"]}
                   if lineage else {}),
                "previous": {k: v for k, v in prior.items() if k not in ("superseded", "pastVersions")}
                if prior
                else None,
                "opposing": opposing,
                "fields": comparisons,
            }
        )
    _check_limit(rows, data.get("quota"))
    rows.sort(key=lambda row: row["i"])
    # Host-only context. A replacement may keep the same audience and photos,
    # but it is a new approval. Bind the affected batch IDs to this decision.
    affected = {}
    if s.get("brief"):
        current = list_batches(p, s)
        scopes = current["scopes"]
        active = {
            b["audience"]: b["batch"] for b in current["batches"]
            if b["audience"] and b["active"] and not b["blocked"] and not b["outdated"]
        }
        for row in rows:
            row["variants"] = sorted(k for k, ids in scopes.items() if row["i"] in ids)
            for k in row["variants"]:
                affected[k] = active[k]
    purpose = data.get("audience") or (
        "rush" if data.get("rush") else "event" if data.get("event") else "review"
    )
    budget = None
    if data.get("contract"):
        budget = _selection_budget(p, key, data["contract"], history, rows)
    stamp = token(s["id"], s["revision"], key, role, rows, purpose, affected, review_round, budget)
    if req["action"] == "exchangePreview":
        return {
            "token": stamp,
            "role": role,
            "rows": rows,
            "issued": data["issued"],
            "purpose": purpose,
            **({"round": review_round} if review_round else {}),
            **({"contract": budget} if budget else {}),
        }
    if req.get("token") != stamp or req.get("confirm") is not True:
        raise ValueError("交接预览已过期，请重新检查")
    choices = req.get("accept")
    if not choices or not _refs(choices, seen):
        raise ValueError("请选择要采纳的意见")
    resolve = req.get("resolve", [])
    retain = req.get("retain", [])
    conflicts = {r["ref"] for r in rows if r["status"] == "conflict" and r["ref"] in choices}
    separable = conflicts | {r["ref"] for r in rows if r["fields"] and r["ref"] in choices}
    if (
        not _refs(resolve, conflicts)
        or set(resolve) != conflicts
        or not _refs(retain, separable if role == "assistant" else set())
    ):
        raise ValueError("请逐项处理冲突")
    decisions = req.get("fields", {})
    selected = {r["ref"]: r["fields"] for r in rows if r["ref"] in choices and r["fields"]}
    if not isinstance(decisions, dict) or set(decisions) != set(selected):
        raise ValueError("请逐项确认标记或裁切建议")
    for ref, fields in selected.items():
        actions = decisions[ref]
        if (
            not isinstance(actions, dict)
            or set(actions) != set(fields)
            or any(v not in ("local", "incoming") for v in actions.values())
        ):
            raise ValueError("请逐项确认标记或裁切建议")
    updated = dict(history.get(key, {}))
    manual = s["manual"].copy()
    staged = {name: dict(s.get(name, {})) for name in ("labels", "reviewFlags", "edits")}
    for row in rows:
        if row["ref"] not in choices:
            continue
        if row["status"] in ("stale", "duplicate"):
            raise ValueError("不能采纳重复或过期意见")
        adopted = role == "assistant" and row["ref"] not in retain
        if adopted:
            manual[str(row["i"])] = PICKS[row["vote"]]
        changes = {name: field["incoming"] for name, field in row["fields"].items()}
        actions = decisions.get(row["ref"], {})
        accepted = {k: v for k, v in changes.items() if actions[k] == "incoming"}
        if accepted:
            merge_fields(staged, row["i"], accepted)
        old = updated.get(row["ref"])
        retired = [*old.get("superseded", []), _vote_id(old)] if old else []
        if len(retired) > 128:
            raise ValueError("此照片的反馈历史已满，请另建批次")
        past = dict(old.get("pastVersions", {})) if old else {}
        if old and old.get("version"):
            past[old["version"]] = _vote_id(old)
        updated[row["ref"]] = {
            **({"superseded": retired} if retired else {}),
            **({"pastVersions": past} if past else {}),
            **({"round": review_round, "version": row["version"]} if review_round else {}),
            **({"changes": changes, "decisions": actions} if changes else {}),
            "vote": row["vote"],
            "note": row["note"],
            **{k:row[k] for k in ("rank","region") if k in row},
            "i": row["i"],
            "role": role,
            "revision": s["revision"] + 1,
            **({"triage":"reopened","priorNote":old["note"]} if old and old.get("triage")=="resolved" and role in ("client","agency") else {}),
            "adopted": adopted,
        }
    _check_limit(list(updated.values()), data.get("quota"))
    if budget:
        total = budget["used"] + sum(r["quotaDelta"] for r in rows if r["ref"] in choices)
        if total > budget["limit"]:
            raise ValueError(f"合计 {total} 张，超过合同总额，请先换出 {total - budget['limit']} 张")
    if selected:
        s.update(staged)
    s["manual"] = manual
    s["handoffVotes"] = {**history, key: updated}
    return None


def _tasks(s):
    entries = []
    groups = Counter()
    instructions = {}
    for batch, answers in s.get("handoffVotes", {}).items():
        for ref, r in answers.items():
            meaning = _vote_id(r)
            # Local comparison only. Do not expose a stable fingerprint of the note.
            item = {
                "id": token(batch, ref, meaning),
                "instruction": instructions.setdefault(meaning, len(instructions)),
                "i": r["i"],
                "role": r["role"],
                "source": batch[:8],
                "vote": r["vote"],
                "note": r["note"],
                "status": r.get("triage", "pending"),
                "priorNote": r.get("priorNote"),
                "group": r.get("group"),
            }
            groups[item["group"]] += 1
            entries.append((item, batch, ref))
    for item, _, _ in entries:
        # A replacement from a client can leave one member of the old group.
        if item["group"] and groups[item["group"]] < 2:
            item["group"] = None
    return entries


def _inbox(s):
    entries = [r for r, _, _ in _tasks(s)]
    return {"entries": entries, "open": sum(r["status"] != "resolved" for r in entries)}


def triage(s, req):
    ids = req.get("targets")
    mode = req.get("mode")
    rows = _tasks(s)
    if (
        not isinstance(ids, list)
        or not ids
        or len(ids) > 512
        or any(not isinstance(x, str) for x in ids)
        or len(set(ids)) != len(ids)
        or mode not in ("group", "split", "resolve", "reopen")
    ):
        raise ValueError("请选择意见和处理方式")
    chosen = set(ids)
    hits = [entry for entry in rows if entry[0]["id"] in chosen]
    if len(hits) != len(ids):
        raise ValueError("意见已变化，请重新选择")
    if mode == "group":
        if (
            len(ids) < 2
            or len({r["i"] for r, _, _ in hits}) != 1
            or any(r["group"] for r, _, _ in hits)
        ):
            raise ValueError("请勾选同一张照片的至少两条未归组意见")
        group = token(sorted(ids))
    if mode == "split":
        groups = {r["group"] for r, _, _ in hits}
        if len(groups) != 1 or None in groups:
            raise ValueError("请选择同一组意见")
        hits = [x for x in rows if x[0]["group"] in groups]
    # Grouping affects presentation only. A dissent must be resolved independently.
    if mode == "resolve":
        by_frame = {}
        for item, _, _ in hits:
            value = item["instruction"]
            if by_frame.setdefault(item["i"], value) != value:
                raise ValueError("同一张照片的意见、标注或调整不同，请分别处理")
        if len({x["vote"] for x, _, _ in hits}) > 1:
            raise ValueError("存在不同意见，请分别处理")
    fresh = {k: dict(v) for k, v in s["handoffVotes"].items()}
    for row, batch, ref in hits:
        changed = dict(fresh[batch][ref])
        if mode == "group":
            changed["group"] = group
        elif mode == "split":
            changed.pop("group", None)
        else:
            status = "resolved" if mode == "resolve" else "reopened"
            if (status == "resolved") == (row["status"] == "resolved"):
                raise ValueError("仅可处理待办或重开已解决意见")
            changed["triage"] = status
        fresh[batch][ref] = changed
    s["handoffVotes"] = fresh


def list_batches(p, s):
    result = []
    batches = list(_batches(p))
    retired = _retired(batches)
    scopes = {}
    plans = {}
    devices = studio_access.available(p)
    enabled = {d["id"] for d in devices if d["active"]}
    for batch, item in batches:
        # Local audit only. Never embed file names, notes or other audiences
        # into a recipient's offline package. Old approvals give no permission.
        audience = item.get("audience")
        if (
            audience
            and item["active"]
            and batch not in retired
            and (not item.get("device") or item["device"] in enabled)
        ):
            try:
                _check_approval(s, item)
            except ValueError:
                pass
            else:
                approved = set(s["brief"]["indices"]) - set(s["brief"]["forbidden"])
                scopes[audience] = sorted(
                    row["index"] for row in item["frames"].values() if row["index"] in approved
                )
        rush_info = item.get("rush") or {}
        outdated = bool(
            (item.get("audience") or rush_info or item.get("event"))
            and item["issued"] != s["revision"]
        )
        if rush_info and item["active"]:
            try:
                _check_approval(s, item)
            except ValueError:
                outdated = True
            else:
                if "schedule" in rush_info and not s.get("mediaGuard"):
                    plans.setdefault(
                        rush_info["plan"],
                        {"stamp": rush_info["plan"], "schedule": rush_info["schedule"]},
                    )
        result.append(
            {
                "batch": batch,
                "role": item["role"],
                "active": item["active"] and batch not in retired,
                "retired": batch in retired,
                **({"contract": item["contract"]} if item.get("contract") else {}),
                "device": item.get("device"),
                "blocked": bool(item.get("device") and item["device"] not in enabled),
                "audience": item.get("audience"),
                "reason": item.get("reason", ""),
                "withdrawal": item.get("withdrawal", ""),
                "outdated": outdated,
                **({"purpose": "快修预览", "due": rush_info["due"]} if rush_info else {}),
                "urgent": bool(item.get("rush")),
                **(
                    {"details": [{"ref": k, "i": r["index"]} for k, r in item["frames"].items()]}
                    if item.get("compact")
                    else {}
                ),
                "issued": item["issued"],
                "count": len(item.get("frames", {})),
                "votes": [
                    {k: v for k, v in vote.items() if k not in ("superseded", "pastVersions")}
                    for vote in s.get("handoffVotes", {}).get(batch, {}).values()
                ],
            }
        )
    return {
        "batches": result,
        "scopes": scopes,
        "devices": devices,
        "inbox": _inbox(s),
        "rushPlans": list(plans.values()),
    }


def relink(p, state, items, req):
    """Rebind only verified frames of an active proxy batch, never the entire folder."""
    from pathlib import Path

    from pixcull.studio_field import _signature

    key = req.get("batch")
    data = receipt(p, key)
    _check_approval(state, data)
    folder = req.get("folder")
    if (
        not state["root"]
        or not isinstance(folder, str)
        or not Path(folder).expanduser().is_absolute()
    ):
        raise ValueError("仅原目录项目可重联，请填写新目录的绝对路径")
    root = Path(folder).expanduser()
    if root.resolve(strict=True) != root:
        raise ValueError("目录包含链接或相对跳转，请选择实际原片目录")
    if not root.is_dir():
        raise ValueError("原片目录不可用")
    mount = root.stat()
    identity = (mount.st_dev, mount.st_ino)
    rows, approved, inspected = [], {}, {}
    links = state.get("sourceLinks", {})
    for ref, base in data["frames"].items():
        i = base["index"]
        original = items[i]
        name = original["name"]
        path = root / name
        reason = "missing"
        candidate_size = None
        try:
            if path.resolve() == path and path.is_file():
                stat = path.stat()
                signature = _signature(stat)
                inspected[path] = signature
                candidate_size = stat.st_size
                if candidate_size != original["size"] or digest(path) != base["hash"]:
                    reason = "changed"
                elif path.resolve() != path or signature != _signature(path.stat()):
                    reason = "unstable"
                elif state.get("edits", {}).get(str(i), {}) != base["recipe"]:
                    reason = "recipe"
                else:
                    link = {"folder": str(root), "signature": signature}
                    if links.get(name) == link:
                        reason = "linked"
                    else:
                        approved[ref] = link
                        reason = "match"
        except (OSError, ValueError, RuntimeError):
            reason = "unavailable"
        rows.append(
            {
                "i": i,
                "ref": ref,
                "status": reason,
                "originalBytes": original["size"],
                "candidateBytes": candidate_size,
                "recipeChanged": state.get("edits", {}).get(str(i), {}) != base["recipe"],
            }
        )
    rows.sort(key=lambda r: r["i"])
    # Recheck earlier frames after the last slow read. Names, size and volume
    # labels alone cannot prove that the same files are still mounted.
    try:
        final = root.stat()
        stable = (
            root.resolve(strict=True) == root
            and identity == (final.st_dev, final.st_ino)
            and all(
                path.resolve(strict=True) == path and _signature(path.stat()) == stamp
                for path, stamp in inspected.items()
            )
        )
    except (OSError, RuntimeError):
        stable = False
    if not stable or receipt(p, key) != data:
        raise ValueError("核对期间原片、目录或批次已变化，请重新预览重联")
    proof = token(state["id"], state["revision"], key, str(root), identity, rows, approved)
    if req["action"] == "relinkPreview":
        return {"rows": rows, "token": proof}
    if req.get("token") != proof or req.get("confirm") is not True:
        raise ValueError("原片或项目有变，请重新预览重联")
    chosen = req.get("accept")
    if not chosen or not _refs(chosen, approved):
        raise ValueError("只可重联已核对内容与配方的照片")
    state["sourceLinks"] = {
        **links,
        **{items[data["frames"][ref]["index"]]["name"]: approved[ref] for ref in chosen},
    }
    return None


def _deadline(value):
    fmt = "%Y-%m-%dT%H:%M"
    try:
        return (
            isinstance(value, str)
            and len(value) == 16
            and datetime.strptime(value, fmt).strftime(fmt) == value
        )
    except ValueError:
        return False


def rush(p, state, indices, req, source, write):
    """Local retouch preview batches. The deadline is local scheduling information only."""
    brief = state.get("brief")
    if (
        not brief
        or not brief.get("token")
        or brief.get("revision") != state["revision"]
        or not set(indices).issubset(brief["indices"])
        or set(indices) & set(brief["forbidden"])
        or set(indices) & set(brief.get("cancelled", []))
    ):
        raise ValueError("请先确认快修选区全部在当前获准清单内")
    size = req.get("size")
    due = req.get("due")
    fast = req.get("fast")
    if type(size) is not int or size not in (1, 4, 12) or len(indices) > 120:
        raise ValueError("请选择每包 1、4 或 12 张，每次最多 120 张")
    if not _deadline(due):
        raise ValueError("请填写本地截止时间")
    if (
        not isinstance(fast, list)
        or any(type(i) is not int or i not in indices for i in fast)
        or len(fast) != len(set(fast))
    ):
        raise ValueError("急件必须是选区内不重复的项目序号")
    deadlines = req.get("deadlines", [])
    if not isinstance(deadlines, list) or len(deadlines) > len(indices):
        raise ValueError("请逐张核对急件截止时间")
    overrides = {}
    for row in deadlines:
        if (
            not isinstance(row, list)
            or len(row) != 2
            or type(row[0]) is not int
            or row[0] not in indices
            or row[0] in overrides
            or not _deadline(row[1])
            or row[1] > due
        ):
            raise ValueError("独立截止时间须在总截止时间内，选区内每张只能登记一次")
        overrides[row[0]] = row[1]
    if not set(map(str, indices)).issubset(state.get("_rushSources", {})):
        raise ValueError("旧清单缺少原片核对记录，请重新批准快修范围")
    parts = []
    buckets = {}
    for i in dict.fromkeys([*fast, *overrides]):
        buckets.setdefault(overrides.get(i, due), []).append(i)
    normal = sorted(set(indices) - set(fast) - set(overrides))
    groups = [("urgent", cutoff, buckets[cutoff]) for cutoff in sorted(buckets)]
    for priority, cutoff, order in [*groups, ("standard", due, normal)]:
        for j in range(0, len(order), size):
            parts.append({"priority": priority, "indices": order[j : j + size], "due": cutoff})
    schedule = {
        "indices": sorted(indices),
        "fast": fast,
        "due": due,
        "size": size,
        "deadlines": deadlines,
    }
    stamp = token(
        "editor-preview-v2",
        state["id"],
        state["revision"],
        brief["token"],
        schedule,
        [state["_rushSources"][str(i)] for i in sorted(indices)],
    )
    saved = {
        data["rush"]["part"]: (key, data["active"])
        for key, data in _batches(p)
        if data.get("rush", {}).get("plan") == stamp
    }
    for part, record in enumerate(parts):
        key, active = saved.get(part, (None, False))
        record["state"] = ("ready" if active else "revoked") if key else "pending"
    if req["action"] == "rushPreview":
        return {"parts": parts, "stamp": stamp, "due": due}
    part = req.get("part")
    if (
        type(part) is not int
        or not 0 <= part < len(parts)
        or req.get("stamp") != stamp
        or req.get("confirm") is not True
    ):
        raise ValueError("请重新核对快修分包计划")
    batch = parts[part]
    if batch["state"] == "revoked":
        raise ValueError("快修包已停用，请重新批准")
    urgent = {
        "plan": stamp,
        "approval": brief["token"],
        "part": part,
        "due": batch["due"],
        "schedule": schedule,
        "priority": batch["priority"],
    }
    return issue(
        p,
        state,
        batch["indices"],
        "editor",
        source,
        write,
        urgent=urgent,
        repeat=saved.get(part, (None,))[0],
    )
