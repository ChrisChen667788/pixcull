"""Local photo workspace. Files are read-only. All state lives under the active profile."""

from __future__ import annotations

import atexit
import csv
import errno
import hashlib
import io
import json
import os
import re
import stat
import tempfile
import threading
import time
import uuid
from collections import OrderedDict, deque
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path

from pixcull import review, studio_night
from pixcull.io.formats import ALL_EXTS
from pixcull.scoring.studio import DEFAULT, LEVELS, options, rank
from pixcull.studio_resources import SlotCancelledError, SlotTimeoutError, budget, disk_low, rest_ms

_LOCK = threading.RLock()
_ANALYZE = threading.Lock()
_PREVIEWS = {}
_PREVIEW_CHECK = ContextVar("preview_check", default=None)
MODES = ("personal", "commission")
MAX_FILE = 200 * 1024**2


def _write(file, data):
    prefix = ".pixcull-state-" if file.name == "state.json" else ".pixcull-write-"
    with tempfile.NamedTemporaryFile(
        dir=file.parent, prefix=prefix, suffix=".pending", delete=False
    ) as f:
        pending = Path(f.name)
        try:
            if f.write(data) != len(data):
                raise OSError(errno.EIO, "暂存内容未写完整")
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


@contextmanager
def _project_writer(p, *, enabled=True):
    """Coordinate independent local Studio processes, even across state.json swaps.

    On POSIX the directory inode survives atomic replacement and closing the
    descriptor (including a crash) frees the lock. Readers may still open the
    last complete snapshot. Do not keep the lock during migration preflight.
    """
    if not enabled or os.name != "posix":
        yield
        return
    import fcntl

    fd = os.open(p, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("另一个工作台正在写入此项目。完成后请重新打开并核对。") from None
        if not os.path.samestat(os.fstat(fd), p.stat(follow_symlinks=False)):
            raise ValueError("项目目录已更换，请重新打开")
        yield
    finally:
        os.close(fd)


def _save(p, state):
    _write(p / "state.json", _json(state))


class CardProjectConflictError(ValueError):
    """The current preflight is valid but cannot inherit an earlier project's decisions."""


def create(mode, folder=None, uploads=None, *, fresh=False, preflight=None):
    if mode not in MODES:
        raise ValueError("无效项目类型")
    root = None
    card_volume = None
    if folder:
        root = Path(folder).expanduser().resolve(strict=True)
        if not Path(folder).expanduser().is_absolute():
            raise ValueError("请输入绝对目录")
        if preflight is not None:
            from pixcull import studio_cards

            items = _inventory(_walk(root))
            card_volume, items = studio_cards.verify(preflight, root, items)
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
                if preflight is not None:
                    if (
                        state.get("cardVolume") != card_volume
                        or _load(file.parent / "inventory.json") != items
                    ):
                        raise CardProjectConflictError(
                            "旧项目与预检来源不一致或缺少核验记录，请勾选另建项目以保留原记录"
                        )
                elif state.get("cardChecked"):
                    from pixcull import studio_cards

                    studio_cards.check_project(root, state)
                    for known in _load(file.parent / "inventory.json"):
                        if "sourceStamp" not in known:
                            raise ValueError("项目缺少预检记录，请另建项目")
                        _source(file.parent, state, known)
                return state["id"]
        if preflight is None:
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
    if root and preflight is not None:
        state["cardChecked"] = True
        state["cardVolume"] = card_volume
    _save(p, state)
    return p.name


def _source(p, state, item, *, with_stat=False):
    link = state.get("sourceLinks", {}).get(item["name"])
    source = Path(state["root"]) if state["root"] else p / "input"
    if link:
        source = Path(link["folder"])
    path = source / _filename(item["name"])
    try:
        st = path.stat(follow_symlinks=False)
    except (FileNotFoundError, NotADirectoryError):
        raise ValueError("原片缺失或路径已更改，请重新连接目录") from None
    if not stat.S_ISREG(st.st_mode) or path.resolve() != path:
        raise ValueError("原片缺失或路径已更改，请重新连接目录")
    if link:
        from pixcull.studio_field import _signature

        if _signature(st) != link["signature"]:
            raise ValueError("重联原片已变化，请重新核对离线批次")
        return (path, st) if with_stat else path
    if "sourceStamp" in item:
        from pixcull.studio_field import _signature

        if item["sourceStamp"] != _signature(st):
            raise ValueError("预检后的原片已变化，请重新预检并另建项目，保留原判片")
    if st.st_size != item["size"] or (state["root"] and str(st.st_mtime_ns) != item["time"]):
        raise ValueError("原片已变更，请新建项目，避免沿用旧判决")
    return (path, st) if with_stat else path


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


def _thumb(path, stamp):
    from pixcull.io.studio_preview import gallery_preview

    im = gallery_preview(path, 420)
    if im is None:
        raise ValueError("无法生成预览")
    with im, io.BytesIO() as stream:
        im.save(stream, format="JPEG", quality=88)
        return stream.getvalue()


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
    from pixcull.studio_field import _signature
    from pixcull.studio_thumbnails import pool

    project = _project(uid)
    view = "large" if large is True else large or "thumb"
    source = stamp = recipe = None

    def probe():
        nonlocal source, stamp, recipe
        source = source_for(uid, index)
        stamp = _signature(source.stat())
        if view in ("full", "large", "proof"):
            recipe = _load(project / "state.json").get("edits", {}).get(str(index), {})
        return source, stamp, recipe

    def render():
        if view == "inspection":
            from PIL import Image

            from pixcull.studio_inspect import identity, preview

            with Image.fromarray(preview(identity(source))[1]) as photo, io.BytesIO() as stream:
                photo.save(stream, format="JPEG", quality=94)
                return stream.getvalue()
        if large:
            from pixcull.studio_edit import jpeg

            if view == "proof":
                from pixcull.studio_exchange import PROOF_SIDE

                return jpeg(source, recipe, PROOF_SIDE)
            side = 65535 if view == "full" else 4096
            if recipe:
                return jpeg(source, recipe, side)
            return _image(source, side)
        return _thumb(source, stamp)

    return pool.get(
        project, (view, index), render, probe=probe, large=bool(large),
        retain=view in ("thumb", "large", "original"), timeout=30 if large else None,
    )


def metadata(uid, index):
    from pixcull.studio_thumbnails import pool

    return pool.get(
        _project(uid), ("metadata", index), lambda: _metadata(uid, index), retain=False
    )


def _metadata(uid, index):
    from PIL import Image

    from pixcull.io.loader import load_image

    path = source_for(uid, index)
    img = load_image(path, max_side=720)
    if img is None:
        raise ValueError("没有可用预览")
    with img, img.convert("L") as mono:
        result = {"histogram": mono.histogram(), "camera": ""}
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


def _rows(p, s, items, *, observed=None):
    checkpoint = _PREVIEW_CHECK.get()
    existing = {f.name for f in (p / "measurements").glob("*.json")}
    rows = []
    for i, item in enumerate(items):
        if checkpoint and i % 32 == 0:
            checkpoint()
        f = p / "measurements" / f"{i}.json"
        row = {
            "name": item["name"],
            "manual": s["manual"].get(str(i)),
            "subject": s["subjects"].get(str(i)),
            "recipe": s.get("edits", {}).get(str(i), {}),
            "tag": s.get("labels", {}).get(str(i)),
            "flag": s.get("reviewFlags", {}).get(str(i)),
        }
        if studio_night.is_dark(s, i):
            row["darkFrame"] = True
        if item["size"] > 24 * 1024**2 and item["name"].lower().endswith((".jpg", ".jpeg")):
            row["largeJpegBytes"] = item["size"]
        if f.name in existing:
            record = _load(f)
            stamp = record.pop("_inputStamp", None)
            if stamp and observed is not None:
                observed[i] = stamp
            row.update(record)
        rows.append(row)
    return rows


def _item_order(items):
    """Bind an assistant preview to the exact ordered inventory, including file versions."""
    return hashlib.sha256(_json(items)).hexdigest()


def _cached_signatures(p, size):
    cache = p / "signatures.json"
    if not cache.is_file() or cache.is_symlink():
        return None
    signatures = _load(cache)
    if isinstance(signatures, list) and len(signatures) == size:
        return signatures
    return None


def _face_assets():
    from pixcull.model_assets import face_asset

    return all(
        face_asset(name).is_file()
        for name in ("face_landmarker.task", "blaze_face_short_range.tflite")
    )


def _view(p, s, items, *, observed=None):
    from pixcull import studio_preference, studio_receipt

    rows = _rows(p, s, items, observed=observed)
    result = _public(s)
    if s["task"]:
        result["resourceMode"] = budget.status(p)["mode"]
    if s.get("draft"):
        result["draft"] = s["draft"]
        if s.get("draftReason") in ("disk", "pressure", "background", "queue", "source"):
            result["pauseReason"] = s["draftReason"]
            if s["draftReason"] == "source":
                result["pauseIndex"] = s["analysisCheck"]["index"]
    result.update(
        itemOrder=_item_order(items),
        mediaGuard=bool(s.get("mediaGuard")),
        taste=studio_preference.status(s),
        brief=s.get("brief"),
        recentExport=studio_receipt.summary(s),
        faceAssets=_face_assets(),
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
        if not s.get("scoresOffline") and result.get("pauseReason") != "source":
            result["output"] = str(p / "output")
        else:
            result["scoresOffline"] = True
    else:
        for row in rows:
            row["selected"] = row["manual"] == "keep" and not row.get("darkFrame")
    for r in rows:
        if r["tag"] or r["flag"]:
            r["label"] = " ".join(t for t in (r["tag"], r["flag"]) if t)
    from pixcull.scoring import studio_calibration

    result["calibration"] = studio_calibration.evidence(rows, s.get("annotations", {}))
    result["annotations"] = s.get("annotations", {})
    result["pairs"] = s.get("pairs", [])
    result["group_level"] = s.get("group_level", 0)
    if result["group_level"] and (signatures := _cached_signatures(p, len(rows))):
        from pixcull.scoring import studio_groups

        tagged = [r | {"signature": f} for r, f in zip(rows, signatures, strict=True)]
        result["groups"] = studio_groups.groups(tagged, result["group_level"], s.get("split", []))
    return result


def _checked_scores(p, s):
    table = p / "output" / "scores.csv"
    if table.is_symlink() or table.parent.is_symlink():
        raise ValueError("复核文件路径异常")
    if table.exists() and review.digest(table) != s.get("scores_sha"):
        raise ValueError("复核表已在外部改变，请先备份并恢复原表")
    return table


def _sync_scores(p, s, payload):
    # Never discard an external edit. Hide the old generated table on undo,
    # preserving the last copy for recovery.
    table = _checked_scores(p, s)
    if payload is None:
        if table.exists():
            table.replace(p / "previous-scores.csv")
        s.pop("scores_sha", None)
    else:
        _write(table, payload)
        s["scores_sha"] = hashlib.sha256(payload).hexdigest()


def _publish(p, s, items, *, verify_inputs=False):
    observed = {} if s["applied"] else None
    view = _view(p, s, items, observed=observed)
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
        for i, (row, item) in enumerate(zip(view["rows"], items, strict=True)):
            try:
                if verify_inputs or i in observed:
                    path = _checked_measurement(p, s, items, i, observed.get(i))
                else:
                    path = _source(p, s, item)
            except (ValueError, OSError):
                if verify_inputs or "sourceLinks" not in s:
                    raise
                # Keep offline verdicts usable but never expose a partial scores table.
                _sync_scores(p, s, None)
                s["scoresOffline"] = view["scoresOffline"] = True
                view.pop("output", None)
                _save(p, s)
                return view
            decision = row["manual"] or ("keep" if row["selected"] else "maybe")
            if row.get("darkFrame"):
                decision = "cull"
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
        if verify_inputs:
            s.pop("analysisCheck", None)
        s.pop("scoresOffline", None)
        view.pop("scoresOffline", None)
        view["output"] = str(output)
    else:
        _sync_scores(p, s, None)
    _save(p, s)
    return view


@lru_cache(maxsize=1)
def _detector():
    if not _face_assets():
        return None
    from pixcull.detectors.face import FaceDetector, face_detection_status

    # A broken optional import can spend minutes scanning fonts before it
    # fails. Share that outcome between preparation and all subsequent frames.
    # Keep an unmeasured face distinct from a successful "no face" result.
    return FaceDetector() if face_detection_status() is None else None


# Drop our last strong reference while the MediaPipe dispatchers are live.
atexit.register(_detector.cache_clear)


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


def _analysis_pause(p):
    if disk_low(p):
        return "disk"
    return "pressure" if budget.suspend_analysis(p) else None


# A step holds the writer for a batch. Never wait on that writer to signal a
# pause. The client still waits for the durable draft before showing success.
_pause_lock = threading.Lock()
_active_steps = {}
_early_pauses = OrderedDict()


class _AnalysisStop:
    def __init__(self):
        self.event = threading.Event()
        self.reason = None
        self.closed = False

    def request(self, reason):
        if self.closed:
            return False
        if not self.event.is_set():
            self.reason = reason
            self.event.set()
        return True

    def finish(self):
        # Single cut-off between finishing the last frame and publishing.
        with _pause_lock:
            self.closed = True
            return self.event.is_set()


def _request_pause(p, request):
    task, revision = request.get("task"), request.get("revision")
    if not isinstance(task, str) or not task or type(revision) is not int:
        return False
    key = p, task, revision
    reason = "background" if request.get("background") is True else None
    with _pause_lock:
        active = _active_steps.get(key)
        if active is None:
            # The request can overtake the step, including while another
            # project owns the writer. Only retain verified current tasks.
            state = _load(p / "state.json")
            if state["task"] != task or state["revision"] != revision:
                return False
            _early_pauses.setdefault(key, reason)
            if len(_early_pauses) > 128:
                _early_pauses.popitem(last=False)
            return True
        accepted = active.request(reason)
    if accepted:
        budget.wake()
    return accepted


@contextmanager
def _listen_for_pause(p, s):
    key = p, s["task"], s["revision"]
    stop = _AnalysisStop()
    with _pause_lock:
        _active_steps[key] = stop
        if key in _early_pauses:
            stop.request(_early_pauses.pop(key))
    try:
        yield stop
    finally:
        with _pause_lock:
            _active_steps.pop(key, None)


def _pause_draft(p, s, items, reason):
    return _change(
        p,
        s,
        items,
        {"action": "pause", "task": s["task"], "revision": s["revision"]},
        pause_reason=reason,
    )


class AnalysisSourceError(ValueError):
    def __init__(self, index, stamp, name):
        super().__init__(
            f"第 {index + 1} 张「{Path(name).name}」原片离线或已变更，请接回原盘。"
            "如已替换照片，请另建项目。"
        )
        self.index = index
        self.stamp = stamp


def _analysis_file(p, state, items, index, expected=None):
    from pixcull.studio_field import _signature

    try:
        path, st = _source(p, state, items[index], with_stat=True)
        stamp = _signature(st)
    except (OSError, ValueError, RuntimeError):
        raise AnalysisSourceError(index, expected, items[index]["name"]) from None
    if expected is not None and expected != stamp:
        raise AnalysisSourceError(index, expected, items[index]["name"])
    return path, stamp


def _measurement_stamp(state, item, expected):
    # Only a content-verified relink or restore can supersede a measurement's
    # original volume. _source still checks the approved copy's own signature.
    link = state.get("sourceLinks", {}).get(item["name"])
    if link:
        return link["signature"]
    if state.get("restored") and "sourceStamp" in item:
        return item["sourceStamp"]
    return expected


def _checked_measurement(p, state, items, index, expected):
    stamp = _measurement_stamp(state, items[index], expected)
    return _analysis_file(p, state, items, index, stamp)[0]


def _delivery_source(p, state, items, index, stamps):
    # Cache only the local measurement identity for this request. Recheck the
    # actual file on every use, including the last pass before an exchange.
    if index not in stamps:
        try:
            record = _load(p / "measurements" / f"{index}.json")
        except FileNotFoundError:
            record = {}
        stamps[index] = record.get("_inputStamp")
    if stamps[index]:
        return _checked_measurement(p, state, items, index, stamps[index])
    return _source(p, state, items[index])


def _verify_interrupted_source(p, state, items):
    record = state["analysisCheck"]
    index, stamp = record["index"], record.get("stamp")
    if type(index) is not int or not 0 <= index < len(items):
        raise ValueError("请重新打开项目核对照片清单")
    _checked_measurement(p, state, items, index, stamp)
    return index


_source_checks = set()
_source_check_lock = threading.Lock()


def _analysis_check(request):
    """A stalled volume must not accumulate reads on repeated browser timeouts."""
    p = _project(request["id"])
    with _source_check_lock:
        if p in _source_checks:
            raise ValueError("上一次核对仍在等待原盘响应，请稍后重试")
        _source_checks.add(p)
    try:
        return _check_one_source(p, request)
    finally:
        with _source_check_lock:
            _source_checks.discard(p)


def _check_one_source(p, request):
    from pixcull.studio_sync import _identity

    file = p / "state.json"
    state = _load(file)
    if (
        type(request.get("revision")) is not int
        or request["revision"] != state["revision"]
        or state.get("draftReason") != "source"
        or state.get("task")
    ):
        raise ValueError("项目已变更，请重新打开")
    inv = p / "inventory.json"
    identity = _identity(inv)
    items = _catalog(inv, identity)
    try:
        with budget.slot(p, deadline=time.monotonic() + 4):
            index = _verify_interrupted_source(p, state, items)
        available = True
    except AnalysisSourceError as exc:
        available, index = False, exc.index
    if _load(file)["revision"] != state["revision"] or _identity(inv) != identity:
        raise ValueError("项目已变更，请重新打开")
    return {"available": available, "index": index}


def _prepare_detector():
    # The optional vision stack imports a plotting library. On a fresh Mac this
    # can enumerate system fonts for minutes. Never pass it a project or image.
    _detector()


class _DetectionPreparation:
    """Single import shared across projects, requested under _ANALYZE only."""

    def __init__(self):
        self.started = False
        self.finished = threading.Event()

    def _run(self):
        try:
            _prepare_detector()
        except Exception:
            # The normal detector remains authoritative about optional backends.
            # A failed optimization must never leave a project waiting forever.
            pass
        finally:
            self.finished.set()

    def ready(self):
        if not self.started:
            thread = threading.Thread(target=self._run, daemon=True, name="pixcull-vision-import")
            thread.start()
            self.started = True
        return self.finished.is_set()


_detection_preparation = _DetectionPreparation()


def _step(p, task, *, adaptive=False, prepare=False):
    with _ANALYZE, _project_writer(p):
        s = _load(p / "state.json")
        if not task or task != s["task"]:
            raise ValueError("任务已暂停，请重新打开项目")
        # A quota or publication error should leave the project editable.
        # Preserve measurements and discard only the failed proposal.
        try:
            with _listen_for_pause(p, s) as stop:
                policy = budget.status(p) if adaptive else None
                started = time.monotonic()
                try:
                    result = _advance(p, s, stop, policy, prepare=prepare)
                except (AnalysisSourceError, SlotTimeoutError) as exc:
                    if not adaptive:
                        raise
                    # Publication may have advanced the in-memory revision.
                    # Always recover from the last durable pending settings.
                    pending = _load(p / "state.json")
                    if pending["task"] != task:
                        raise ValueError("项目已变更，请重新打开") from None
                    reason = "queue"
                    if isinstance(exc, AnalysisSourceError):
                        reason = "source"
                        pending["analysisCheck"] = {"index": exc.index, "stamp": exc.stamp}
                    return _pause_draft(p, pending, _load(p / "inventory.json"), reason)
            if policy and "rows" not in result:
                # Yield in the browser, never sleep holding the project writer.
                elapsed = int((time.monotonic() - started) * 1000)
                result["restMs"] = (
                    1200 if result.get("preparing") else rest_ms(policy["reason"], elapsed)
                )
                result["reason"] = policy["reason"]
            return result
        except Exception:
            s = _load(p / "state.json")
            if s["task"] == task:
                s["task"] = None
                s.pop("pending", None)
                s["revision"] += 1
                _save(p, s)
            raise


# Accessed only under _ANALYZE. Keep one resumable queue, never a photo buffer.
_analysis_queue = None


def _advance(p, s, stop, policy, *, prepare=False):
    from pixcull.license import check_quota, increment_usage
    from pixcull.studio_sync import _identity

    global _analysis_queue
    inv = p / "inventory.json"
    version = _identity(inv)
    items = _catalog(inv, version)
    folder = p / "measurements"
    batch = policy["batch"] if policy else 12
    if stop.event.is_set():
        return _pause_draft(p, s, items, stop.reason)
    reason = _analysis_pause(p) if policy else None
    if reason:
        return _pause_draft(p, s, items, reason)
    retry = s.get("analysisCheck")
    identity = (p, s["task"], version)
    stamp = folder.stat().st_mtime_ns
    continuing = _analysis_queue and _analysis_queue[:2] == (identity, stamp)
    if retry and not continuing:
        try:
            with budget.slot(p, deadline=time.monotonic() + 4, cancelled=stop.event):
                _verify_interrupted_source(p, s, items)
        except SlotCancelledError:
            return _pause_draft(p, s, items, stop.reason)
    if continuing:
        remaining = _analysis_queue[2]
    else:
        done = {f.name for f in folder.glob("*.json")}
        remaining = deque(i for i in range(len(items)) if f"{i}.json" not in done)
    if policy and prepare and remaining and not _detection_preparation.ready():
        # Leave the queue intact. Release the writer and decoder between polls.
        if stop.finish():
            return _pause_draft(p, s, items, stop.reason)
        _analysis_queue = (identity, stamp, remaining)
        return {"preparing": True, "done": len(items) - len(remaining)}
    _analysis_queue = None
    chunk = [remaining.popleft() for _ in range(min(batch, len(remaining)))]
    if not s["root"] and any(not (p / "input" / items[i]["name"]).exists() for i in chunk):
        raise ValueError("请重新拖入原批次，补齐未导入的照片")

    def charge():
        if s["charged"] < len(items):
            count = len(items) - s["charged"]
            ok, message = check_quota(count)
            if not ok:
                raise ValueError(message)
            increment_usage(count)
            s["charged"] = len(items)
            _save(p, s)

    for i in chunk:
        if stop.event.is_set():
            break
        try:
            deadline = time.monotonic() + 12 if policy else None
            with budget.slot(p, cancelled=stop.event, deadline=deadline):
                # Pressure may rise while waiting for a preview or a RAW decode.
                reason = _analysis_pause(p) if policy else None
                if reason or stop.event.is_set():
                    break
                expected = retry.get("stamp") if retry and retry["index"] == i else None
                source, source_stamp = _analysis_file(
                    p, s, items, i, _measurement_stamp(s, items[i], expected)
                )
                if stop.event.is_set():
                    break
                charge()
                try:
                    rec = _measurement(source)
                except (ValueError, OSError, RuntimeError) as exc:
                    if isinstance(exc, OSError) and exc.errno is not None:
                        raise AnalysisSourceError(i, source_stamp, items[i]["name"]) from None
                    rec = {"metrics": {"error": "无法测量"}}
                _analysis_file(p, s, items, i, source_stamp)
                rec = {**rec, "_inputStamp": source_stamp}
        except SlotCancelledError:
            break
        _write(folder / f"{i}.json", _json(rec))
    if stop.finish() or reason:
        return _pause_draft(p, s, items, reason or stop.reason)
    if not chunk:
        charge()
    if remaining:
        _analysis_queue = (identity, folder.stat().st_mtime_ns, remaining)
        return {"done": len(items) - len(remaining)}
    s["task"] = None
    s["history"] = (s["history"] + [_snapshot(s)])[-32:]
    s["settings"] = s.pop("pending")
    s["applied"] = True
    s["revision"] += 1
    return _publish(p, s, items, verify_inputs=bool(policy) or bool(s.get("analysisCheck")))


def _indices(request, n):
    keys = request["indices"]
    if (
        not isinstance(keys, list)
        or not keys
        or any(type(i) is not int or not 0 <= i < n for i in keys)
    ):
        raise ValueError("请选择有效照片")
    return list(dict.fromkeys(keys))


def _output_guard(project, total, bulky, *, operation="整批输出"):
    """Share one decode lane across modes, releasing it between individual renders."""
    done = 0

    @contextmanager
    def frame():
        nonlocal done
        with budget.slot(project, large=True, deadline=time.monotonic() + 4):
            if bulky:
                pause = _analysis_pause(project)
                if pause == "disk":
                    raise ValueError(f"项目磁盘空间不足，已取消{operation}。请腾出空间后重试。")
                if pause:
                    raise ValueError(f"系统资源紧张，已取消{operation}。请稍后重试或减少选片数量。")
            started = time.monotonic()
            yield
        done += 1
        if bulky and done < total:
            elapsed = int((time.monotonic() - started) * 1000)
            delay = rest_ms(budget.status(project)["reason"], elapsed)
            if delay:
                # The operation still holds the project writer. Bound the inter-frame wait.
                time.sleep(min(delay, 200) / 1000)

    return frame


def _extra(p, s, items, request):
    from pixcull import studio_edit
    from pixcull.scoring import studio_calibration, studio_groups

    action = request["action"]
    stamps = {}

    def source(i):
        if action in (
            "export",
            "exchangeIssue",
            "rushPreview",
            "rushIssue",
            "sidecarPreview",
            "sidecarCopies",
        ):
            return _delivery_source(p, s, items, i, stamps)
        return _source(p, s, items[i])

    if action in ("stepsPreview", "stepsApply", "stepsUndo", "stepsHistory"):
        from pixcull import studio_steps

        return studio_steps.handle(s, items, request, source)
    if action in ("nightPreview", "nightApply"):
        if request.get("itemOrder") != _item_order(items) or type(request["revision"]) is not int:
            raise ValueError("序列已变化，请重新打开")
        indices = _indices(request, len(items))
        return studio_night.inspect(s, indices, request, source)
    if action in ("deviceEnroll", "deviceRevoke"):
        from pixcull import studio_access, studio_exchange

        return studio_access.update(p, request, studio_exchange.MARKS, _write)
    if action in ("export", "exchangeIssue", "sidecarCopies"):
        studio_night.guard(s, _indices(request, len(items)))

    if action in (
        "relinkPreview",
        "relinkApply",
        "exchangeIssue",
        "rushPreview",
        "rushIssue",
        "exchangeRevoke",
        "exchangeList",
        "exchangeDetail",
        "exchangeTriage",
        "exchangePreview",
        "exchangeApply",
    ):
        from pixcull import studio_exchange as exchange

        if action in {"relinkPreview", "relinkApply"}:
            return exchange.relink(p, s, items, request)
        if action == "exchangeTriage":
            return exchange.triage(s, request)
        if action == "exchangeDetail":
            return exchange.detail(p, s, request, source)
        if action == "exchangeList":
            return exchange.list_batches(p, s)
        if action in ("rushPreview", "rushIssue"):
            indices = _indices(request, len(items))
            studio_night.guard(s, indices)
            return exchange.rush(p, s, indices, request, source, _write)
        if action == "exchangeIssue":
            return exchange.issue(
                p,
                s,
                _indices(request, len(items)),
                request["role"],
                source,
                _write,
                device=request.get("device"),
                quota=request.get("quota"),
                contract=request.get("contract"),
                compact=request.get("compact", False),
                audience=request.get("audience"),
                replaces=request.get("replaces"),
                reason=request.get("reason", ""),
            )
        if action == "exchangeRevoke":
            if request.get("confirm") is not True:
                raise ValueError("请确认停用此批次")
            exchange.revoke(p, request["batch"], _write, request.get("reason", ""))
            return {}
        return exchange.review(p, s, request, source)
    if action == "locationDetail":
        from pixcull.studio_field import _signature
        from pixcull.studio_privacy import reveal

        indices = _indices(request, len(items))
        if (
            request.get("confirm") is not True
            or len(request["indices"]) != 1
            or type(request["revision"]) is not int
            or request.get("itemOrder") != _item_order(items)
        ):
            raise ValueError("请在当前项目中逐张确认查看")
        i = indices[0]
        path = source(i)
        before = _signature(path.stat())
        result = reveal(path)
        if _signature(source(i).stat()) != before:
            raise ValueError("原片已变化，请重新打开")
        return result
    if action == "locationReview":
        from pixcull.studio_privacy import preflight

        return preflight(_indices(request, len(items)), source)
    if action in ("sidecarPreview", "sidecarCopies"):
        from pixcull import studio_sidecar

        return studio_sidecar.plan(s, _indices(request, len(items)), source, request)
    if action == "shotsPreview":
        from pixcull.studio_shots import preview

        return preview(request)
    if action in ("briefParse", "briefPlan", "briefApply", "briefRemove"):
        from pixcull import studio_brief as brief

        if action == "briefRemove":
            if request.get("confirm") is not True:
                raise ValueError("请确认移除交付要求与禁发范围")
            s.pop("brief", None)
            return
        if action == "briefParse":
            return {"items": brief.parse(request["text"])}
        view = _view(p, s, items)
        if action == "briefApply" and request.get("confirm") is not True:
            raise ValueError("清单及关联需要手动确认")
        try:
            proposal = brief.plan(view, request)
        except brief.ConflictError as conflict:
            if action == "briefPlan":
                return conflict.draft()
            raise
        studio_night.guard(s, proposal["indices"])
        if action == "briefPlan":
            return proposal
        if not proposal["ready"] or request.get("token") != proposal["token"]:
            raise ValueError("方案或清单已变化，请重新预览")
        from pixcull.studio_field import _signature

        # Local filesystem identities must not be copied into history or portable briefs.
        s["_rushSources"] = {str(i): _signature(source(i).stat()) for i in proposal["indices"]}
        s["brief"] = {**proposal, "revision": s["revision"] + 1}
        return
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
    if action in ("truthTemplate", "truthImport"):
        if not s["applied"]:
            raise ValueError("请先完成检测")
        rows = _rows(p, s, items)
        if action == "truthTemplate":
            return studio_calibration.batch(rows, source, s.get("annotations", {}))
        if not request.get("samples"):
            raise ValueError("标注为空")
        s["annotations"] = studio_calibration.batch(
            rows, source, s.get("annotations", {}), request["samples"]
        )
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
    if action == "restoreExport":
        from pixcull.studio_receipt import restore

        return restore(p, s, items, request)
    indices = _indices(request, len(items))
    if action == "syncApply":
        from pixcull.studio_sync import plan

        return plan(s, indices, request, source)
    if action == "export":
        approved = s.get("brief")
        if approved:
            required = [r for r in approved["brief"]["items"] if r["minimum"]]
            if required and all(r.get("kind") == "space" for r in required):
                raise ValueError("请打开拍摄与交付清单，在空间交付与隐私复核中按用途输出")
            if set(indices) & set(approved["forbidden"]):
                raise ValueError("包含已确认禁发的照片，已阻止输出")
            if approved["revision"] != s["revision"] or set(indices) != set(approved["indices"]):
                raise ValueError("当前项目或选区与交付清单不一致，请重新核对并确认方案")
        from pixcull import studio_receipt

        result = saved = None
        hooks = {}
        if "outputAttempt" in request:
            prepare, result, saved = studio_receipt.retry_export(
                p, s, items, indices, request, source, _write
            )
            if prepare:
                def stage(response, pending):
                    nonlocal saved
                    saved = prepare(response, pending)

                hooks["before_publish"] = stage
        if result is None:
            total = len(indices) * (2 if "secondSide" in request else 1)
            bulky = total >= 8 or any(items[i]["size"] >= 32 * 1024**2 for i in indices)
            if bulky or "outputAttempt" in request:
                hooks["frame_guard"] = _output_guard(p, total, bulky)
            records = (
                (items[i]["name"], source(i), s.get("edits", {}).get(str(i), {})) for i in indices
            )
            if "secondSide" in request:
                result = studio_edit.export_pair(
                    p, records, request["kind"], request["side"], request["secondSide"],
                    request.get("output", {}), **hooks,
                )
            else:
                result = studio_edit.export(
                    p, records, request["kind"], request["side"], request.get("output", {}), **hooks
                )
        # A successful render survives an index write error. Do not invite a duplicate render.
        try:
            saved = saved or studio_receipt.index(p, s, result, request["side"], request["kind"])
            if saved != s.get("recentExport"):
                s["recentExport"] = saved
                _save(p, s)
            result["recentExport"] = studio_receipt.summary(s)
        except (OSError, ValueError):
            result["warning"] = "无法保存恢复记录，请保留成品目录"
        return result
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
    elif action == "tasteTrial":
        winner = request.get("winner")
        if (
            len(indices) != 2
            or type(winner) is not int
            or winner not in indices
            or request.get("value") != "preferred"
            or request.get("shown")
        ):
            raise ValueError("请选择两张不同照片及其中一张偏好")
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
        flags = s.get("reviewFlags", {}).copy()
        for i in indices:
            source(i)
            if action == "label":
                old = updated.get(str(i))
                if old in ("⚑", "拒绝"):
                    flags[str(i)] = updated.pop(str(i))
                if value in ("⚑", "拒绝"):
                    flags[str(i)] = value
                    continue
                if value is None:
                    flags.pop(str(i), None)
            if value:
                updated[str(i)] = value
            else:
                updated.pop(str(i), None)
        s[key] = updated
        if action == "label":
            s["reviewFlags"] = flags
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
            ("reviewFlags", {}),
            ("annotations", {}),
            ("levels", LEVELS),
            ("pairs", []),
            ("group_level", 0),
            ("split", []),
            ("brief", None),
            ("handoffVotes", {}),
            ("stepLog", []),
            ("night", {}),
        )
    }


_waiting_edits = {}
_edit_epochs = OrderedDict()
_edit_lock = threading.Lock()


def _sync_preview(req, project, index, check):
    from pixcull import studio_edit, studio_sync
    from pixcull.studio_thumbnails import pool

    if (
        req["indices"] != [index]
        or type(req.get("revision")) is not int
        or not isinstance(req["syncStamp"], str)
        or not re.fullmatch("[0-9a-f]{64}", req["syncStamp"])
    ):
        raise ValueError("同步样片请求无效，请重新预检")
    draft = studio_edit.validate(req["value"])
    cache_key = ("sync", index, req["syncStamp"])
    path = before = None

    def probe():
        nonlocal path, before
        check()
        inv = project / "inventory.json"
        items = _catalog(inv, inv.stat().st_mtime_ns)
        state = _load(project / "state.json")
        if index >= len(items) or state["revision"] != req["revision"]:
            raise ValueError("同步范围已变化，请重新预检")
        path = _source(project, state, items[index])
        stamp = studio_sync.sample_stamp(state, index, studio_sync._identity(path), draft)
        if req["syncStamp"] != stamp:
            raise ValueError("同步样片已变化，请重新预检")
        before = state.get("edits", {}).get(str(index), {})
        return stamp, hashlib.sha256(_json(before)).digest()

    def render():
        check()
        return studio_edit.jpeg_pair(path, before, draft, 1600)

    # The pool probes before cache hits and again after rendering. It only
    # retains compressed bytes within the user's per-project memory budget.
    return pool.get(
        project, cache_key, render, probe=probe, large=True, timeout=25, render_timeout=75
    )


def render_preview(req, *, motion=None):
    from pixcull.studio_edit import jpeg

    i = _indices(req, 10**9)[0]
    p = _project(req["id"])
    client = req.get("previewClient")
    if client is not None and (
        not isinstance(client, str) or not re.fullmatch("[0-9a-f]{32}", client)
    ):
        raise ValueError("预览请求无效")
    key = (p, client)
    epoch = req.get("previewEpoch")
    if epoch is not None and (not client or type(epoch) is not int or not 0 <= epoch < 2**53):
        raise ValueError("预览序号无效")
    token = object()
    with _edit_lock:
        if client and epoch is not None:
            if epoch <= _edit_epochs.get(key, -1):
                raise ValueError("已切换到更新的预览")
            _edit_epochs[key] = epoch
            _edit_epochs.move_to_end(key)
            if len(_edit_epochs) > 512:
                _edit_epochs.popitem(last=False)
        if client:
            _waiting_edits[key] = token

    def check():
        with _edit_lock:
            if client and _waiting_edits.get(key) is not token:
                raise ValueError("已切换到更新的预览")

    def render():
        check()
        kwargs = {"motion": motion} if motion is not None else {}
        return jpeg(source_for(req["id"], i), req["value"], 1600, **kwargs)

    try:
        from pixcull.studio_thumbnails import pool

        if "syncStamp" in req:
            return _sync_preview(req, p, i, check)
        return pool.get(p, ("draft", token), render, retain=False, large=True, timeout=25)
    finally:
        with _edit_lock:
            if _waiting_edits.get(key) is token:
                del _waiting_edits[key]


def _check_media_guard(state):
    if state.get("mediaGuard"):
        raise ValueError("本项目已启用赛事输出保护。请从现场保障的赛事名册核对后生成媒体席评片包。")


def _change(p, s, items, request, *, pause_reason=None):
    from pixcull import studio_preference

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
        if not pause_reason and request.get("background") is True:
            pause_reason = "background"
        if pause_reason:
            s["draftReason"] = pause_reason
        else:
            s.pop("draftReason", None)
        s["revision"] += 1
        _save(p, s)
        return _view(p, s, items)
    if s["task"]:
        raise ValueError("请先暂停检测")
    if action == "mediaGuard":
        enabled = request.get("enabled")
        if (
            type(enabled) is not bool
            or request.get("confirm") is not True
            or type(request.get("revision")) is not int
            or request.get("itemOrder") != _item_order(items)
            or bool(s.get("mediaGuard")) == enabled
        ):
            raise ValueError("请重新核对赛事输出保护设置")
        # This is a durable project setting. Undo of a verdict or recipe must
        # never change it or silently authorize a previously blocked export.
        s["mediaGuard"] = enabled
        s["revision"] += 1
        result = _view(p, s, items)
        _save(p, s)
        return result
    if action in {"export", "exchangeIssue", "rushIssue", "sidecarCopies"}:
        _check_media_guard(s)
    if action == "tasteRules":
        from pixcull import studio_taste

        indices = _indices(request, len(items))
        return studio_taste.rules(p, s, request, indices, _write)
    if action == "tastePrior":
        if not s.get("collectTaste"):
            raise ValueError("请先开启本项目偏好记录")
        choices = studio_preference.replay(s.get("tasteLog", []))[s["tasteRole"]]
        return {
            "project": s["id"],
            "revision": s["revision"],
            "comparisons": [{"indices": v["indices"]} for v in choices["comparisons"]],
            "avoid": studio_preference.prompted(s),
        }
    if action == "tasteReview":
        return studio_preference.review(s, request)
    if action == "tasteReport":
        return studio_preference.report(s)
    if action in ("tasteVersions", "tastePortable", "tasteChange"):
        from pixcull import studio_style_lab as lab

        if action == "tasteVersions":
            return lab.read(s)
        if action == "tastePortable":
            return lab.export(s, request)
        lab.change(s, request)
    if action in ("setTaste", "forgetTaste", "tasteChange"):
        if action != "tasteChange":
            studio_preference.configure(s, request)
        for (project, _), stop in _PREVIEWS.items():
            if project == p:
                stop.set()
        s["revision"] += 1
        _save(p, s)
        return _view(p, s, items)
    if action == "rescan":
        if not s["root"]:
            raise ValueError("拖入项目请重新拖入原批次")
        fresh = _inventory(_walk(Path(s["root"])))
        if s.get("cardChecked"):
            from pixcull import studio_cards

            root = Path(s["root"])
            studio_cards.check_project(root, s)
            fresh = studio_cards.stamp_inventory(root, fresh)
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
        from pixcull import studio_steps

        frame = s["history"].pop()
        studio_steps.restore_changes(s, frame, request)
        studio_preference.undo(s, frame)
        # Older projects and non-manual operations keep full snapshots.
        for key, prior in frame.pop("_manualBefore", {}).items():
            if prior is None:
                s["manual"].pop(key, None)
            else:
                s["manual"][key] = prior
        s.update(frame)
    else:
        before = _snapshot(s)
        if action == "relinkApply":
            before["sourceLinks"] = s.get("sourceLinks", {})
        if action == "start":
            with _source_check_lock:
                if p in _source_checks:
                    raise ValueError("仍在核对原片，请等待读取完成后继续")
            cfg = options(request["settings"], len(items))
            locks = sum(v == "keep" for v in s["manual"].values())
            if cfg["select"] and cfg["count"] is not None and locks > cfg["count"]:
                raise ValueError("人工保留已超过数量上限")
            s.pop("draft", None)
            s.pop("draftReason", None)
            s.update(pending=cfg, task=uuid.uuid4().hex, prompt=False)
        elif action in ("manual", "subject"):
            indices = request["indices"]
            if not isinstance(indices, list) or not indices:
                raise ValueError("请先选照片")
            if action == "manual" and request["value"] == "keep":
                studio_night.guard(s, _indices(request, len(items)))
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
            if s.get("stepLog") or action in ("stepsApply", "stepsUndo"):
                from pixcull import studio_steps

                studio_steps.mark_changes(s, before, request)
            studio_preference.record(s, request, before)
            if action == "manual":
                # Manual edits change only these keys. Avoid persisting 32 full copies
                # of every previous verdict, mask, tag and annotation on each keypress.
                prior = before["manual"]
                before = {
                    "_manualBefore": {str(i): prior.get(str(i)) for i in request["indices"]},
                    **{k: before[k] for k in ("_taste", "_stepRevision") if k in before},
                }
            s["history"] = (s["history"] + [before])[-32:]
    s["revision"] += 1
    if not s.get("brief") or s["brief"].get("revision") != s["revision"]:
        s.pop("_rushSources", None)
    if action == "syncApply":
        # A recipe-only change does not change scores or published decisions.
        # Keep the existing verified table in place. Commit a single state file
        # so a failed save cannot leave a second, partially published revision.
        try:
            table = _checked_scores(p, s)
            if s.get("scores_sha") and not table.is_file():
                raise ValueError("复核表不在原处，请恢复文件后重新预检")
            result = _view(p, s, items)
            _save(p, s)
            return result
        except OSError as exc:
            if exc.errno in (errno.ENOSPC, errno.EDQUOT):
                raise ValueError("项目磁盘空间不足。请释放空间后重新预检，原有同步结果未改动") from None
            raise ValueError("项目读取或保存中断，请检查磁盘并重新打开项目核对") from None
    if action == "tasteTrial":
        _save(p, s)
        return _view(p, s, items)
    if action == "start":
        _save(p, s)
        return {
            "task": s["task"],
            "revision": s["revision"],
            "resourceMode": budget.status(p)["mode"],
        }
    # Before analysis there is no ranking or output to regenerate. A manual
    # decision only changes its own rows unless groups need to be re-sorted.
    if (
        action == "manual"
        and request.get("incremental") is True
        and not s["applied"]
        and not s.get("group_level")
    ):
        _sync_scores(p, s, None)
        _save(p, s)
        return {
            "id": s["id"],
            "revision": s["revision"],
            "canUndo": bool(s["history"]),
            **({"taste": studio_preference.status(s)} if s.get("collectTaste") else {}),
            "decisions": {str(i): s["manual"].get(str(i)) for i in request["indices"]},
        }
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


def _taste_preview(request):
    """Compute in the HTTP worker. Hold the writer lock only for snapshot and validation."""
    from pixcull import studio_taste

    action = request["action"]
    p = _project(request["id"])
    token = request.get("previewId", "" if action == "tasteCancel" else uuid.uuid4().hex)
    if not isinstance(token, str) or not re.fullmatch("[0-9a-f]{32}", token):
        raise ValueError("无效的预览编号")
    key = (p, token)

    def ensure_current(state):
        if state["revision"] != request.get("revision"):
            raise ValueError("项目已在其他窗口更新，请重新打开")
        if state["task"]:
            raise ValueError("请先暂停检测")
        if "version" in request:
            rule = studio_taste.rules(p, state, request | {"op": "read"}, indices, _write)
            if rule["version"] != request["version"]:
                raise ValueError("规则已在其他窗口变更，请重新读取")

    def checkpoint():
        if stop.is_set():
            raise ValueError("排序预览已取消")

    with _LOCK:
        if action == "tasteCancel":
            active = _PREVIEWS.get(key)
            if active:
                active.set()
            return {"cancelled": active is not None}
        if key in _PREVIEWS or len(_PREVIEWS) >= 8:
            raise ValueError("已有预览正在计算，请稍后重试")
        state = _load(p / "state.json")
        if action == "tasteHoldout":
            items, indices = [], []
        else:
            items = _load(p / "inventory.json")
            indices = (
                []
                if action == "tasteHistory" and request.get("indices", []) == []
                else _indices(request, len(items))
            )
        ensure_current(state)
        stop = _PREVIEWS[key] = threading.Event()
    origin = _PREVIEW_CHECK.set(checkpoint)
    try:
        if action in ("tasteHistory", "tasteReplay"):
            from pixcull import studio_style_lab as lab

            reads = 0

            def score_subset(needed):
                """Use the gallery scoring rules without scanning the rest of the catalog."""
                nonlocal reads
                if not needed:
                    return {}
                if any(type(i) is not int or not 0 <= i < len(items) for i in needed):
                    raise ValueError("个人记录与当前图库不符，请重新打开项目")
                if len(needed) > 2048:
                    raise ValueError("单次回放最多读取 2048 张的检测数据")
                rows = {}
                for j, i in enumerate(sorted(needed)):
                    if j == 0 or reads % 32 == 0:
                        checkpoint()
                        if (reads >= 128 or len(needed) > 128) and budget.suspend_analysis(p):
                            raise ValueError("系统持续繁忙，已停止读取个人记录。请稍后重试")
                    reads += 1
                    row = {
                        "manual": state["manual"].get(str(i)),
                        "subject": state["subjects"].get(str(i)),
                        "darkFrame": studio_night.is_dark(state, i),
                    }
                    f = p / "measurements" / f"{i}.json"
                    if f.is_symlink() or f.parent.is_symlink():
                        raise ValueError("检测数据路径异常")
                    if f.is_file():
                        row["metrics"] = _load(f).get("metrics")
                    rows[i] = row
                if state["applied"]:
                    rank(
                        list(rows.values()),
                        state["settings"] | {"count": None},
                        state.get("levels", LEVELS),
                    )
                return rows

            with budget.slot(p, large=True, deadline=time.monotonic() + 4, cancelled=stop):
                result = lab.session(state, request, indices, score_subset, checkpoint)
        elif action == "tasteHoldout":
            from pixcull.studio_holdout import inspect_copy

            raw = request.get("snapshot")
            large = isinstance(raw, str) and len(raw) >= 65536

            def tick():
                checkpoint()
                if large and budget.suspend_analysis(p):
                    raise ValueError("系统持续繁忙，已停止评估。稍后可以重新计算")

            with budget.slot(p, large=True, deadline=time.monotonic() + 4):
                result = inspect_copy(raw, request.get("omit", []), tick)
        else:
            view = _view(p, state, items)
            # A stack split hides duplicate membership from the gallery. Recover
            # identity from the existing project cache for this private preview
            # only, without opening images or returning digests to the client.
            if (
                state.get("collectTaste")
                and (state.get("split") or not state.get("group_level"))
                and (signatures := _cached_signatures(p, len(view["rows"])))
            ):
                for row, sig in zip(view["rows"], signatures, strict=True):
                    row["signature"] = sig
            checkpoint()
            result = studio_taste.preview(state, view, request, indices, checkpoint=checkpoint)
        with _LOCK, _project_writer(p, enabled=action == "tasteAsked"):
            checkpoint()
            if _project(request["id"]) != p:
                raise ValueError("项目已切换，请重新打开")
            current = _load(p / "state.json")
            ensure_current(current)
            if action in ("tasteHoldout", "tasteHistory", "tasteReplay"):
                return result
            # A clarification claim changes no rankings or history. Read it afresh
            # so another tab cannot claim the same session or overwrite its rules.
            role = current.get("tasteRole", "photographer")
            if role in current.get("tasteAsked", {}):
                result["clarify"] = []
            if action == "tasteAsked":
                if not result["clarify"] or request.get("pairs") != result["clarify"]:
                    raise ValueError("本场已经询问或候选已变化，请重新预览")
                current.setdefault("tasteAsked", {})[role] = result["clarify"]
                _save(p, current)
                return {"pairs": result["clarify"]}
            return result
    finally:
        _PREVIEW_CHECK.reset(origin)
        with _LOCK:
            _PREVIEWS.pop(key, None)


def _brief_recall(request):
    """A slow lookup may not block another edit or return leads for an obsolete snapshot."""
    from pixcull import studio_brief

    p = _project(request["id"])

    def check():
        state = _load(p / "state.json")
        if state["revision"] != request.get("revision") or p != _project(request["id"]):
            raise ValueError("项目已在其他窗口更新，请重新打开清单")
        if state["task"]:
            raise ValueError("请先暂停检测")
        return state

    with _LOCK:
        state = check()
        items = _load(p / "inventory.json")
    rules = studio_brief.parse(request["text"])
    rows = _rows(p, state, items)
    if signatures := _cached_signatures(p, len(rows)):
        for row, sig in zip(rows, signatures, strict=True):
            row["signature"] = sig
    result = studio_brief.suggest(rows, rules, request["item"], request.get("links"))
    with _LOCK:
        check()
    return result


def _sync_read(request):
    from pixcull import studio_sync

    p = _project(request["id"])
    token = request.get("readId")
    if request["action"] == "syncCancel":
        return studio_sync.cancel_read(p, token, budget)

    # Published files are atomically replaced. Use an immutable inventory
    # snapshot and discard the result if either file moves under the reader.
    state_file, inv = p / "state.json", p / "inventory.json"
    identity = studio_sync._identity
    version = identity(state_file), identity(inv)
    state = _load(state_file)
    if type(request.get("revision")) is not int or state["revision"] != request["revision"]:
        raise ValueError("项目已变更，请重新打开同步预览")
    if state["task"]:
        raise ValueError("请先暂停检测")
    items = _catalog(inv, version[1])
    indices = _indices(request, len(items))
    scan = request["action"] == "syncScan"
    adaptive = request.get("adaptive") is True and (scan or len(indices) > 64)

    def source(i):
        return _source(p, state, items[i])

    with studio_sync.read_pass(p, token, budget, adaptive=adaptive) as check:
        if scan:
            if len(indices) > 32:
                raise ValueError("每批最多预检 32 张")
            started = time.monotonic()
            policy = budget.status(p) if adaptive else None
            if policy and policy["reason"]:
                indices = indices[:6]
            result = studio_sync.scan(indices, source, checkpoint=check)
            if policy:
                elapsed = int((time.monotonic() - started) * 1000)
                result["reason"] = policy["reason"]
                result["restMs"] = rest_ms(policy["reason"], elapsed)
        else:
            result = studio_sync.plan(state, indices, request, source, checkpoint=check)
        if version != (identity(state_file), identity(inv)):
            raise ValueError("项目已变更，请重新打开同步预览")
        return result


def command(request):
    action = request["action"]
    if action != "hear" and ("pcm" in request or "audio" in request):
        raise ValueError("音频只可用于本机识别")
    if action in {"retouchOpen", "retouchScan", "retouchCompare", "retouchRegister"}:
        from pixcull import studio_retouch

        return studio_retouch.handle(request)
    if action in {"viewSave", "viewList", "viewOpen", "viewCompare", "viewVerify", "viewForget"}:
        from pixcull import studio_revisit

        return studio_revisit.handle(request)
    if action == "productMarks":
        from pixcull.studio_product import check_marks

        return check_marks(request)
    if action in {"shotSegment", "shotSlate"}:
        from pixcull.studio_shots import check_segment

        return check_segment(request)
    if action in {"journeyBegin", "journeyNext", "journeyCancel", "journeyVerify"}:
        from pixcull import studio_journey

        return studio_journey.handle(request)
    if action in {
        "dispatchList",
        "dispatchCreate",
        "dispatchRecord",
        "dispatchProof",
        "dispatchGuide",
        "dispatchGenerate",
        "dispatchAudit",
        "dispatchImpact",
    }:
        from pixcull import studio_dispatch

        return studio_dispatch.handle(request)
    if action == "reviewCrossover":
        from pixcull.studio_crossover import review_csv

        p = _project(request["id"])
        with budget.slot(p, large=True, deadline=time.monotonic() + 4):
            if budget.suspend_analysis(p) and len(request.get("csv", "")) > 8192:
                raise ValueError("系统持续繁忙，请稍后再复核大批记录")
            return review_csv(request)
    if action == "pairedTrial":
        from pixcull.studio_trials import import_pairs, paired

        if "importJson" in request:
            return import_pairs(request["importJson"], request.get("pairs"))
        return paired(request.get("pairs"))
    if action in ("eventReview", "eventIssue", "eventBib", "stageSync"):
        from pixcull import studio_event

        return studio_event.handle(request)
    if action in {
        "archiveSave",
        "archiveRegister",
        "archiveList",
        "archiveSpot",
        "archiveCheck",
        "archiveMove",
        "archiveRestore",
    }:
        from pixcull import studio_archive

        return studio_archive.handle(request)
    if action == "catalogCompare":
        from pixcull import studio_portable

        return studio_portable.compare_projects(request)
    if action in ("catalogExport", "catalogReview", "catalogApply"):
        from pixcull import studio_portable

        return studio_portable.handle(request)
    if action in ("thumbStatus", "thumbPolicy", "thumbCancel", "thumbClear"):
        from pixcull.studio_thumbnails import pool

        project = _project(request["id"])
        result = pool.control(project, request)
        result["resources"] = budget.status(project)
        if action == "thumbStatus" or request.get("checkPause") is True:
            result["analysisPause"] = _analysis_pause(project)
        return result
    if action in ("voicePrepare", "voiceCancel"):
        from pixcull import studio_voice

        if action == "voiceCancel":
            disposition = studio_voice.turns.end(request["voiceTurn"])
            return {"cancelled": True, "disposition": disposition}
        return studio_voice.prepare(request.get("speechLanguage", "zh"), request.get("voiceTurn"))
    if action == "voiceLanguages":
        from pixcull.studio_assistant import voice_languages

        return voice_languages()
    if action == "briefRecall":
        return _brief_recall(request)
    if action in ("tastePreview", "tasteAsked", "tasteCancel", "tasteHoldout", "tasteHistory", "tasteReplay"):
        return _taste_preview(request)
    if action in (
        "probe",
        "translate",
        "hear",
        "forget",
        "modelProfiles",
        "verifyModelKey",
        "cleanupModelKey",
        "listModels",
        "saveModel",
        "removeModel",
        "removeKey",
        "checkModel",
        "checkVision",
        "modelSession",
        "modelBudget",
        "modelStats",
        "modelCap",
        "modelPoolCap",
        "modelPreview",
    ):
        from pixcull.studio_assistant import hear, translate

        return hear(request) if action == "hear" else translate(request, _base(), _write)
    if action in ("syncScan", "syncPlan", "syncCancel"):
        return _sync_read(request)
    if action in (
        "orderPreview",
        "orderStart",
        "orderStep",
        "orderStatus",
        "orderHistory",
        "orderLoupe",
        "orderVerify",
        "orderApprove",
    ):
        from pixcull import studio_orders

        return studio_orders.handle(request)
    if action == "nightTrace":
        return studio_night.trace(request)
    if action in ("productProof", "nightLoupe", "wildLoupe"):
        from pixcull.studio_field import _signature

        p = _project(request["id"])

        def pair_sources():
            state = _load(p / "state.json")
            items = _load(p / "inventory.json")
            if (
                _project(request["id"]) != p
                or type(request.get("revision")) is not int
                or state["revision"] != request["revision"]
                or request.get("itemOrder") != _item_order(items)
                or state["task"] is not None
            ):
                raise ValueError("项目已变化，请重新选择照片")
            indices = _indices(request, len(items))
            if len(indices) > 2 or indices != request["indices"]:
                raise ValueError("请选择一至两张不同的照片")
            if action == "wildLoupe":
                if len(indices) != 1:
                    raise ValueError("请只指定当前连拍帧")
                studio_night.guard(state, indices)
            if action == "productProof":
                if len(indices) != 2:
                    raise ValueError("请选择两张不同的照片")
                studio_night.guard(state, indices)
            frames = [
                (i, _source(p, state, items[i]), state.get("edits", {}).get(str(i), {}))
                for i in indices
            ]
            return frames, [_signature(path.stat()) for _, path, _ in frames]

        # Full-resolution decoding can take seconds. Allow edits while it
        # runs, then discard the result if its project or inputs changed.
        with _LOCK:
            start = pair_sources()
        with budget.slot(p, large=True, deadline=time.monotonic() + 30):
            # A request can become obsolete while another full-size job runs.
            if start != pair_sources():
                raise ValueError("照片或项目已变化，请重新对照")
            if action == "wildLoupe":
                from pixcull.studio_field import wild_loupe

                result = wild_loupe(start[0][0], request, lambda: _analysis_pause(p))
            elif action == "nightLoupe":
                paths = {i: path for i, path, _ in start[0]}
                result = studio_night.loupe(list(paths), request, paths.__getitem__)
            else:
                from pixcull.studio_product import compare

                result = compare(start[0], request)
        with _LOCK:
            if start != pair_sources():
                raise ValueError("照片或项目已变化，请重新对照")
        return result
    if action in ("toneProof", "layerProof", "outputTone", "curveProof"):
        from pixcull.studio_edit import layer_proof, tone_proof
        from pixcull.studio_field import _signature

        p = _project(request["id"])

        def snapshot():
            if p != _project(request["id"]):
                raise ValueError("项目已切换，请重新打开")
            state = _load(p / "state.json")
            items = _load(p / "inventory.json")
            if (
                type(request.get("revision")) is not int
                or request["revision"] != state["revision"]
                or state["task"] is not None
                or request.get("itemOrder") != _item_order(items)
            ):
                raise ValueError("项目已变化，请重新打开项目后取样")
            if not isinstance(request.get("indices"), list) or len(request["indices"]) != 1:
                raise ValueError("每次仅核对一张照片")
            i = _indices(request, len(items))[0]
            path = _source(p, state, items[i])
            if action == "outputTone":
                from pixcull.studio_receipt import output_frame

                target, row, batch = output_frame(p, state, items, request, i)
                return path, target, row, batch, _signature(path.stat()), _signature(target.stat())
            return path, state.get("edits", {}).get(str(i), {}), _signature(path.stat())

        with _LOCK:
            original = snapshot()
        basis = {"basis": request["basis"]} if "basis" in request else {}
        with budget.slot(p, large=True, deadline=time.monotonic() + 30):
            if action == "outputTone":
                from pixcull.studio_edit import output_tone

                if "edgePoint" in request:
                    basis["edge_point"] = request["edgePoint"]
                result = output_tone(*original[:3], request.get("rect"), **basis)
                result.update(batch=original[3], variant=request["variant"])
            elif action == "curveProof":
                from pixcull.studio_edit import curve_proof

                result = curve_proof(original[0], request.get("value"))
            elif action == "layerProof":
                result = layer_proof(
                    original[0], request.get("value"), request.get("layer"), request.get("center")
                )
            else:
                result = tone_proof(original[0], original[1], request.get("rect"), **basis)
        with _LOCK:
            if original != snapshot():
                raise ValueError("取样期间原片或配方有变，请重新取样")
        return result
    if action in (
        "stackExport",
        "stackRead",
        "stackCompare",
        "stackScan",
        "stackRegister",
        "stackWatch",
    ):
        from pixcull import studio_stack

        return studio_stack.handle(request)
    if action in (
        "inspectScene",
        "focusTrial",
        "panorama",
        "sceneVerify",
        "sceneItinerary",
        "sceneRectify",
        "sceneInterior",
        "productSeries",
        "menuReconcile",
        "sceneRevisit",
        "colorProof",
        "colorSuggest",
        "colorView",
        "colorVerify",
        "softProof",
        "albumProof",
    ):
        from pixcull import studio_inspect, studio_panorama
        from pixcull.studio_field import _signature

        p = _project(request["id"])
        with _LOCK:
            state = _load(p / "state.json")
            items = _load(p / "inventory.json")
            if type(request.get("revision")) is not int or state["revision"] != request["revision"]:
                raise ValueError("项目已变更，请重新分析")
            indices = _indices(request, len(items))
            if indices != request["indices"] or len(indices) > 24:
                raise ValueError("请选择 1–24 张不同的照片")

        def source(i):
            return _source(p, state, items[i])

        def stamp():
            # A temporary consistency check, not a portable content digest.
            files = [(i, _signature(source(i).stat())) for i in indices]
            return hashlib.sha256(repr((p.name, state["revision"], files)).encode()).hexdigest()

        if action == "sceneInterior" or (action == "sceneVerify" and "siteLinks" in request):
            from pixcull.studio_interior import verify_binding

            if request.get("itemOrder") != _item_order(items):
                raise ValueError("图库顺序已改变，请重新检查机位")
            verify_binding(request, indices, state, len(items))
            studio_night.guard(state, indices)
            if state.get("brief") and set(indices).intersection(state["brief"]["forbidden"]):
                raise ValueError("请先排除已确认的禁发照片")
        initial = stamp()
        if (action == "sceneVerify" or "stamp" in request) and initial != request.get("stamp"):
            raise ValueError("照片或选片顺序已变化，请重新分析")
        result = {}
        if action == "focusTrial":
            candidate = request.get("candidate")
            if (
                type(candidate) is not int
                or not 0 <= candidate < len(items)
                or candidate in indices
                or len(indices) >= 24
                or request.get("stamp") != initial
                or request.get("itemOrder") != _item_order(items)
                or state["task"] is not None
            ):
                raise ValueError("请先核对原序列并选择组外照片，含补拍最多 24 帧")
            trial_ids = [*indices, candidate]
            studio_night.guard(state, trial_ids)
            if state.get("brief") and set(trial_ids).intersection(state["brief"]["forbidden"]):
                raise ValueError("请先排除已确认的禁发照片")
            if state.get("manual", {}).get(str(candidate)) == "cull":
                raise ValueError("人工淘汰的照片不能直接作为补拍帧")
            trial_stamp = _signature(source(candidate).stat())
            if "trialStamp" in request and request["trialStamp"] != trial_stamp:
                raise ValueError("补拍帧已变化，请重新试插")
            with budget.slot(p, large=True, deadline=time.monotonic() + 30):
                if stamp() != initial or _signature(source(candidate).stat()) != trial_stamp:
                    raise ValueError("排队期间原片已变化，请重新试插")
                result = studio_inspect.trial_insert(request, indices, source)
            result["trialStamp"] = trial_stamp
        elif action in ("productSeries", "menuReconcile"):
            from pixcull import studio_product_series as series
            from pixcull.studio_proof import digest as menu_digest

            studio_night.guard(state, indices)
            if state.get("brief") and set(indices).intersection(state["brief"]["forbidden"]):
                raise ValueError("请先排除已确认的禁发照片")
            if any(state.get("manual", {}).get(str(i)) == "cull" for i in indices):
                raise ValueError("请先排除人工淘汰的照片")

            # A few RAWs may cost more to read than a whole row of small proxies.
            bulky = len(indices) >= 8 or sum(items[i]["size"] for i in indices) >= 64 * 1024**2
            guard = _output_guard(p, len(indices), bulky, operation="菜单版本核对")

            def fingerprint(i):
                with guard():
                    return menu_digest(source(i))

            if action == "menuReconcile":
                if request.get("itemOrder") != _item_order(items):
                    raise ValueError("图库顺序发生变化，请重新核对")
                result = series.reconcile(request, indices, fingerprint)
            else:
                result = series.review(request, indices)
                if request.get("includeMenu") is True:
                    if request.get("stamp") != initial or request.get("itemOrder") != _item_order(
                        items
                    ):
                        raise ValueError("请先核对本行原片再下载菜单")
                    result["menuHistory"] = series.archive(
                        result["series"], request.get("history"), fingerprint
                    )

        elif action in ("colorProof", "colorSuggest", "colorView", "colorVerify"):
            from pixcull import studio_color

            studio_night.guard(state, indices)
            if state.get("brief") and set(indices).intersection(state["brief"]["forbidden"]):
                raise ValueError("请先排除已确认的禁发照片")
            work = [request.get("frame")] if action == "colorView" else indices
            if any(type(i) is not int or i not in indices for i in work):
                raise ValueError("请选择选区内的一帧")
            bulky = len(work) >= 8 or sum(items[i]["size"] for i in work) >= 64 * 1024**2
            guard = _output_guard(p, len(work), bulky, operation="色彩校样")
            if action == "colorSuggest":
                result = studio_color.suggest(request, indices, source, guard)
            else:
                result = studio_color.inspect(request, indices, source, guard=guard)
        elif action in ("sceneInterior", "sceneRevisit", "softProof", "albumProof"):
            if action == "albumProof":
                from pixcull.studio_album import check as compare
            elif action == "softProof":
                from pixcull.studio_color import soft_proof as compare
            elif action == "sceneRevisit":
                from pixcull.studio_revisit import compare
            else:
                from pixcull.studio_interior import compare

            if action != "sceneInterior":
                studio_night.guard(state, indices)
                if state.get("brief") and set(indices).intersection(state["brief"]["forbidden"]):
                    raise ValueError("请先排除已确认的禁发照片")
            with budget.slot(p, large=True, deadline=time.monotonic() + 30):
                result = compare(request, indices, source)
        elif action == "sceneRectify":
            from pixcull.studio_perspective import check

            frame = request.get("frame")
            if type(frame) is not int or frame not in indices or not request.get("stamp"):
                raise ValueError("请先核对当前立面与观察帧")
            with budget.slot(p, large=True, deadline=time.monotonic() + 30):
                result = check(source(frame), state.get("edits", {}).get(str(frame), {}), request)
        elif action == "sceneItinerary":
            from pixcull.studio_privacy import itinerary

            if request.get("confirm") is not True or not request.get("stamp"):
                raise ValueError("请先核对当前序列，再按地点编排")
            result = itinerary(indices, source)
        elif action != "sceneVerify":
            analyze = studio_panorama.plan if action == "panorama" else studio_inspect.run
            with budget.slot(p, large=True, deadline=time.monotonic() + 30):
                result = analyze(request, indices, source)
        with _LOCK:
            if (
                p != _project(request["id"])
                or state["revision"] != _load(p / "state.json")["revision"]
                or items != _load(p / "inventory.json")
                or initial != stamp()
                or (action == "focusTrial" and _signature(source(candidate).stat()) != trial_stamp)
            ):
                raise ValueError("项目或原片已变更，请重新分析")
        return result | {"stamp": initial}
    if action in ("fieldScan", "fieldReview", "fieldStatus"):
        from pixcull import studio_field

        p = _project(request["id"])
        with _LOCK:
            state = _load(p / "state.json")
            if state["revision"] != request.get("revision"):
                raise ValueError("项目已变更，请重新打开现场检查")
            items = _load(p / "inventory.json")
        if action == "fieldScan":
            return studio_field.scan(request, p, state, items, _source)
        if action == "fieldStatus":
            # The saved brief always enforces bans and withdrawals. Positive
            # hints require opt-in and a current revision. Never read face data.
            links = request.get("includeLinks", False)
            saved = state.get("brief")
            if links and (not saved or saved.get("revision") != state["revision"]):
                raise ValueError("清单关联已变更，请关闭关联线索或重新确认清单")
            result = studio_field.milestones(
                request, items, brief=saved["brief"] if saved else None
            )
            if "handoff" in request:
                return_snapshot = studio_field.handoff(
                    request, items, result["stages"], lambda i: _source(p, state, items[i])
                )
                result["handoff"] = return_snapshot
            with _LOCK:
                if (
                    p != _project(request["id"])
                    or _load(p / "state.json")["revision"] != state["revision"]
                ):
                    raise ValueError("项目已变更，请重新打开现场检查")
            return result
        return studio_field.review_field(request, items)
    if action == "info":
        return metadata(request["id"], request["index"])
    if action in ("ingestPlan", "ingestStep", "ingestStatus", "ingestVerify", "ingestQueue", "ingestGroups"):
        from pixcull import studio_ingest

        return studio_ingest.handle(request)
    if action == "cardPreflight":
        from pixcull import studio_cards

        return studio_cards.preflight(request)
    if action == "audit":
        return audit(request["folder"])
    if action == "analysisCheck":
        return _analysis_check(request)
    if action == "pauseRequest":
        return {"requested": _request_pause(_project(request["id"]), request)}
    if action == "step":
        return _step(
            _project(request["id"]),
            request["task"],
            adaptive=request.get("adaptive") is True,
            prepare=request.get("prepare") is True,
        )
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
                    preflight=request.get("preflight"),
                )
            }
        p = _project(request["id"])
        with _ANALYZE, _project_writer(p, enabled=action not in ("open", "verifyPlan")):
            state = _load(p / "state.json")
            items = _load(p / "inventory.json")
            if action == "open":
                view = _view(p, state, items)
                # A live writer may also own a pending file. Never delete it or
                # treat it as a newer version, even when its JSON is complete.
                if any(p.glob(".pixcull-state-*.pending")):
                    view["statePending"] = True
                return view
            if action == "verifyPlan":
                # Read only. Permanent changes still go through _change's own revision check.
                revision = request.get("revision")
                if (
                    type(revision) is not int
                    or revision != state["revision"]
                    or state["task"] != request.get("task")
                    or request.get("itemOrder") != _item_order(items)
                ):
                    return {"current": False}
                indices = request.get("indices")
                if not isinstance(indices, list) or (
                    indices and _indices(request, len(items)) != indices
                ):
                    raise ValueError("请选择有效照片")
                return {"current": True}
            return _change(p, state, items, request)
