"""Portable, read-only decisions snapshot. Restore only into an untouched project."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from pixcull import studio, studio_edit
from pixcull.studio_exchange import FLAGS, PROPOSALS, current_fields
from pixcull.studio_field import _signature
from pixcull.studio_proof import digest, token

_SCHEMA = "pixcull.catalog.v1"
_MARKS = PROPOSALS["assistant"]["mark"] | {"Red", "Yellow", "Green", "Blue", "Purple"}
_FIELDS = {"name", "sha256", "manual", "mark", "flag", "recipe"}
_LIMIT = 6 * 1024**2


def _check(row):
    if not isinstance(row, dict) or set(row) != _FIELDS:
        raise ValueError("字段不完整")
    if row["manual"] not in (None, "keep", "maybe", "cull"):
        raise ValueError("判片无效")
    if not isinstance(row["mark"], str) or row["mark"] not in _MARKS:
        raise ValueError("星级或色标无效")
    if not isinstance(row["flag"], str) or row["flag"] not in FLAGS | {"clear"}:
        raise ValueError("旗标无效")
    try:
        studio_edit.validate(row["recipe"])
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError("配方无效") from exc


def _binding(req):
    p = studio._project(req["id"])
    state = studio._load(p / "state.json")
    items = studio._load(p / "inventory.json")
    if (
        type(req.get("revision")) is not int
        or state["revision"] != req["revision"]
        or state["task"]
        or state["id"] != p.name
    ):
        raise ValueError("请先结束当前任务并重新打开项目")
    studio._check_media_guard(state)
    if state.get("brief") or state.get("night") or state.get("sourceLinks"):
        raise ValueError("此项目含交付限制、星野分组或重联记录，不支持精简迁移")
    return p, state, items


def _write_once(p, state):
    # Only a single state file changes. An interrupted staging write is never a project.
    with tempfile.NamedTemporaryFile(prefix=".migrate-", dir=p, delete=False) as f:
        staged = Path(f.name)
        try:
            payload = studio._json(state)
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            if staged.read_bytes() != payload:
                raise ValueError("写入核对失败，原项目保持不变")
            os.replace(staged, p / "state.json")
        finally:
            staged.unlink(missing_ok=True)


def _summary(rows):
    return {
        "files": len(rows),
        "decisions": sum(r["manual"] is not None for r in rows),
        "edits": sum(bool(r["recipe"]) for r in rows),
        "marks": sum(r["mark"] != "clear" or r["flag"] != "clear" for r in rows),
    }


def _review(raw, current):
    # Keep the exact serialized payload across the JS bridge (including integral floats).
    if not isinstance(raw, str) or len(raw.encode()) > _LIMIT:
        raise ValueError("请选择不超过 6 MiB 的快照")

    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("重复字段")
        return result

    def invalid_number(_):
        raise ValueError("无效数字")

    try:
        bundle = json.loads(raw, object_pairs_hook=unique, parse_constant=invalid_number)
    except (RecursionError, ValueError) as exc:
        raise ValueError("快照格式损坏，请从原项目重新下载") from exc
    if (
        not isinstance(bundle, dict)
        or set(bundle) != {"schema", "hash", "entries"}
        or bundle["schema"] != _SCHEMA
        or not isinstance(bundle["entries"], list)
    ):
        raise ValueError("不支持的快照版本或字段")
    incoming = bundle["entries"]
    errors = []
    if len(incoming) != len(current):
        errors.append("快照与本项目的文件数不同")
    if bundle["hash"] != token(_SCHEMA, incoming):
        errors.append("快照校验值不匹配")
    expected = {row["name"]: i for i, row in enumerate(current)}
    restored = {}
    for number, row in enumerate(incoming, 1):
        try:
            _check(row)
            name = row["name"]
            if not isinstance(name, str) or name not in expected:
                raise ValueError("相对文件名不符")
            i = expected[name]
            if i in restored:
                raise ValueError("重复照片")
            if row["sha256"] != current[i]["sha256"]:
                raise ValueError("同名照片内容不同")
            restored[i] = row
        except ValueError as exc:
            errors.append(f"第 {number} 项 · {exc}")
    return errors, [restored[i] for i in sorted(restored)]


def handle(req):
    with studio._LOCK:
        p, s, items = _binding(req)
        binding = token(s, items)
    rows, signatures = [], []
    for i, item in enumerate(items):
        key = str(i)
        src = studio._source(p, s, item)
        signatures.append(_signature(src.stat()))
        fields = current_fields(s, i)
        row = {
            "name": item["name"],
            "sha256": digest(src),
            "manual": s["manual"].get(key),
            "mark": fields["mark"],
            "flag": fields["flag"],
            "recipe": s.get("edits", {}).get(key, {}),
        }
        _check(row)
        rows.append(row)
    action = req["action"]
    if action != "catalogExport":
        errors, proposed = _review(req.get("snapshot"), rows)
        stamp = token(p.name, binding, rows, proposed)
        if (
            s["revision"]
            or s["applied"]
            or s["history"]
            or any(
                s.get(k)
                for k in ("manual", "edits", "labels", "reviewFlags", "annotations", "handoffVotes")
            )
        ):
            errors.append("本项目已有记录，仅可只读比较。请另建空白项目恢复。")
    with studio._LOCK, studio._project_writer(p, enabled=action == "catalogApply"):
        path, state, now = _binding(req)
        if (
            path != p
            or token(state, now) != binding
            or any(
                _signature(studio._source(p, state, item).stat()) != signature
                for item, signature in zip(items, signatures, strict=True)
            )
        ):
            raise ValueError("核对期间项目或原片有变，请重试")
        if action == "catalogExport":
            raw = json.dumps(
                {"schema": _SCHEMA, "hash": token(_SCHEMA, rows), "entries": rows},
                ensure_ascii=False,
                allow_nan=False,
                indent=2,
            )
            if len(raw.encode()) > _LIMIT:
                raise ValueError("快照超出 6 MiB 限制")
            return {"snapshot": raw, **_summary(rows)}
        if action == "catalogReview":
            return {"issues": errors, "stamp": stamp if not errors else None, **_summary(proposed)}
        if (
            action != "catalogApply"
            or errors
            or req.get("confirm") is not True
            or req.get("stamp") != stamp
        ):
            raise ValueError("尚未通过核对或版本变化，未恢复")
        state["history"] = [studio._snapshot(state)]
        for field, target, blank in (
            ("manual", "manual", None),
            ("mark", "labels", "clear"),
            ("flag", "reviewFlags", "clear"),
            ("recipe", "edits", {}),
        ):
            state[target] = {
                str(i): row[field] for i, row in enumerate(proposed) if row[field] != blank
            }
        state["revision"] += 1
        view = studio._view(p, state, now)
        _write_once(p, state)
        return view


def _comparison_source(uid, revision):
    """Only read catalog metadata. Avoid rendering, opening media or migrating in place."""
    p = studio._project(uid)
    files = (p / "state.json", p / "inventory.json")
    if any(f.is_symlink() or not f.is_file() for f in files):
        raise ValueError("项目缺少完整的本机目录记录")
    signatures = {f: _signature(f.stat()) for f in files}
    try:
        state, raw = (studio._load(f) for f in files)
        if (
            not isinstance(state, dict)
            or state.get("id") != uid
            or type(revision) is not int
            or type(state.get("revision")) is not int
            or revision != state["revision"]
            or state.get("task")
        ):
            raise ValueError("请选择已停止检测的项目并刷新版本")
        if not isinstance(raw, list) or state.get("total") != len(raw):
            raise ValueError("照片目录与记录数量不一致")
        items = studio._inventory(raw)
    except (TypeError, KeyError, AttributeError, RecursionError, json.JSONDecodeError):
        raise ValueError("项目目录无法解析，旧项目未修改") from None
    return state, items, signatures


def _comparison_rows(state, items, side, problems):
    fields = {}
    for field, title in (
        ("manual", "判片"),
        ("labels", "标记"),
        ("reviewFlags", "旗标"),
        ("edits", "配方"),
    ):
        values = state.get(field, {})
        if not isinstance(values, dict):
            problems.append(f"{side} · {title}记录损坏")
            values = {}
        if any(
            not k.isascii()
            or not k.isdecimal()
            or len(k) > 10
            or str(int(k)) != k
            or int(k) >= len(items)
            for k in values
        ):
            problems.append(f"{side} · {title}含越界记录")
        fields[field] = values

    rows = {}
    names = {None: "未判", "keep": "保留", "maybe": "待定", "cull": "淘汰"}
    for i, item in enumerate(items):
        key = str(i)
        manual = fields["manual"].get(key)
        tag = fields["labels"].get(key, "clear")
        flag = fields["reviewFlags"].get(key, "clear")
        recipe = fields["edits"].get(key, {})
        if not isinstance(tag, str) or tag not in _MARKS | FLAGS:
            problems.append(f"{side}第 {i + 1} 张 · 星级或色标损坏")
            tag = "无效"
        if tag in FLAGS:
            if flag == "clear":
                flag = tag
            tag = "clear"
        if not isinstance(flag, str) or flag not in FLAGS | {"clear"}:
            problems.append(f"{side}第 {i + 1} 张 · 旗标损坏")
            flag = "无效"
        if manual not in (None, "keep", "maybe", "cull"):
            problems.append(f"{side}第 {i + 1} 张 · 判片损坏")
            manual = "无效"
        try:
            studio_edit.validate(recipe)
            changes = token(recipe) if recipe else None
        except (ValueError, TypeError, OverflowError, RecursionError):
            problems.append(f"{side}第 {i + 1} 张 · 配方损坏")
            changes = "无效"
        rows[item["name"]] = (
            i + 1,
            (item["size"], item["time"]),
            names.get(manual, "无效"),
            tag if tag != "clear" else "无标记",
            flag if flag != "clear" else "无旗标",
            changes,
        )
    return rows


def compare_projects(req):
    old_id, uid = req.get("prior"), req.get("id")
    if old_id == uid:
        raise ValueError("请选择另一份项目")
    problems, differences = [], []
    prior, before, left = _comparison_source(old_id, req.get("priorRevision"))
    state, now, right = _comparison_source(uid, req.get("revision"))
    old = _comparison_rows(prior, before, "旧项目", problems)
    new = _comparison_rows(state, now, "当前项目", problems)
    for name in dict.fromkeys([*old, *new]):
        a, b = old.get(name), new.get(name)
        if not a or not b:
            reason = ["仅旧项目有记录" if a else "仅当前项目有记录"]
        elif a[1] != b[1]:
            reason = ["大小或时间不同，跳过判片对比"]
        else:
            reason = [
                f"{title} · {a[j]} → {b[j]}"
                for j, title in enumerate(("判片", "标记", "旗标"), 2)
                if a[j] != b[j]
            ]
            if a[5] != b[5]:
                reason.append("配方不同" if a[5] and b[5] else "移除配方" if a[5] else "新增配方")
        if reason:
            differences.append(
                {"old": a[0] if a else None, "current": b[0] if b else None, "changes": reason}
            )
    if (
        any(_signature(f.stat()) != v for f, v in (left | right).items())
        or studio._project(uid) / "state.json" not in right
        or studio._project(old_id) / "state.json" not in left
    ):
        raise ValueError("项目记录已变化，请重新核对")
    return {
        "priorFiles": len(old),
        "currentFiles": len(new),
        "issues": problems,
        "differences": differences,
    }
