"""Read-only batch recipe planning and revision-bound publication for Studio."""

import hashlib
import json
import re
import threading
import time
from collections import Counter, OrderedDict
from contextlib import ExitStack, contextmanager
from functools import lru_cache

from PIL import Image

from pixcull.io.formats import RAW_EXTS
from pixcull.studio_edit import LIMITS, validate
from pixcull.studio_resources import SlotCancelledError

CROP = {"x", "y", "aspect", "rotate", "mirror", "straighten"}
TONES = (set(LIMITS) - CROP) | {"curve"}


def _primary_with_thumbnails(image):
    """MPF camera JPEGs may contain a full-size photo plus dependent previews."""
    if image.format != "MPO":
        return False
    entries = getattr(image, "mpinfo", {}).get(0xB002, ())
    if not isinstance(entries, (list, tuple)) or not 1 < len(entries) == image.n_frames:
        return False
    for i, entry in enumerate(entries):
        if not isinstance(entry, dict):
            return False
        attr = entry.get("Attribute")
        if not isinstance(attr, dict) or attr.get("ImageDataFormat") != "JPEG":
            return False
        if i == 0:
            if attr.get("MPType") != "Baseline MP Primary Image" or not attr.get(
                "DependentParentImageFlag"
            ):
                return False
        elif not attr.get("DependentChildImageFlag") or attr.get("MPType") not in (
            "Large Thumbnail (VGA Equivalent)",
            "Large Thumbnail (Full HD Equivalent)",
        ):
            return False
    return True


def _identity(path):
    st = path.stat()
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


@lru_cache(maxsize=16384)
def _geometry(path, identity):
    # Only cache immutable header data. Recheck file identity on preview and commit.
    embedded = False
    if path.suffix.lower() in RAW_EXTS:
        import rawpy

        try:
            with rawpy.RawPy() as raw:
                raw.open_file(str(path))
                w, h = raw.sizes.width, raw.sizes.height
                swap = raw.sizes.flip in (5, 6)
        except rawpy.LibRawError as exc:
            raise ValueError("无法读取 RAW 文件头") from exc
    else:
        with Image.open(path) as image:
            w, h = image.size
            swap = image.getexif().get(274) in (5, 6, 7, 8)
            if image.format == "TIFF" and image.tag_v2.get(258, (8,))[0] > 16:
                raise ValueError("不支持的色深")
            if getattr(image, "n_frames", 1) > 1:
                if not _primary_with_thumbnails(image):
                    raise ValueError("多帧文件请单独处理")
                embedded = True
    if _identity(path) != identity:
        raise ValueError("预检期间文件已更改")
    return w, h, swap, embedded


def sample_stamp(state, index, identity, draft):
    """Bind the pair to its source and recipe, including JS number round trips."""

    def normalized(value):
        if isinstance(value, float) and value.is_integer():
            return int(value)
        if isinstance(value, list):
            return [normalized(v) for v in value]
        if isinstance(value, dict):
            return {k: normalized(v) for k, v in value.items()}
        return value

    fields = [state["id"], state["revision"], index, identity, normalized(draft)]
    return hashlib.sha256(json.dumps(fields, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _shape(path, stored, identity):
    w, h, swap, embedded = _geometry(path, identity)
    if swap != bool(stored.get("rotate", 0) % 2):
        w, h = h, w
    return ("横幅" if w > h else "竖幅" if h > w else "方形"), embedded


_READ_ERRORS = (ValueError, OSError, ImportError, RuntimeError, Image.DecompressionBombError)


# A read token belongs only to one preflight, never to the write operation.
_read_lock = threading.Lock()
_active_reads = {}
_cancelled_reads = OrderedDict()


def _read_key(project, token):
    if not isinstance(token, str) or not re.fullmatch("[a-f0-9]{32}", token):
        raise ValueError("同步预检编号无效")
    return project, token


def cancel_read(project, token, gate):
    key = _read_key(project, token)
    with _read_lock:
        # The cancel can overtake a request or arrive between scan windows.
        _cancelled_reads[key] = True
        if len(_cancelled_reads) > 128:
            _cancelled_reads.popitem(last=False)
        stop = _active_reads.get(key)
        if stop:
            stop.set()
    if stop:
        gate.wake()
    return {"cancelled": stop is not None}


@contextmanager
def read_pass(project, token, gate, *, adaptive=False):
    """Admit bounded header reads. Never convert a stop into an unreadable photo."""
    key = _read_key(project, token) if token is not None else (project, object())
    stop = threading.Event()
    with _read_lock:
        if key in _cancelled_reads:
            raise ValueError("同步预检已取消")
        if key in _active_reads or len(_active_reads) >= 16:
            raise ValueError("已有同步预检排队，请稍后重试")
        _active_reads[key] = stop
    try:
        with ExitStack() as slots:
            left = 0

            def check():
                nonlocal left
                if stop.is_set():
                    raise ValueError("同步预检已取消")
                if not left:
                    slots.close()
                    slots.enter_context(
                        gate.slot(project, deadline=time.monotonic() + 25, cancelled=stop)
                    )
                    left = 6 if gate.status(project)["reason"] else 24
                if adaptive and gate.suspend_analysis(project):
                    raise ValueError("当前系统负载持续过高或内存紧张。请稍后重新预检。")
                left -= 1

            yield check
            if stop.is_set():
                raise ValueError("同步预检已取消")
    except SlotCancelledError:
        raise ValueError("同步预检已取消") from None
    finally:
        with _read_lock:
            _active_reads.pop(key, None)


def scan(indices, source, *, checkpoint=None):
    """Warm a small read-only batch. Only the full plan can issue a commit token."""
    if len(indices) > 32:
        raise ValueError("每批最多预检 32 张")
    unavailable = 0
    for i in indices:
        if checkpoint:
            checkpoint()
        try:
            path = source(i)
            _geometry(path, _identity(path))
        except _READ_ERRORS:
            unavailable += 1
    return {"checked": len(indices), "unavailable": unavailable}


def _samples(rows, anchor, recheck=None):
    """Reserve the reference and a real edit before filling across the sequence."""
    if len(rows) <= 8:
        return rows
    positions = {next(i for i, row in enumerate(rows) if row["i"] == anchor)}
    # A field change or a reconnected volume can displace a failed sample.
    # Prefer its retry, keeping the reference and at least one changed target.
    if recheck is not None:
        positions.update(i for i, row in enumerate(rows) if row["i"] == recheck)
    if not any(rows[i]["changed"] and rows[i]["i"] != anchor for i in positions):
        for i, row in enumerate(rows):
            if row["changed"] and row["i"] != anchor:
                positions.add(i)
                break
    # Cover each orientation and flag before filling across the sequence.
    shapes = {rows[i]["shape"] for i in positions}
    for i, row in enumerate(rows):
        if row["shape"] not in shapes:
            positions.add(i)
            shapes.add(row["shape"])
    for field in ("masked", "cropped", "raw", "embedded"):
        if len(positions) == 8:
            break
        if not any(rows[i][field] for i in positions):
            index = next((i for i, row in enumerate(rows) if row[field]), None)
            if index is not None:
                positions.add(index)
    for step in (0, 7, 3, 5, 1, 2, 4, 6):
        if len(positions) >= 8:
            break
        positions.add(round((len(rows) - 1) * step / 7))
    return [rows[i] for i in sorted(positions)]


def plan(state, indices, request, source, *, checkpoint=None):
    draft = validate(request.get("value"))
    fields = request.get("fields")
    anchor = request.get("anchor")
    if type(anchor) is not int or anchor not in indices:
        raise ValueError("请把当前照片加入选择")
    protected = request.get("locked", [])
    selectable = set(indices) - {anchor}
    if (
        not isinstance(protected, list)
        or any(type(i) is not int or i not in selectable for i in protected)
        or len(protected) != len(set(protected))
    ):
        raise ValueError("只可锁定选区中的非参考照片")
    locked = set(protected)
    copy_masks = request.get("copyMasks", False)
    if type(copy_masks) is not bool or (copy_masks and not draft.get("masks")):
        raise ValueError("请先建立参考蒙版")
    if (
        not isinstance(fields, list)
        or (not fields and not copy_masks)
        or any(not isinstance(k, str) or k not in (TONES & draft.keys()) | {"crop"} for k in fields)
    ):
        raise ValueError("请选择要同步的调节参数，局部蒙版仅保留在原照片上")
    keys = set(fields)
    crop = "crop" in keys
    keys.discard("crop")
    if crop:
        keys.update(CROP)

    def canvas(path, identity, settings):
        w, h, swap, embedded = _geometry(path, identity)
        if path.suffix.lower() in RAW_EXTS or embedded:
            return None
        return ((h, w) if swap else (w, h), tuple(settings.get(k) for k in sorted(CROP)))

    if copy_masks:
        if checkpoint:
            checkpoint()
        anchor_path = source(anchor)
        reference = canvas(anchor_path, _identity(anchor_path), draft)
        if reference is None:
            raise ValueError("请用已显影的单张图像作为蒙版参考")
    identities = []
    saved = state.get("edits", {})
    updates = saved.copy()
    rows = []
    skipped = []
    for i in indices:
        if i in locked:
            continue
        if checkpoint:
            checkpoint()
        before = saved.get(str(i), {})
        problem = ""
        try:
            path = source(i)
            identity = _identity(path)
        except ValueError as exc:
            # _source only raises user-facing validation messages. Do not expose OS paths.
            problem = str(exc) or "原片不可用，请重新连接目录"
        except OSError:
            problem = "读取原片失败，请检查磁盘连接和访问权限"
        if not problem:
            try:
                shape, embedded = _shape(path, before, identity)
                identities.append((i, identity))
            except _READ_ERRORS as exc:
                if str(exc) in {"多帧文件请单独处理", "不支持的色深", "预检期间文件已更改"}:
                    problem = str(exc)
                else:
                    problem = "无法读取照片信息，请检查文件和解码支持"
        if problem:
            if i == anchor:
                raise ValueError(f"参考照片不可用。{problem}")
            skipped.append({"i": i, "reason": problem})
            continue
        # The active draft is committed as shown. Other photos keep all unselected fields.
        after = (
            draft
            if i == anchor
            else {k: v for k, v in before.items() if k not in keys}
            | {k: v for k, v in draft.items() if k in keys}
        )
        if i != anchor and before.get("masks") and any(after.get(k) != before.get(k) for k in CROP):
            skipped.append({"i": i, "reason": "已有局部蒙版，裁切改变会导致位置偏移"})
            continue
        if copy_masks and i != anchor:
            if before.get("masks") or canvas(path, identity, after) != reference:
                skipped.append({"i": i, "reason": "已有蒙版或几何不一致，未复制"})
                continue
            after = {**after, "masks": draft["masks"]}
        validate(after)
        if after:
            updates[str(i)] = after
        else:
            updates.pop(str(i), None)
        rows.append(
            {
                "i": i,
                "shape": shape,
                "embedded": embedded,
                "raw": path.suffix.lower() in RAW_EXTS,
                "cropped": bool(before.keys() & CROP),
                "masked": bool(before.get("masks")),
                "changed": after != before,
            }
        )
    changing = [row["i"] for row in rows if row["changed"]]
    token = hashlib.sha256(
        json.dumps(
            [
                state["id"],
                state["revision"],
                indices,
                anchor,
                sorted(keys),
                sorted(locked),
                copy_masks,
                draft,
                rows,
                skipped,
                identities,
            ],
            sort_keys=True,
            allow_nan=False,
        ).encode()
    ).hexdigest()
    recheck = request.get("recheck")
    if recheck is not None and (type(recheck) is not int or recheck not in indices):
        raise ValueError("请重新选择需要复核的样片")
    selected = _samples(rows, anchor, recheck)
    needed = {row["i"] for row in selected}
    stamps = {
        i: sample_stamp(state, i, stamp, updates.get(str(i), {}))
        for i, stamp in identities if i in needed
    }
    samples = [
        dict(
            row,
            before=saved.get(str(row["i"]), {}),
            after=updates.get(str(row["i"]), {}),
            syncStamp=stamps[row["i"]],
        )
        for row in selected
    ]
    result = {
        "token": token,
        "changing": changing,
        "locked": sorted(locked),
        "skipped": skipped,
        "samples": samples,
        "orientations": sorted({row["shape"] for row in rows}),
        "counts": dict(Counter(row["shape"] for row in rows)),
        "embedded": sum(row["embedded"] for row in rows),
        "cropped": sum(row["cropped"] for row in rows),
        "masked": sum(row["masked"] for row in rows),
    }
    if request["action"] == "syncPlan":
        return result
    if request.get("token") != token:
        raise ValueError("同步范围或原片已更改，请重新预览")
    if not changing:
        raise ValueError("没有需要同步的变化")
    # An unavailable file must never silently turn a full selection into a partial edit.
    acknowledged = request.get("acknowledgedSkips", [])
    if (
        not isinstance(acknowledged, list)
        or any(type(i) is not int for i in acknowledged)
        or acknowledged != [row["i"] for row in skipped]
    ):
        raise ValueError("请先核对跳过清单，确认只同步其余照片")
    # A slow volume can disappear while a later header is being read. Recheck the
    # early files at the commit boundary, without re-decoding any image.
    try:
        for i, identity in identities:
            if _identity(source(i)) != identity:
                raise ValueError
    except _READ_ERRORS:
        raise ValueError("同步期间原片已变化或离线，请重新连接并预检") from None
    state["edits"] = updates
    return None
