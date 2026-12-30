"""Local photo workspace. Files are read-only. All state lives under the active profile."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import tempfile
import threading
import uuid
from functools import lru_cache
from pathlib import Path

from pixcull import review
from pixcull.io.formats import ALL_EXTS
from pixcull.scoring.studio import DEFAULT, LEVELS, options, rank

_LOCK = threading.RLock()
_ANALYZE = threading.Lock()
MODES = ("personal", "commission")
MAX_FILE = 200 * 1024**2


def _write(file, data):
    with tempfile.NamedTemporaryFile(dir=file.parent, delete=False) as f:
        pending = Path(f.name)
        try:
            f.write(data)
            f.close()
            pending.replace(file)
        finally:
            pending.unlink(missing_ok=True)


def _json(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def _load(path):
    return json.loads(path.read_bytes())


def _base():
    from pixcull.users import user_root

    return user_root().resolve() / "studio"


def _project(uid):
    if not isinstance(uid, str) or not re.fullmatch("[0-9a-f]{32}", uid):
        raise ValueError("无效项目")
    p = _base() / uid
    if p.is_symlink() or not (p / "state.json").is_file():
        raise ValueError("未找到项目")
    return p


def _filename(name):
    if not isinstance(name, str) or len(name) > 1024 or Path(name).suffix.lower() not in ALL_EXTS:
        raise ValueError("照片格式不支持")
    for part in name.split("/"):
        review.check_name(part)
        if (
            part.startswith(".")
            or ":" in part
            or part != part.strip()
            or any(ord(c) < 32 for c in part)
        ):
            raise ValueError("照片名称不支持")
    return name


def _walk(root):
    if not root.is_dir():
        raise ValueError("目录不可用，请检查路径和磁盘权限")

    def denied(_):
        raise PermissionError("无法读取子目录")

    for parent, dirs, files in os.walk(root, onerror=denied):
        here = Path(parent)
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not (here / d).is_symlink())
        for name in sorted(files):
            f = here / name
            if (
                not name.startswith(".")
                and f.suffix.lower() in ALL_EXTS
                and f.is_file()
                and not f.is_symlink()
            ):
                st = f.stat()
                yield {
                    "name": f.relative_to(root).as_posix(),
                    "size": st.st_size,
                    "time": str(st.st_mtime_ns),
                }


def _inventory(items):
    rows = {}
    for item in items:
        name = _filename(item["name"])
        if review.key(name) in rows:
            raise ValueError("文件名冲突，请保留各机位的子目录")
        size = item["size"]
        if type(size) is not int or size < 0:
            raise ValueError("无效文件大小")
        rows[review.key(name)] = {"name": name, "size": size, "time": str(item["time"])}
    if not rows:
        raise ValueError("目录中没有支持的照片")
    return list(rows.values())


def _save(p, state):
    _write(p / "state.json", _json(state))


def create(mode, folder=None, uploads=None, *, fresh=False):
    if mode not in MODES:
        raise ValueError("无效项目类型")
    root = None
    if folder:
        root = Path(folder).expanduser().resolve(strict=True)
        if not Path(folder).expanduser().is_absolute():
            raise ValueError("请输入绝对目录")
        files = (
            []
            if fresh
            else sorted(
                _base().glob("*/state.json"), key=lambda f: f.stat().st_mtime_ns, reverse=True
            )
        )
        for file in files:
            if file.parent.is_symlink():
                continue
            try:
                state = _load(file)
            except (OSError, ValueError):
                continue
            if state.get("root") == str(root) and state.get("mode") == mode:
                return state["id"]
        items = _inventory(_walk(root))
    else:
        items = _inventory(uploads or [])
        if any(not 0 < r["size"] <= MAX_FILE for r in items):
            raise ValueError("拖入的照片需在 0 至 200 MiB 之间，大文件请从原目录打开")
    p = _base() / uuid.uuid4().hex
    p.mkdir(mode=0o700, parents=True)
    if not root:
        (p / "input").mkdir()
    (p / "measurements").mkdir()
    _write(p / "inventory.json", _json(items))
    state = {
        "id": p.name,
        "title": root.name if root else items[0]["name"].split("/")[0],
        "mode": mode,
        "root": str(root) if root else None,
        "total": len(items),
        "revision": 0,
        "settings": DEFAULT,
        "manual": {},
        "subjects": {},
        "history": [],
        "applied": False,
        "prompt": len(items) >= 150,
        "task": None,
        "charged": 0,
    }
    _save(p, state)
    return p.name


def _source(p, state, item):
    source = Path(state["root"]) if state["root"] else p / "input"
    path = source / _filename(item["name"])
    if path.resolve() != path or not path.is_file():
        raise ValueError("原片缺失或路径已更改，请重新连接目录")
    st = path.stat()
    if st.st_size != item["size"] or (state["root"] and str(st.st_mtime_ns) != item["time"]):
        raise ValueError("原片已变更，请新建项目，避免沿用旧判决")
    return path


def upload(uid, index, data):
    p = _project(uid)
    with _LOCK:
        state = _load(p / "state.json")
        items = _load(p / "inventory.json")
        if state["root"] or not 0 <= index < len(items) or len(data) != items[index]["size"]:
            raise ValueError("文件和导入清单不一致")
        path = p / "input" / _filename(items[index]["name"])
        if path.resolve() != path:
            raise ValueError("无效路径")
        path.parent.mkdir(exist_ok=True, parents=True)
        if path.exists():
            if review.digest(path) != hashlib.sha256(data).hexdigest():
                raise ValueError("重名文件内容有变，请另建项目")
            return
        _write(path, data)


@lru_cache(maxsize=8)
def _catalog(file, mtime):
    return _load(file)


@lru_cache(maxsize=128)
def _thumb(path, stamp):
    return _image(path, 420)


def _image(path, side):
    from pixcull.io.loader import load_image_for_display
    from pixcull.io.studio_preview import load_preview

    img = (
        load_image_for_display(path, max_side=side)
        if side > 420
        else load_preview(path, max_side=side)
    )
    if img is None:
        raise ValueError("无法生成预览")
    stream = io.BytesIO()
    img.convert("RGB").save(stream, format="JPEG", quality=88)
    return stream.getvalue()


def source_for(uid, index):
    p = _project(uid)
    inv = p / "inventory.json"
    items = _catalog(inv, inv.stat().st_mtime_ns)
    if not 0 <= index < len(items):
        raise ValueError("照片不存在")
    state = _load(p / "state.json")
    return _source(p, state, items[index])


def image(uid, index, large):
    source = source_for(uid, index)
    if large:
        from pixcull.studio_edit import jpeg

        recipe = _load(_project(uid) / "state.json").get("edits", {}).get(str(index), {})
        if recipe and large != "original":
            return jpeg(source, recipe, 65535 if large == "full" else 4096)
        return _image(source, 65535 if large == "full" else 4096)
    return _thumb(source, source.stat().st_mtime_ns)


def metadata(uid, index):
    from PIL import Image

    from pixcull.io.loader import load_image

    path = source_for(uid, index)
    img = load_image(path, max_side=720)
    if img is None:
        raise ValueError("没有可用预览")
    result = {"histogram": img.convert("L").histogram(), "camera": ""}
    try:
        with Image.open(path) as original:
            exif = original.getexif()
            result["camera"] = str(exif.get(0x0110, ""))
            result["size"] = list(original.size)
            result["time"] = str(exif.get(0x0132, ""))
    except (OSError, ValueError):
        pass
    return result


def _public(s):
    return {
        k: s[k]
        for k in (
            "id",
            "title",
            "mode",
            "total",
            "revision",
            "applied",
            "prompt",
            "task",
            "settings",
        )
    }


def recent():
    base = _base()
    if not base.exists():
        return []
    result = []
    for file in sorted(base.glob("*/state.json"), key=lambda f: f.stat().st_mtime, reverse=True):
        if file.parent.is_symlink():
            continue
        try:
            state = _load(file)
            item = _public(state)
            item["directory"] = bool(state["root"])
            item["paused"] = bool(state.get("draft"))
            item["done"] = len(list((file.parent / "measurements").glob("*.json")))
            result.append(item)
        except (OSError, KeyError, ValueError):
            continue
    return result[:30]


def _rows(p, s, items):
    existing = {f.name for f in (p / "measurements").glob("*.json")}
    rows = []
    for i, item in enumerate(items):
        f = p / "measurements" / f"{i}.json"
        row = {
            "name": item["name"],
            "manual": s["manual"].get(str(i)),
            "subject": s["subjects"].get(str(i)),
            "recipe": s.get("edits", {}).get(str(i), {}),
            "tag": s.get("labels", {}).get(str(i)),
        }
        if f.name in existing:
            row.update(_load(f))
        rows.append(row)
    return rows


def _view(p, s, items):
    rows = _rows(p, s, items)
    result = _public(s)
    if s.get("draft"):
        result["draft"] = s["draft"]
    result.update(
        directory=bool(s["root"]),
        canUndo=bool(s["history"]),
        rows=rows,
        done=sum("metrics" in r for r in rows),
    )
    if not s["root"]:
        result["missing"] = [
            i for i, item in enumerate(items) if not (p / "input" / item["name"]).is_file()
        ]
        if result["missing"]:
            result["pending_files"] = {i: items[i] for i in result["missing"]}
    if s["applied"]:
        result["summary"] = rank(rows, s["settings"], s.get("levels", LEVELS))
        result["output"] = str(p / "output")
    else:
        for row in rows:
            row["selected"] = row["manual"] == "keep"
    for r in rows:
        if r["tag"]:
            r["label"] = r["tag"]
    from pixcull.scoring import studio_calibration, studio_groups

    result["calibration"] = studio_calibration.evidence(rows, s.get("annotations", {}))
    result["annotations"] = s.get("annotations", {})
    result["pairs"] = s.get("pairs", [])
    result["group_level"] = s.get("group_level", 0)
    if result["group_level"] and (p / "signatures.json").exists():
        signatures = _load(p / "signatures.json")
        if len(signatures) == len(rows):
            tagged = [r | {"signature": f} for r, f in zip(rows, signatures, strict=True)]
            result["groups"] = studio_groups.groups(
                tagged, result["group_level"], s.get("split", [])
            )
    return result


def _sync_scores(p, s, payload):
    # Never discard an external edit. Hide the old generated table on undo,
    # preserving the last copy for recovery.
    table = p / "output" / "scores.csv"
    if table.is_symlink() or table.parent.is_symlink():
        raise ValueError("复核文件路径异常")
    if table.exists() and review.digest(table) != s.get("scores_sha"):
        raise ValueError("复核表已在外部改变，请先备份并恢复原表")
    if payload is None:
        if table.exists():
            table.replace(p / "previous-scores.csv")
        s.pop("scores_sha", None)
    else:
        _write(table, payload)
        s["scores_sha"] = hashlib.sha256(payload).hexdigest()


def _publish(p, s, items):
    view = _view(p, s, items)
    if s["applied"]:
        output = p / "output"
        output.mkdir(exist_ok=True)
        data = io.StringIO(newline="")
        writer = csv.writer(data)
        writer.writerow(
            [
                "filename",
                "path",
                "decision",
                "score_final",
                "flags",
                "scene",
                "studio_mark",
                "manual",
            ]
        )
        for row, item in zip(view["rows"], items, strict=True):
            path = _source(p, s, item)
            decision = row["manual"] or ("keep" if row["selected"] else "maybe")
            writer.writerow(
                [
                    item["name"],
                    path,
                    decision,
                    row["score"],
                    "|".join(row["issues"]),
                    view["summary"]["profile"],
                    row["label"],
                    row["manual"],
                ]
            )
        _sync_scores(p, s, data.getvalue().encode())
    else:
        _sync_scores(p, s, None)
    _save(p, s)
    return view


@lru_cache(maxsize=1)
def _detector():
    from pixcull.detectors.face import FaceDetector

    return FaceDetector()


def _existing_marks(source):
    from pixcull.io.xmp import read_sidecar_any, read_xmp, sidecar_path

    tag = read_sidecar_any(source)
    if not tag.get("source"):
        tag = read_xmp(source, "darktable")
    flags = []
    for style in ("lightroom", "darktable"):
        path = sidecar_path(source, style)
        if path.is_file() and not path.is_symlink():
            match = re.search(
                r"""(?:xmp|crs):Pick(?:\s*=\s*['"]|>)(-?1)\b""",
                path.read_text(encoding="utf8", errors="replace"),
            )
            if match:
                flags.append("⚑" if match[1] == "1" else "拒绝")
    original = " ".join(str(v) for v in (tag.get("rating"), tag.get("color_label"), *flags) if v)
    return original


def _measurement(source):
    from pixcull.scoring.studio import measure

    return {"metrics": measure(source, _detector()), "original": _existing_marks(source)}


def _step(p, task):
    with _ANALYZE:
        s = _load(p / "state.json")
        if not task or task != s["task"]:
            raise ValueError("任务已暂停，请重新打开项目")
        # A quota or publication error should leave the project editable.
        # Preserve measurements and discard only the failed proposal.
        try:
            return _advance(p, s)
        except Exception:
            s = _load(p / "state.json")
            if s["task"] == task:
                s["task"] = None
                s.pop("pending", None)
                s["revision"] += 1
                _save(p, s)
            raise


def _advance(p, s):
    from pixcull.license import check_quota, increment_usage

    items = _load(p / "inventory.json")
    done = {f.name for f in (p / "measurements").glob("*.json")}
    remaining = [i for i in range(len(items)) if f"{i}.json" not in done]
    chunk = remaining[:12]
    if not s["root"] and any(not (p / "input" / items[i]["name"]).exists() for i in chunk):
        raise ValueError("请重新拖入原批次，补齐未导入的照片")
    if s["charged"] < len(items):
        count = len(items) - s["charged"]
        ok, message = check_quota(count)
        if not ok:
            raise ValueError(message)
        increment_usage(count)
        s["charged"] = len(items)
        _save(p, s)
    for i in chunk:
        source = _source(p, s, items[i])
        try:
            rec = _measurement(source)
        except (ValueError, OSError, RuntimeError):
            rec = {"metrics": {"error": "无法测量"}}
        _write(p / "measurements" / f"{i}.json", _json(rec))
    if len(remaining) > len(chunk):
        return {"done": len(items) - len(remaining) + len(chunk)}
    s["task"] = None
    s["history"] = (s["history"] + [_snapshot(s)])[-32:]
    s["settings"] = s.pop("pending")
    s["applied"] = True
    s["revision"] += 1
    return _publish(p, s, items)


def _indices(request, n):
    keys = request["indices"]
    if (
        not isinstance(keys, list)
        or not keys
        or any(type(i) is not int or not 0 <= i < n for i in keys)
    ):
        raise ValueError("请选择有效照片")
    return list(dict.fromkeys(keys))


def _extra(p, s, items, request):
    from pixcull import studio_edit
    from pixcull.scoring import studio_calibration, studio_groups

    action = request["action"]

    def source(i):
        return _source(p, s, items[i])

    if action == "preview":
        if not s["applied"]:
            raise ValueError("尚未完成初次检测")
        old = _view(p, s, items)["rows"]
        new = _view(p, s | {"settings": options(request["settings"], len(items))}, items)["rows"]
        return {
            k: [a["name"] for a, b in zip(old, new, strict=True) if fn(a, b)]
            for k, fn in {
                "added": lambda a, b: b["selected"] and not a["selected"],
                "removed": lambda a, b: a["selected"] and not b["selected"],
                "changed": lambda a, b: a["label"] != b["label"] or a["checks"] != b["checks"],
            }.items()
        }
    if action == "organize":
        level = request["level"]
        if type(level) is not int or level not in (1, 2, 3):
            raise ValueError("分组参数错误")
        for i in range(len(items)):
            source(i)
        evidence = p / "signatures.json"
        if not evidence.exists() or len(_load(evidence)) != len(items):
            _write(evidence, _json(list(studio_groups.scan(items, source, _rows(p, s, items)))))
        s["group_level"] = level
        return
    if action == "calibrate":
        scores = studio_calibration.evidence(_rows(p, s, items), s.get("annotations", {}))
        if request.get("reset"):
            s["levels"] = LEVELS
        elif not any(v["adopted"] for v in scores.values()):
            raise ValueError("有效标注或跨场次验证增益不足，保留原阈值")
        else:
            s["levels"] = {k: v["levels"] for k, v in scores.items()}
        return
    indices = _indices(request, len(items))
    if action == "export":
        return studio_edit.export(
            p,
            ((items[i]["name"], source(i), s.get("edits", {}).get(str(i), {})) for i in indices),
            request["kind"],
            request["side"],
        )
    if action == "split":
        s["split"] = sorted(set(s.get("split", [])) | set(indices))
    elif action == "annotation":
        import copy

        if len(indices) != 1 or not s["applied"]:
            raise ValueError("请选择一张已检测照片")
        i = str(indices[0])
        key = request["key"]
        risk = request["risk"]
        shoot = request["shoot"]
        if (
            key not in LEVELS
            or type(risk) not in (bool, type(None))
            or not isinstance(shoot, str)
            or not (1 <= len(shoot.strip()) <= 64)
        ):
            raise ValueError("请填写拍摄场次和明确判断")
        person = s["subjects"].get(i)
        if key in ("eyes", "blur") and risk is not None and person is None:
            raise ValueError("请先点击待标注的人脸")
        labels = copy.deepcopy(s.get("annotations", {}))
        entry = labels.setdefault(i, {})
        if risk is None:
            entry.pop(key, None)
        else:
            entry[key] = {"risk": risk, "shoot": shoot.strip(), "person": person}
        s["annotations"] = labels
    elif action == "pair":
        choice = request["value"]
        if not 2 <= len(indices) <= 4 or choice not in (
            "both",
            "neither",
            "different",
            "preferred",
        ):
            raise ValueError("无效比片结果")
        if choice == "preferred" and (
            type(request["winner"]) is not int or request["winner"] not in indices
        ):
            raise ValueError("优先项无效")
        s["pairs"] = (
            s.get("pairs", [])
            + [
                {
                    "indices": indices,
                    "choice": choice,
                    "winner": request["winner"] if choice == "preferred" else None,
                }
            ]
        )[-200:]
        if choice != "different":
            manual = s["manual"].copy()
            for i in indices:
                if choice == "preferred" and i != request["winner"]:
                    continue
                if manual.get(str(i)) == "keep" and choice == "neither":
                    raise ValueError("请先解除人工锁片")
                manual[str(i)] = "cull" if choice == "neither" else "keep"
            s["manual"] = manual
    elif action in ("label", "edit"):
        key = "edits" if action == "edit" else "labels"
        value = request["value"]
        if action == "edit":
            studio_edit.validate(value)
        elif value not in (
            None,
            "★",
            "★★",
            "★★★",
            "★★★★",
            "★★★★★",
            "Red",
            "Yellow",
            "Green",
            "Blue",
            "Purple",
            "⚑",
            "拒绝",
        ):
            raise ValueError("无效标记")
        updated = s.get(key, {}).copy()
        for i in indices:
            source(i)
            if value:
                updated[str(i)] = value
            else:
                updated.pop(str(i), None)
        s[key] = updated
    else:
        raise ValueError("无效操作")


def _snapshot(s):
    return {
        k: s.get(k, default)
        for k, default in (
            ("manual", {}),
            ("subjects", {}),
            ("applied", False),
            ("settings", DEFAULT),
            ("edits", {}),
            ("labels", {}),
            ("annotations", {}),
            ("levels", LEVELS),
            ("pairs", []),
            ("group_level", 0),
            ("split", []),
        )
    }


def render_preview(req):
    from pixcull.studio_edit import jpeg

    i = _indices(req, 10**9)[0]
    path = source_for(req["id"], i)
    return jpeg(path, req["value"], 1600)


def _change(p, s, items, request):
    action = request["action"]
    if request.get("revision") != s["revision"]:
        raise ValueError("项目已在其他窗口更新，请重新打开")
    if action == "dismiss":
        s["prompt"] = False
        _save(p, s)
        return {}
    if action == "pause":
        if not request.get("task") or request["task"] != s["task"]:
            raise ValueError("任务已更改")
        s["task"] = None
        s["draft"] = s.pop("pending")
        s["revision"] += 1
        _save(p, s)
        return _view(p, s, items)
    if s["task"]:
        raise ValueError("请先暂停检测")
    if action == "rescan":
        if not s["root"]:
            raise ValueError("拖入项目请重新拖入原批次")
        fresh = _inventory(_walk(Path(s["root"])))
        by_name = {r["name"]: r for r in fresh}
        if any(by_name.get(r["name"]) != r for r in items):
            raise ValueError("原片已被移动或替换，请重新连接原目录或新建项目")
        old = {r["name"] for r in items}
        added = [r for r in fresh if r["name"] not in old]
        if not added:
            return _view(p, s, items)
        items += added
        s.update(
            total=len(items), applied=False, history=[], group_level=0, prompt=len(added) >= 150
        )
        # Publish the inventory and revision together below.
    elif action == "undo":
        if not s["history"]:
            raise ValueError("没有可撤销的操作")
        s.update(s["history"].pop())
    else:
        before = _snapshot(s)
        if action == "start":
            cfg = options(request["settings"], len(items))
            locks = sum(v == "keep" for v in s["manual"].values())
            if cfg["select"] and cfg["count"] is not None and locks > cfg["count"]:
                raise ValueError("人工保留已超过数量上限")
            s.pop("draft", None)
            s.update(pending=cfg, task=uuid.uuid4().hex, prompt=False)
        elif action in ("manual", "subject"):
            indices = request["indices"]
            if not isinstance(indices, list) or not indices:
                raise ValueError("请先选照片")
            field = "manual" if action == "manual" else "subjects"
            updated = s[field].copy()
            for i in indices:
                if type(i) is not int or not 0 <= i < len(items):
                    raise ValueError("选择越界")
                value = request["value"]
                if value is None:
                    updated.pop(str(i), None)
                else:
                    if action == "manual" and value not in ("keep", "maybe", "cull"):
                        raise ValueError("未知判决")
                    if action == "subject":
                        rec = _load(p / "measurements" / f"{i}.json")
                        if type(value) is not int or not 0 <= value < len(
                            rec["metrics"].get("people") or []
                        ):
                            raise ValueError("没有对应人脸")
                    updated[str(i)] = value
            s[field] = updated
        else:
            result = _extra(p, s, items, request)
            if result is not None:
                return result
        if action != "start":
            s["history"] = (s["history"] + [before])[-32:]
    s["revision"] += 1
    if action == "start":
        _save(p, s)
        return {"task": s["task"], "revision": s["revision"]}
    if action == "rescan":
        previous = (p / "inventory.json").read_bytes()
        _write(p / "inventory.json", _json(items))
        try:
            return _publish(p, s, items)
        except Exception:
            _write(p / "inventory.json", previous)
            raise
    return _publish(p, s, items)


def audit(folder):
    from pixcull import assets, operations
    from pixcull.cli import _run_path_map

    root = Path(folder).expanduser().resolve(strict=True)
    if not root.is_dir() or not (root / "scores.csv").is_file():
        raise ValueError("请选择包含 scores.csv 的复核目录")
    if root.name == "output" and root.parent.parent == _base():
        project = _project(root.parent.name)
        state = _load(project / "state.json")
        if not state["applied"] or state.get("scores_sha") != review.digest(root / "scores.csv"):
            raise ValueError("复核表已在外部改变，请检查记录")
        for item in _load(project / "inventory.json"):
            _source(project, state, item)
    if (root / assets.DB).exists():
        return operations.check(root)
    paths = _run_path_map(root)
    if any("/" in filename for filename in paths):
        # Disambiguated multi-camera names need the same path validation as
        # registration. No persistent registration or approval is created here.
        sources = list(assets._sources(root))
        common = Path(os.path.commonpath([c[0].parent for _, c, _ in sources])).resolve()
        inventory, paths = assets._bind(sources, common, {})
        report = review.review(root, paths, assets=inventory)
        for r in report["rows"]:
            r.pop("photo_id", None)
            r.pop("output_name", None)
        return report
    return review.review(root, paths, hashes=True)


def command(request):
    action = request["action"]
    if action == "info":
        return metadata(request["id"], request["index"])
    if action == "audit":
        return audit(request["folder"])
    if action == "step":
        return _step(_project(request["id"]), request["task"])
    with _LOCK:
        if action == "delivery":
            from pixcull.studio_delivery import check

            return check(_base(), request, _walk, _write)
        if action == "recent":
            return recent()
        if action == "create":
            return {
                "id": create(
                    request["mode"],
                    request.get("folder"),
                    request.get("uploads"),
                    fresh=request.get("fresh") is True,
                )
            }
        p = _project(request["id"])
        with _ANALYZE:
            state = _load(p / "state.json")
            items = _load(p / "inventory.json")
            if action == "open":
                return _view(p, state, items)
            return _change(p, state, items, request)
