"""Compare repeat architectural shots in one explicitly selected shot-list view."""

from __future__ import annotations

import math

import cv2
import numpy as np

from pixcull import studio_inspect as lab
from pixcull.studio_shots import PREFIX, line


def _points(data, count):
    if not (
        isinstance(data, list)
        and len(data) == count
        and all(
            isinstance(point, list)
            and len(point) == 2
            and all(type(v) in (int, float) and math.isfinite(v) and 0 <= v <= 1 for v in point)
            for point in data
        )
    ):
        raise ValueError("请在预览画面内标记对应点")
    return np.asarray(data, dtype=np.float64)


def _fit(points, ref, other):
    # Fit only a rotation, uniform scale and translation. Reject collapsed triangles.
    pairs = _points(points, 6)
    x = pairs[1::2] * other.shape[::-1]
    y = pairs[::2] * ref.shape[::-1]
    for coords, image in ((x, other), (y, ref)):
        triangle = np.linalg.det(coords[1:] - coords[0])
        if abs(triangle) < image.size * 0.025:
            return None
    a = np.vstack((x[:, 0], x[:, 1], np.ones(3), np.zeros(3))).T
    b = np.vstack((x[:, 1], -x[:, 0], np.zeros(3), np.ones(3))).T
    u, v, tx, ty = np.linalg.lstsq(np.vstack((a, b)), y.T.ravel(), rcond=None)[0]
    mat = np.array([[u, v, tx], [-v, u, ty]])
    error = np.max(np.linalg.norm(x @ mat[:, :2].T + mat[:, 2] - y, axis=1))
    if not 0.55 <= math.hypot(u, v) <= 1.8 or u <= 0 or error > max(3, min(ref.shape) * 0.018):
        return None
    return {"matrix": mat.tolist(), "error": round(float(error), 2)}


def compare(req, ids, source):
    labels = req.get("views")
    if (
        len(ids) != 2
        or not isinstance(labels, list)
        or len(labels) != 2
        or any(not isinstance(x, str) or not x.startswith(PREFIX) for x in labels)
    ):
        raise ValueError("请分别指定历史视角与复拍视角")
    views = [line(x) for x in labels]
    fields = views[0]["fields"][:4]
    if any(
        v["kind"] != "space" or v["state"] not in ("必拍", "备选") or v["fields"][:4] != fields
        for v in views
    ) or any(k.strip() in ("—", "-", "未知", "?") for k in fields):
        raise ValueError("楼层、房间、机位或朝向不明确或不一致，不能配对")
    lights = req.get("lights")
    if not (
        isinstance(lights, list)
        and len(lights) == 2
        and all(v in ("day", "dusk", "night", "flash", "ambient", "unknown") for v in lights)
    ):
        raise ValueError("请指定两张照片的灯光方案")
    window = req.get("window", [])
    if window != []:
        bounds = _points(window, 2)
        lower, upper = bounds.min(0), bounds.max(0)
        if min(upper - lower) < 0.03:
            raise ValueError("窗口太小，请重新指定对角")
        window = [lower.tolist(), upper.tolist()]

    def grey(i):
        rgb = lab.preview(lab.identity(source(i)))[1]
        return cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)

    ref, other = map(grey, ids)
    controls = req.get("controls", [])
    auto = controls == []
    fit = lab.registration(ref, other, panorama=True) if auto else _fit(controls, ref, other)
    result = {
        "method": "auto" if auto else "manual",
        "lights": lights,
        "window": window,
        "overlap": None,
        "changed": None,
        "windowChange": None,
        "matrix": None,
        "error": None,
        "controls": controls,
        "outline": [],
    }
    if not fit:
        return result
    m = np.asarray(fit["matrix"])
    h, w = ref.shape
    footprint = cv2.warpAffine(np.ones_like(other), m, (w, h), flags=cv2.INTER_NEAREST)
    mask = footprint > 0
    if mask.mean() < 0.2:
        return result
    contour = max(
        cv2.findContours(footprint, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0],
        key=cv2.contourArea,
    )
    hull = cv2.approxPolyDP(contour, 1.5, True).reshape(-1, 2)
    aligned = cv2.warpAffine(other, m, (w, h))
    delta = aligned.astype(np.int16) - ref
    changed = np.abs(delta - np.median(delta[mask])) > 32
    result.update(
        overlap=round(100 * float(mask.mean()), 1),
        changed=round(100 * float(changed[mask].mean()), 1),
        matrix=fit["matrix"],
        error=fit["error"],
        outline=(hull / [w, h]).round(5).tolist(),
    )
    if window:
        x, y = np.floor(lower * [w, h]).astype(int)
        r, b = np.ceil(upper * [w, h]).astype(int)
        valid = mask[y:b, x:r]
        if valid.size >= 64 and valid.mean() >= 0.9:
            result["windowChange"] = round(100 * float(changed[y:b, x:r][valid].mean()), 1)
    return result


# The local index belongs to the source project. It never contains a preview, path
# or client/room label. Explicit removal invalidates outstanding comparison tickets.
_BOOK = "viewpoints.json"
_LIGHTS = ("day", "dusk", "night", "flash", "ambient", "unknown")


def _location(request):
    from pixcull.studio_proof import token

    name = request.get("location")
    raw = request.get("view")
    if not isinstance(name, str) or not 2 <= len(name.strip()) <= 32 or not name.isprintable():
        raise ValueError("请填写 2 至 32 字的场地代号")
    if not isinstance(raw, str) or not raw.startswith(PREFIX):
        raise ValueError("请选择空间清单中的机位")
    view = line(raw)
    fields = view["fields"][:4]
    if (
        view["kind"] != "space"
        or view["state"] not in ("必拍", "备选")
        or len(fields) != 4
        or any(s.strip() in ("", "—", "-", "未知", "?") for s in fields)
    ):
        raise ValueError("楼层、房间、机位或朝向不明确，无法引用")
    return token("pixcull.view.v1", name.strip(), fields)


def _book(project):
    from pixcull import studio

    path = project / _BOOK
    if path.is_symlink():
        raise ValueError("机位索引不支持链接")
    if not path.exists():
        return []
    if not path.is_file() or path.stat().st_size > 256 * 1024:
        raise ValueError("机位索引过大或不可读")
    entries = studio._load(path)
    if (
        not isinstance(entries, list)
        or len(entries) > 256
        or any(
            not isinstance(e, dict)
            or set(e) != {"key", "location", "frame", "source", "light", "saved"}
            or type(e["frame"]) is not int
            or e["frame"] < 0
            or e["light"] not in _LIGHTS
            or not all(isinstance(e[k], str) for k in ("key", "location", "source", "saved"))
            for e in entries
        )
    ):
        raise ValueError("机位索引格式异常")
    return entries


def _label(project, entry, current):
    return {
        "ref": project.name + "." + entry["key"],
        "saved": entry["saved"],
        "here": project == current,
        "light": entry["light"],
        "number": entry["frame"] + 1,
    }


def _listed(project, location):
    from pixcull import studio

    rows = []
    unreadable = 0
    for path in studio._base().glob("*/" + _BOOK):
        try:
            owner = studio._project(path.parent.name)
            rows.extend(
                _label(owner, e, project) for e in _book(owner) if e["location"] == location
            )
        except (OSError, ValueError):
            unreadable += 1
    return {
        "entries": sorted(rows, key=lambda r: r["saved"], reverse=True),
        "unreadable": unreadable,
    }


def _eligible(project, frame, request=None, cache=None):
    from pixcull import studio, studio_night
    from pixcull.studio_field import _signature

    # Re-check identity on each pass but only parse a stable project once per command.
    # Keep only this frame and the order token, never a gallery across requests.
    files = (project / "state.json", project / "inventory.json")

    def signatures():
        return tuple(_signature(path.stat()) for path in files)

    if type(frame) is not int or frame < 0:
        raise ValueError("请选择本机位的候选照片")
    key = (project, frame, request is not None)
    snapshot = signatures()
    if cache is not None and key in cache:
        prior, state, item, order = cache[key]
        if snapshot != prior:
            raise ValueError("项目或图库已变化，请重新核对")
    else:
        state, items = map(studio._load, files)
        if frame >= len(items):
            raise ValueError("请选择本机位的候选照片")
        item = items[frame]
        order = studio._item_order(items) if request is not None else None
        if signatures() != snapshot:
            raise ValueError("读取期间项目已变化，请重新核对")
        if cache is not None:
            cache[key] = (snapshot, state, item, order)
    if request is not None and (
        type(request.get("revision")) is not int
        or state["revision"] != request["revision"]
        or order != request.get("itemOrder")
    ):
        raise ValueError("项目或图库已变化，请重新核对")
    studio_night.guard(state, [frame])
    if state.get("manual", {}).get(str(frame)) == "cull" or frame in (state.get("brief") or {}).get(
        "forbidden", []
    ):
        raise ValueError("禁发或淘汰照片不可作为复拍参考")
    path = studio._source(project, state, item)
    return path, _signature(path.stat()), state["revision"]


def _linked(request, location):
    from pixcull import studio

    ref = request.get("ref")
    if not isinstance(ref, str) or ref.count(".") != 1:
        raise ValueError("请选择历史机位")
    uid, key = ref.split(".")
    owner = studio._project(uid)
    for entry in _book(owner):
        if entry["key"] == key and entry["location"] == location:
            return owner, entry
    raise ValueError("引用已撤回或场地、楼层、房间、机位、朝向不符")


def _change(request, current, location):
    from datetime import datetime
    from uuid import uuid4

    from pixcull import studio

    if request.get("confirm") is not True:
        raise ValueError("请先确认机位记录操作")
    remove = request["action"] == "viewForget"
    owner = _linked(request, location)[0] if remove else current
    with studio._LOCK, studio._project_writer(owner):
        entries = _book(owner)
        if remove:
            _, entry = _linked(request, location)
            entries.remove(entry)
            outcome = "removed"
        else:
            frame, light = request.get("frame"), request.get("light")
            if light not in _LIGHTS:
                raise ValueError("请选择参考灯光")
            _, source, _ = _eligible(current, frame, request)
            if any(e["location"] == location and e["frame"] == frame for e in entries):
                raise ValueError("本帧已登记。如需更换记录，请先撤回原引用")
            if len(entries) >= 256:
                raise ValueError("本项目已登记 256 条，请先撤回不用的引用")
            entry = {
                "location": location,
                "frame": frame,
                "source": source,
                "light": light,
                "saved": datetime.now().astimezone().isoformat(timespec="seconds"),
                "key": uuid4().hex,
            }
            entries.append(entry)
            outcome = "saved"
        studio._write(owner / _BOOK, studio._json(entries))
        return {"outcome": outcome, **_label(owner, entry, current)}


def handle(request):
    """User-initiated local references, revalidated on open, align and export."""
    import base64
    import time

    from pixcull import studio
    from pixcull.studio_proof import token

    current = studio._project(request["id"])
    location = _location(request)
    action = request["action"]
    if action == "viewList":
        return _listed(current, location)
    if action in ("viewSave", "viewForget"):
        return _change(request, current, location)

    cache = {}

    def snapshot():
        owner, entry = _linked(request, location)
        prior, source, revision = _eligible(owner, entry["frame"], cache=cache)
        if source != entry["source"]:
            raise ValueError("历史原片已变化，请撤回并重新登记")
        photo, signature, version = _eligible(current, request.get("frame"), request, cache=cache)
        if prior.samefile(photo):
            raise ValueError("历史与复拍引用同一原片，请换一张候选")
        stamp = token(
            entry, owner.name, revision, current.name, version, signature, request["frame"]
        )
        return stamp, owner, entry, prior, photo

    stamp, owner, entry, prior, photo = snapshot()
    if action != "viewOpen" and request.get("stamp") != stamp:
        raise ValueError("机位引用或项目已变化，请重新载入")
    result = {}
    if action == "viewOpen":
        payload = studio.image(owner.name, entry["frame"], "inspection")
        result = {"preview": base64.b64encode(payload).decode("ascii"), "light": entry["light"]}
    elif action == "viewCompare":
        lights = request.get("lights")
        if not isinstance(lights, list) or len(lights) != 2 or lights[0] != entry["light"]:
            raise ValueError("历史灯光与登记不符，请重新载入")
        pair = request | {"views": [request["view"], request["view"]]}
        with studio.budget.slot(current, large=True, deadline=time.monotonic() + 8):
            if snapshot()[0] != stamp:
                raise ValueError("排队期间机位引用已变化")
            result = compare(pair, [0, 1], (prior, photo).__getitem__)
    elif action != "viewVerify":
        raise ValueError("不支持的复拍操作")
    if snapshot()[0] != stamp:
        raise ValueError("历史机位或复拍照片已变化，请重新核对")
    return result | {"stamp": stamp}
