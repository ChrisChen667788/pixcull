"""Read-only EXIF checks for night sequences. Never infer a dark frame from brightness."""

from __future__ import annotations

import math

from pixcull.studio_field import _signature, describe
from pixcull.studio_proof import token


def _range(value, low, high):
    return type(value) in (float, int) and low <= value <= high


def is_dark(state, i):
    return state.get("night", {}).get(str(i), {}).get("role") == "dark"


def guard(state, indices):
    if any(is_dark(state, i) for i in indices):
        raise ValueError("包含暗场校准帧，请从交付选区移除")


def _settings(row):
    if (
        not isinstance(row, dict)
        or row.keys() != {"role", "temperature", "tracker"}
        or row["role"] not in ("unknown", "light", "dark")
        or row["tracker"] not in ("unknown", "on", "off")
        or (row["temperature"] is not None and not _range(row["temperature"], -100, 100))
    ):
        raise ValueError("请核对帧类型、跟踪器和传感器温度")
    return row.copy()


def _mismatch(light, dark):
    fields = ("camera", "iso", "seconds", "focal", "temperature")
    missing = []
    different = []
    for field in fields:
        a, b = light.get(field), dark.get(field)
        if a is None or b is None or (field in ("iso", "seconds", "focal") and min(a, b) <= 0):
            missing.append(field)
        elif abs(a - b) > 2 if field == "temperature" else a != b:
            different.append(field)
    return {"different": different, "missing": missing}


def _dng_metadata(path):
    """Only a single, unrotated CFA page with explicit camera and exposure tags."""
    from datetime import UTC, datetime

    import tifffile

    with tifffile.TiffFile(path) as doc:
        page = doc.pages[0]
        tags = page.tags
        if (
            int(page.photometric) != 32803
            or 50706 not in tags
            or tags.valueof(274) != 1
            or len(doc.pages) != 1
        ):
            return None
        serial = str(tags.valueof(50735) or tags.valueof(42033) or "").strip()
        model = str(tags.valueof(272) or "").strip()
        if not serial or not model:
            return None

        def value(k):
            v = tags.valueof(k)
            if isinstance(v, tuple) and len(v) == 2 and v[1]:
                v = v[0] / v[1]
            return v if _range(v, 0.000001, 1e6) else None

        clock = str(tags.valueof(36867) or "")
        when = datetime.strptime(clock, "%Y:%m:%d %H:%M:%S").replace(tzinfo=UTC)
        fraction = str(tags.valueof(37521) or "")
        at = when.timestamp()
        if fraction.isdigit() and len(fraction) <= 9:
            at += float("0." + fraction)
        if value(37386) is None:
            return None
        return {
            "camera": token("dng-body", model, serial),
            "model": model[:96],
            "clock": clock,
            "local": at,
            "zone": str(tags.valueof(36881) or "") or None,
            "raw": True,
            "width": page.imagewidth,
            "height": page.imagelength,
            "focal": value(37386),
            "iso": value(34855),
            "seconds": value(33434),
        }


def _night_info(path):
    if path.suffix.lower() == ".dng":
        try:
            meta = _dng_metadata(path)
        except (ValueError, TypeError, OSError, IndexError, OverflowError):
            meta = None
        if meta:
            return meta, ("dng", meta["camera"], 1, meta["focal"])
    meta = describe(path)
    return meta, _peak_reference(path, meta)


def _trace_key(state, order, i, signature, settings):
    return token("night-trace-v1", state["id"], state["revision"], order, i, signature, settings)


def inspect(state, indices, request, source):
    mode, interval = request.get("mode"), request.get("interval")
    variable = request.get("variable", False)
    if variable is True:
        interval = None
    if mode not in ("point", "trail") or (
        variable is not True and not _range(interval, 0.1, 86400)
    ):
        raise ValueError("请选择星轨或点星，并填写实际拍摄间隔")
    idle_limit = request.get("idleLimit")
    if type(variable) is not bool or (
        (variable or "idleLimit" in request) and not _range(idle_limit, 0, 86400)
    ):
        raise ValueError("非固定间隔请设置 0 至 86400 秒的曝光空档上限")
    if len(indices) > 240 or len(indices) != len(request["indices"]):
        raise ValueError("一次核对 1–240 张不同照片")
    changes = request.get("settings", {})
    if not isinstance(changes, dict) or changes.keys() - {str(i) for i in indices}:
        raise ValueError("选区已变化，请重新选择")
    settings = state.get("night", {}).copy()
    rows, signatures, frames = [], [], {}
    for i in indices:
        key = str(i)
        if key in changes:
            values = _settings(changes[key])
            if values == {"role": "unknown", "temperature": None, "tracker": "unknown"}:
                settings.pop(key, None)
            else:
                settings[key] = values
        values = settings.get(key, {"role": "unknown", "temperature": None, "tracker": "unknown"})
        path = source(i)
        before = _signature(path.stat())
        meta, basis = _night_info(path)
        frame = None
        if basis:
            frame = frames.setdefault((basis, meta["width"], meta["height"]), len(frames))
        if _signature(source(i).stat()) != before:
            raise ValueError("读取期间照片已变化，请重新检查")
        signatures.append(before)
        rows.append(
            {
                "i": i,
                **values,
                "camera": meta["camera"],
                "model": meta["model"],
                "clock": meta["clock"],
                "time": meta["local"],
                "zone": meta["zone"],
                "seconds": meta.get("seconds"),
                "iso": meta.get("iso"),
                "focal": meta.get("focal"),
                "matches": [],
                "gap": None,
                "elapsed": None,
                "idle": None,
                "longIdle": False,
                "previous": None,
                "coordinateGroup": frame,
                "traceCheck": _trace_key(state, request["itemOrder"], i, before, values),
                "timing": None,
            }
        )
    darks = [r for r in rows if r["role"] == "dark"]
    previous = {}
    for r in rows:
        if r["role"] != "light":
            continue
        review = [{"i": d["i"], **_mismatch(r, d)} for d in darks]
        r["darkReview"] = review
        r["matches"] = [d["i"] for d in review if not (d["missing"] or d["different"])]
        r["unknown"] = any(d["missing"] and not d["different"] for d in review)
        # Do not sort away reversed clocks. Never bridge an unknown timestamp.
        camera = r["camera"]
        if not camera or r["time"] is None:
            r["timing"] = "unknown"
            if camera:
                previous.pop(camera, None)
            else:
                previous.clear()
            continue
        prior = previous.get(camera)
        previous[camera] = r
        if not prior:
            continue
        elapsed = r["time"] - prior["time"]
        if prior["zone"] != r["zone"] or elapsed <= 0:
            r["timing"] = "clock"
            continue
        r["previous"] = prior["i"]
        r["elapsed"] = round(elapsed, 6)
        exposure = prior["seconds"]
        if _range(exposure, 1e-9, 86400) and exposure <= elapsed + 1e-6:
            r["idle"] = round(max(0.0, elapsed - exposure), 6)
            r["longIdle"] = idle_limit is not None and r["idle"] > idle_limit
        # Variable cadence cannot support a numeric estimate of missing frames.
        if variable:
            if r["idle"] is None:
                r["timing"] = "exposure"
            elif r["longIdle"]:
                r["timing"] = "idle"
        elif elapsed > interval * 1.5:
            r["timing"] = "break" if mode == "trail" else "gap"
            r["gap"] = max(1, math.floor(elapsed / interval + 0.5) - 1)
    stamp = token(
        state["id"],
        state["revision"],
        request["itemOrder"],
        mode,
        interval,
        variable,
        idle_limit,
        rows,
        signatures,
    )
    if request["action"] == "nightApply":
        if request.get("confirm") is not True or request.get("stamp") != stamp:
            raise ValueError("检查结果已变化，请重新预览再保存")
        if any(state["manual"].get(str(d["i"])) == "keep" for d in darks):
            raise ValueError("暗场中有人工保留项，请先解除保留或更正帧类型")
        if settings == state.get("night", {}):
            raise ValueError("没有待保存的修改")
        state["night"] = settings
        return None
    for r in rows:
        # The UI needs neither a camera identifier nor the project source path.
        del r["camera"], r["time"]
    return {"rows": rows, "stamp": stamp, "changed": settings != state.get("night", {})}


def _star(gray):
    """Measure a compact isolated component near the hand-selected point, in pixels."""
    import cv2
    import numpy as np

    mid = np.median(gray)
    noise = np.median(np.abs(gray - mid))
    level = mid + max(0.01, 6 * noise)
    n, labels, boxes, centers = cv2.connectedComponentsWithStats((gray > level).astype("uint8"))
    h, w = gray.shape
    candidates = []
    for j in range(1, n):
        x, y, r, b, area = boxes[j]
        cx, cy = centers[j]
        if area < 4 or area > 0.10 * h * w or min(x, y) < 1 or x + r >= w or y + b >= h:
            continue
        if math.hypot(cx - w / 2, cy - h / 2) <= min(w, h) * 0.16:
            candidates.append(j)
    if len(candidates) != 1:
        return None
    y, x = np.nonzero(labels == candidates[0])
    points = np.column_stack((x, y))
    # Estimate excess length over the minor axis, without assuming a plate scale.
    _, axes = np.linalg.eigh(np.cov(points.T))
    spans = np.ptp(points @ axes, axis=0)
    return {
        "length": round(max(0.0, float(spans[1] - spans[0])), 1),
        "width": round(float(spans[0]) + 1, 1),
        "center": [float(x.mean()), float(y.mean())],
    }


def _offset(first, second):
    """Estimate motion only when a textured reference is unambiguous."""
    import cv2
    import numpy as np

    if first.shape != second.shape or min(first.shape) < 48:
        return None
    h, w = first.shape
    a, b = h // 4, w // 4
    patch = first[a : h - a, b : w - b]
    if patch.std() < 0.007:
        return None
    scores = cv2.matchTemplate(second, patch, cv2.TM_CCOEFF_NORMED)
    _, score, _, (x, y) = cv2.minMaxLoc(scores)
    if score < 0.75 or x in (0, 2 * b) or y in (0, 2 * a):
        return None
    scores[max(0, y - 4) : y + 5, max(0, x - 4) : x + 5] = -1
    if np.max(scores) > score - 0.08:
        return None
    return {"dx": x - b, "dy": y - a, "distance": round(math.hypot(x - b, y - a), 1)}


def _isolated_peak(gray):
    """Candidate only. Do not infer a sensor defect from a single bright sample."""
    import cv2
    import numpy as np

    h, w = gray.shape
    if min(h, w) < 24:
        return None
    floor = np.median(gray)
    cutoff = floor + max(0.12, 12 * np.median(np.abs(gray - floor)))
    _, _, boxes, centers = cv2.connectedComponentsWithStats((gray > cutoff).astype("uint8"))
    nearby = []
    for (x, y, bw, bh, area), (cx, cy) in zip(boxes[1:], centers[1:], strict=True):
        if math.hypot(cx - w / 2, cy - h / 2) > min(w, h) * 0.16:
            continue
        if area > 4 or min(x, y) < 1 or x + bw >= w or y + bh >= h:
            return None
        nearby.append([float(cx), float(cy)])
    return nearby[0] if len(nearby) == 1 else None


def _peak_reference(path, meta):
    from PIL import Image

    if meta.get("raw") or not meta.get("camera") or not _range(meta.get("focal"), 0.1, 100000):
        return None
    with Image.open(path) as image:
        orientation = image.getexif().get(274)
    if type(orientation) is not int or not 1 <= orientation <= 8:
        return None
    return meta["camera"], orientation, meta["focal"]


def loupe(indices, request, source):
    import base64
    import io

    import cv2
    import numpy as np

    from pixcull.studio_edit import _decode, _eight

    points = request.get("points")
    if (
        len(indices) > 2
        or len(indices) != len(request["indices"])
        or not isinstance(points, list)
        or len(points) != 2
        or not all(
            isinstance(p, list) and len(p) == 2 and all(_range(v, 0, 1) for v in p) for p in points
        )
    ):
        raise ValueError("请选择一至两张照片，并在画面内定位星点和前景")

    def png(pixels):
        stream = io.BytesIO()
        _eight(pixels).save(stream, format="PNG")
        return base64.b64encode(stream.getvalue()).decode("ascii")

    rows, references, signatures = [], [], []
    anchor = None
    for i in indices:
        path = source(i)
        signatures.append(_signature(path.stat()))
        rgb = _decode(path)
        h, w = rgb.shape[:2]

        def area(x, y, side, w=w, h=h, rgb=rgb):
            a, b = [
                min(max(0, round(v * n) - side // 2), max(n - side, 0)) for v, n in ((x, w), (y, h))
            ]
            return rgb[b : b + side, a : a + side], a, b

        meta = describe(path)
        row = {"i": i, "size": [w, h], "focal": meta["focal"], "crops": []}
        basis = _peak_reference(path, meta)
        if not rows:
            anchor = basis
        for k, (px, py) in enumerate(points):
            pixels, x, y = area(px, py, 128)
            patch = cv2.cvtColor(pixels, cv2.COLOR_RGB2GRAY).astype(np.float32) / 65535
            row["crops"].append(png(pixels))
            if not k:
                # Centre the search on the actual selected point, even near an edge.
                cx, cy = round(px * w) - x, round(py * h) - y
                radius = min(64, cx, cy, patch.shape[1] - cx, patch.shape[0] - cy)
                peak = (
                    _isolated_peak(patch[cy - radius : cy + radius, cx - radius : cx + radius])
                    if radius >= 12
                    else None
                )
                row["peak"] = (
                    [round(x + cx - radius + peak[0], 2), round(y + cy - radius + peak[1], 2)]
                    if peak is not None
                    else None
                )
                row["star"] = (
                    _star(patch[cy - radius : cy + radius, cx - radius : cx + radius])
                    if radius >= 12
                    else None
                )
            if not rows:
                references.append(patch)
            elif (
                row["size"] == rows[0]["size"]
                and row["focal"] is not None
                and row["focal"] == rows[0]["focal"]
                and (not anchor or not basis or anchor == basis)
            ):
                row["skyShift" if not k else "groundShift"] = _offset(references[k], patch)
        corners = [area(x, y, 72)[0] for x, y in ((0, 0), (1, 0), (0, 1), (1, 1))]
        row["corners"] = [png(crop) for crop in corners]
        if basis and (not rows or (basis == anchor and rows[0]["size"] == row["size"])):
            probes = [
                cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY).astype(np.float32) / 65535
                for crop in corners
            ]
            if not rows:
                references.extend(probes)
            else:
                row["cornerShift"] = [
                    _offset(ref, now) for ref, now in zip(references[2:], probes, strict=True)
                ]
                sky, ground = row.get("skyShift"), row.get("groundShift")
                if sky and ground:
                    dx, dy = sky["dx"] - ground["dx"], sky["dy"] - ground["dy"]
                    row["relativeShift"] = {
                        "dx": dx,
                        "dy": dy,
                        "distance": round(math.hypot(dx, dy), 1),
                    }
        del corners
        if rows:
            ref = rows[0]
            if not basis or anchor != basis or ref["size"] != row["size"]:
                row["pointEvidence"] = "different"
            elif not row["peak"] or not ref["peak"]:
                row["pointEvidence"] = "uncertain"
            else:
                distance = math.dist(row["peak"], ref["peak"])
                row["peakDistance"] = round(distance, 2)
                row["pointEvidence"] = (
                    "fixed" if distance <= 0.5 else "moving" if distance >= 2 else "uncertain"
                )
        rows.append(row)
        del rgb, pixels, area
    if signatures != [_signature(source(i).stat()) for i in indices]:
        raise ValueError("原片发生变化，请重新读取")
    return {"rows": rows}


def _trace_crop(path, meta, point):
    import base64
    import io

    import numpy as np
    from PIL import Image, ImageOps

    w, h = meta["width"], meta["height"]
    x, y = (min(n - 1, math.floor(n * v)) for n, v in zip((w, h), point, strict=True))
    if min(x, y, w - x, h - y) < 32:
        raise ValueError("定位点靠近画面边缘，请向内移动至少 32 像素")
    box = (x - 32, y - 32, x + 32, y + 32)
    if meta["raw"]:
        import rawpy

        with rawpy.imread(str(path)) as raw:
            sensor = raw.raw_image_visible
            if (
                raw.sizes.flip != 0
                or sensor is None
                or sensor.shape != (h, w)
                or (raw.sizes.iwidth, raw.sizes.iheight) != (w, h)
                or not raw.white_level
            ):
                raise ValueError("传感器有效区域与预览不同，不能沿用坐标")
            gray = sensor[y - 32 : y + 32, x - 32 : x + 32].astype(np.float32) / raw.white_level
    else:
        with Image.open(path) as source, ImageOps.exif_transpose(source) as im:
            if im.size != (w, h):
                raise ValueError("原图方向与定位预览不符")
            with im.crop(box) as patch:
                if patch.mode.startswith("I;16"):
                    gray = np.asarray(patch, dtype=np.float32) / 65535
                else:
                    gray = np.asarray(patch.convert("L"), dtype=np.float32) / 255
    peak = _isolated_peak(gray)
    # Only a grayscale, unlabelled tile leaves this scope. No path, EXIF or body ID.
    with (
        Image.fromarray(np.clip(gray * 255, 0, 255).astype("uint8")) as tile,
        io.BytesIO() as stream,
    ):
        tile.save(stream, format="PNG")
        data = base64.b64encode(stream.getvalue()).decode("ascii")
    return {
        "peak": [round(box[j] + peak[j], 2) for j in (0, 1)] if peak else None,
        "origin": list(box[:2]),
        "tile": data,
    }


def _classify_trace(rows):
    lights = [r for r in rows if r["role"] == "light"]
    result = {"verdict": "uncertain", "darkHits": 0, "darkMatches": 0}
    if any(not r["peak"] for r in lights):
        return result
    pts = [r["peak"] for r in lights]
    maximum = max(math.dist(a, b) for n, a in enumerate(pts) for b in pts[:n])
    result["spread"] = round(maximum, 2)
    for r in rows:
        if r["peak"]:
            r["offset"] = [round(a - b, 2) for a, b in zip(r["peak"], pts[0], strict=True)]
        if r["role"] == "dark" and r["compatible"]:
            result["darkMatches"] += 1
            if r["peak"] and all(math.dist(r["peak"], p) <= 0.5 for p in pts):
                result["darkHits"] += 1
    if maximum <= 0.5:
        result["verdict"] = "fixed"
    elif math.dist(pts[0], pts[-1]) >= 2:
        dx, dy = pts[-1][0] - pts[0][0], pts[-1][1] - pts[0][1]
        # Backtracking or a stray intermediate detection is ambiguous.
        length = math.hypot(dx, dy)
        projections = [((x - pts[0][0]) * dx + (y - pts[0][1]) * dy) / length for x, y in pts]
        off_axis = max(abs((x - pts[0][0]) * dy - (y - pts[0][1]) * dx) / length for x, y in pts)
        if off_axis <= 1 and all(b > a for a, b in zip(projections, projections[1:], strict=False)):
            result["verdict"] = "moving"
    return result


def trace(req):
    from pixcull import studio
    from pixcull.io.formats import RAW_EXTS

    project = studio._project(req["id"])
    point, records = req.get("point"), req.get("records")
    if (
        not isinstance(point, list)
        or len(point) != 2
        or not all(_range(x, 0, 1) for x in point)
        or not isinstance(records, list)
        or not 3 <= len(records) <= 12
        or "indices" not in req
    ):
        raise ValueError("请先定位亮点并选取 3 至 12 帧")

    def snapshot():
        state = studio._load(project / "state.json")
        items = studio._load(project / "inventory.json")
        if (
            studio._project(req["id"]) != project
            or state["task"]
            or type(req.get("revision")) is not int
            or state["revision"] != req["revision"]
            or req.get("itemOrder") != studio._item_order(items)
        ):
            raise ValueError("项目已变化，请重新打开星野序列")
        indices = studio._indices(req, len(items))
        if indices != sorted(indices) or indices != req["indices"] or len(indices) != len(records):
            raise ValueError("请按图库顺序选择不同帧")
        photos = []
        for i, row in zip(indices, records, strict=True):
            if not isinstance(row, dict):
                raise ValueError("请重新核对帧类型")
            settings = _settings(row.get("settings"))
            path = studio._source(project, state, items[i])
            signature = _signature(path.stat())
            if _trace_key(state, req["itemOrder"], i, signature, settings) != row.get("check"):
                raise ValueError("帧类型、温度或原片已变化，请重新核对")
            photos.append((i, path, signature, settings))
        return photos

    with studio._LOCK:
        photos = snapshot()
    if sum(s["role"] == "light" for *_, s in photos) < 3 or any(
        s["role"] == "unknown" for *_, s in photos
    ):
        raise ValueError("至少需要 3 张亮场，请先标明区间内每帧类型并重新核对")
    guard = studio._output_guard(project, len(photos), len(photos) >= 8, operation="亮点轨迹核查")
    frames = []
    for i, path, _, settings in photos:
        with guard():
            if path.suffix.lower() in RAW_EXTS and studio._analysis_pause(project):
                raise ValueError("资源紧张，已暂停 RAW 读取，请稍后手动重试")
            meta, basis = _night_info(path)
            if not basis:
                raise ValueError(f"第 {i + 1} 张机身、方向或焦距未知，不能沿用坐标")
            system = (basis, meta["width"], meta["height"])
            if frames and frames[0][2] != system:
                raise ValueError(f"第 {i + 1} 张机位、方向、焦距或尺寸改变，请分段重新定位")
            frames.append((i, path, system, {**meta, **settings}))

    lights = [meta for *_, meta in frames if meta["role"] == "light"]
    if (
        any(m["local"] is None for m in lights)
        or len({m["zone"] for m in lights}) > 1
        or any(a["local"] >= b["local"] for a, b in zip(lights, lights[1:], strict=False))
    ):
        raise ValueError("亮场时间缺失、重复、倒序或跨时区，请先核实拍摄顺序")
    if len({m["tracker"] for m in lights}) > 1:
        raise ValueError("跟踪器状态改变，请分段核查")
    rows = []
    for i, path, _, meta in frames:
        with guard():
            if (
                meta["raw"] or meta["width"] * meta["height"] > 12_000_000
            ) and studio._analysis_pause(project):
                raise ValueError("资源紧张，已停止读取。保留选点，稍后手动重试")
            sample = _trace_crop(path, meta, point)
            row = {"i": i, "role": meta["role"], **sample}
            if meta["role"] == "dark":
                problems = [_mismatch(light, meta) for light in lights]
                row["compatible"] = not any(p["different"] or p["missing"] for p in problems)
            rows.append(row)
    with studio._LOCK:
        if snapshot() != photos:
            raise ValueError("序列已变化，请重新核对")
    return {"rows": rows, "sensor": lights[0]["raw"], **_classify_trace(rows)}
