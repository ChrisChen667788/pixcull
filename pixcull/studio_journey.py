"""Local trip sheets. Chunk EXIF reads, then group the entire acquisition order."""

from __future__ import annotations

import hashlib
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from PIL import Image

from pixcull import studio, studio_field, studio_inspect, studio_night, studio_privacy
from pixcull.io.formats import RAW_EXTS
from pixcull.studio_resources import budget

_LOCK = threading.Lock()
_TOURS = {}
_LIMIT = 1200
_LEVELS = ((-2, 0, 2), (-1, 0, 1), tuple(range(-2, 3)), tuple(range(-3, 4)))
_STALE = "选区、项目或介质已改变，请重新读取合集"


@dataclass
class _Tour:
    path: Path
    revision: int
    order: str
    ids: list
    sources: dict
    levels: tuple
    gap: int
    zone: int | None
    records: list = field(default_factory=list)
    aliases: dict = field(default_factory=dict)
    salt: bytes = field(default_factory=lambda: uuid.uuid4().bytes)
    busy: bool = False
    seen: float = field(default_factory=time.monotonic)


def _frame(tour, i, source):
    path = source(i)
    before = studio_field._signature(path.stat())
    meta = studio_field.describe(path)
    if studio_field.capture_issue(meta):
        meta = meta | {"zone": None, "local": None, "utc": None}
    site = None
    if path.suffix.lower() not in RAW_EXTS:
        with Image.open(path) as image:
            tags = image.getexif()
            gps = studio_privacy._coordinates(tags.get_ifd(34853)) if 34853 in tags else None
            if gps is not None:
                # The temporary lookup key is unique to this read. No
                # coordinates, EXIF strings or camera IDs go to the page.
                cell = tuple(round(v, 2) for v in gps)
                key = hashlib.blake2b(repr(cell).encode(), key=tour.salt, digest_size=16).digest()
                site = tour.aliases.setdefault(key, len(tour.aliases) + 1)
    if before != studio_field._signature(source(i).stat()):
        raise ValueError(_STALE)
    return {k: meta[k] for k in ("camera", "model", "focal", "zone", "local", "utc", "ev")} | {
        "i": i,
        "site": site,
        "signature": before,
    }


def _clock(rec, zone):
    seconds = rec["local"]
    if seconds is None or (zone is not None and rec["utc"] is None):
        return "", "未确定"
    if zone is not None:
        seconds = rec["utc"] + zone * 60
    try:
        at = datetime.fromtimestamp(seconds, UTC)
        date = (at - timedelta(hours=4)).date().isoformat()
    except (ValueError, OverflowError, OSError):
        return "", "未确定"
    h = at.hour
    return date, ("夜间" if h < 4 or h >= 20 else "清晨" if h < 9 else "日间" if h < 16 else "傍晚")


def _group(tour):
    records = tour.records
    by_id = {r["i"]: r for r in records}
    boundaries = [
        b["i"]
        for a, b in zip(records, records[1:], strict=False)
        if a["site"] != b["site"]
        or _clock(a, tour.zone)[0] != _clock(b, tour.zone)[0]
        or a["local"] is None
        or b["local"] is None
    ]
    groups = []
    for bracket in studio_inspect.brackets(records, tour.levels, tour.gap, boundaries):
        certain = not any(bracket[k] for k in ("missing", "repeat", "unknown", "unverified"))
        indices = bracket["indices"]
        for members in [indices] if certain else [[i] for i in indices]:
            r = by_id[members[0]]
            day, period = _clock(r, tour.zone)
            neutral = next(
                (i for i in members if by_id[i]["ev"] is not None and abs(by_id[i]["ev"]) < 0.12),
                members[0],
            )
            groups.append(
                {
                    "members": members,
                    "cover": neutral,
                    "day": day,
                    "period": period,
                    "place": f"地点 {r['site']}" if r["site"] else "",
                }
            )
    return {
        "groups": groups,
        "unknownZone": sum(r["zone"] is None for r in records),
        "zoneCount": len({r["zone"] for r in records if r["zone"] is not None}),
    }


def _stamp(p, state, items, ids):
    snapshots = [
        (i, studio_field._signature(studio._source(p, state, items[i]).stat())) for i in ids
    ]
    return _token(p, state["revision"], snapshots)


def _token(p, rev, snapshots):
    return hashlib.sha256(studio._json([p.name, rev, snapshots])).hexdigest()


def _validate(p, req):
    state = studio._load(p / "state.json")
    items = studio._load(p / "inventory.json")
    if (
        type(req.get("revision")) is not int
        or state["revision"] != req["revision"]
        or state.get("task")
        or studio._item_order(items) != req.get("itemOrder")
    ):
        raise ValueError(_STALE)
    return state, items


def _start(p, req, state, items):
    raw = req.get("indices")
    if (
        not isinstance(raw, list)
        or not 1 <= len(raw) <= _LIMIT
        or raw != sorted(studio._indices(req, len(items)))
    ):
        raise ValueError("请按图库顺序选择 1–1200 张不同照片")
    studio_night.guard(state, raw)
    if set((state.get("brief") or {}).get("forbidden", [])).intersection(raw):
        raise ValueError("合集包含禁交照片，请移出选区")
    if req["action"] == "journeyVerify":
        token = _stamp(p, state, items, raw)
        if token != req.get("stamp"):
            raise ValueError(_STALE)
        _validate(p, req)
        return {"stamp": token}
    zone, gap, levels = req.get("zone"), req.get("gap"), req.get("levels")
    if req.get("confirm") is not True:
        raise ValueError("请先允许本次读取地点与时间")
    if zone is not None and (type(zone) is not int or not -720 <= zone <= 840 or zone % 15):
        raise ValueError("请核对目的地时区")
    if (
        type(gap) is not int
        or not 1 <= gap <= 600
        or not isinstance(levels, list)
        or any(type(n) is not int for n in levels)
        or tuple(levels) not in _LEVELS
    ):
        raise ValueError("请核对曝光档位和间隔")
    key = uuid.uuid4().hex
    tour = _Tour(
        p,
        state["revision"],
        req["itemOrder"],
        raw[:],
        {i: items[i] for i in raw},
        tuple(levels),
        gap,
        zone,
    )
    with _LOCK:
        for k, old in list(_TOURS.items()):
            if not old.busy and time.monotonic() - old.seen >= 300:
                del _TOURS[k]
        if len(_TOURS) >= 8:
            raise ValueError("正在整理其他合集，请先结束或关闭旧任务")
        _TOURS[key] = tour
    return {"ticket": key, "done": 0, "total": len(raw)}


def _step(key, tour, req):
    p = tour.path
    # Retain just the selected inventory between chunks. Validate the full
    # catalog at both ends, not once per pair of frames on a slow source.
    items = tour.sources
    state = studio._load(p / "state.json")
    if (
        tour.revision != state["revision"]
        or state.get("task")
        or type(req.get("revision")) is not int
        or tour.revision != req["revision"]
        or tour.order != req.get("itemOrder")
    ):
        raise ValueError(_STALE)

    def source(i):
        return studio._source(p, state, items[i])

    policy = budget.status(p)
    start = len(tour.records)
    then = time.monotonic()
    for i in tour.ids[start : start + policy["batch"]]:
        with budget.slot(p, large=True, deadline=time.monotonic() + 15):
            with _LOCK:
                if _TOURS.get(key) is not tour:
                    raise ValueError("本次编排已停止")
            if source(i).suffix.lower() in RAW_EXTS and budget.suspend_analysis(p):
                return {"done": len(tour.records), "paused": True}
            tour.records.append(_frame(tour, i, source))
    done = len(tour.records)
    if done < len(tour.ids):
        from pixcull.studio_resources import rest_ms

        return {
            "done": done,
            "restMs": rest_ms(policy["reason"], int((time.monotonic() - then) * 1000)),
        }
    stamp = _token(p, tour.revision, [(r["i"], r["signature"]) for r in tour.records])
    if stamp != _stamp(p, state, items, tour.ids):
        raise ValueError(_STALE)
    _validate(p, req)
    return _group(tour) | {"done": done, "stamp": stamp}


def handle(req):
    p = studio._project(req["id"])
    if req["action"] in {"journeyBegin", "journeyVerify"}:
        return _start(p, req, *_validate(p, req))
    key = req.get("ticket")
    with _LOCK:
        tour = _TOURS.get(key) if isinstance(key, str) else None
        if tour is None or tour.path != p:
            raise ValueError("编排已结束，请重新读取")
        if req["action"] == "journeyCancel":
            del _TOURS[key]
            return {"cancelled": True}
        if tour.busy or type(req.get("start")) is not int or req["start"] != len(tour.records):
            raise ValueError("读取进度有变，请核对后重试")
        if time.monotonic() - tour.seen >= 300:
            del _TOURS[key]
            raise ValueError("编排已过期，请重新读取")
        tour.busy = True
    result = None
    try:
        result = _step(key, tour, req)
    except (OSError, SyntaxError, TypeError, Image.DecompressionBombError):
        raise ValueError("照片断连或元数据无法读取，已停止编排") from None
    finally:
        with _LOCK:
            cancelled = _TOURS.get(key) is not tour
            if not cancelled and (result is None or "groups" in result):
                del _TOURS[key]
            tour.busy = False
            tour.seen = time.monotonic()
    if cancelled:
        raise ValueError("本次编排已停止")
    return result
