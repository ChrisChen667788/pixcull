"""Read-only, operator-led scene inspection using preview pixels; no delivery decisions."""

from __future__ import annotations

import math
from collections import Counter
from functools import lru_cache

import cv2
import numpy as np

from pixcull.io.formats import RAW_EXTS
from pixcull.io.studio_preview import load_preview
from pixcull.studio_field import describe
from pixcull.studio_focus import coverage, sweeps

SIDE = 960


def brackets(records, levels, gap, split):
    """Keep acquisition order. A repeated EV only starts a cycle after a full set."""
    groups = []
    current = []
    covered = set()
    split = set(split)
    reason = "start"

    def flush():
        if not current:
            return
        counts = Counter()
        matches = {v: [] for v in levels}
        unknown = []
        for row in current:
            ev = row.get("ev")
            level = next((v for v in levels if ev is not None and abs(v - ev) < 0.12), None)
            if level is None:
                unknown.append(row["i"])
            else:
                counts[level] += 1
                matches[level].append(row["i"])
        groups.append(
            {
                "indices": [r["i"] for r in current],
                "boundary": reason,
                "evFrames": [{"ev": ev, "indices": ids} for ev, ids in matches.items()],
                "unknown": unknown,
                "missing": [x for x in levels if not counts[x]],
                "repeat": [x for x in levels if counts[x] > 1],
                "unverified": any(
                    r.get("camera") is None or r.get("local") is None or r.get("focal") is None
                    for r in current
                ),
            }
        )
        current.clear()
        covered.clear()

    for row in records:
        if current:
            last = current[-1]
            a, b = last.get("local"), row.get("local")
            boundary = next(
                (k for k in ("camera", "model", "focal", "zone") if last.get(k) != row.get(k)),
                None,
            )
            if not boundary and a is not None and b is not None and not 0 <= b - a <= gap:
                boundary = "gap" if b > a else "rewind"
            complete = len(covered) == len(levels)
            if boundary or row["i"] in split or complete:
                flush()
                reason = boundary or ("split" if row["i"] in split else "cycle")
        current.append(row)
        if row.get("ev") is not None:
            covered.update(level for level in levels if abs(row["ev"] - level) < 0.12)
    flush()
    return groups


def zone(rgb):
    grey = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    hist = cv2.calcHist([grey], [0], None, [16], [0, 256]).ravel().astype(int).tolist()
    return {
        "hist": hist,
        "black": round(100 * float(np.mean(grey <= 2)), 2),
        "white": round(100 * float(np.mean(grey >= 253)), 2),
        "clipped": round(100 * float(np.mean(rgb.max(axis=2) >= 253)), 2),
        "rgb": [round(float(n), 1) for n in rgb.mean(axis=(0, 1))],
    }


def lines(grey):
    height, width = grey.shape
    short = min(height, width)
    detected = cv2.HoughLinesP(
        cv2.Canny(grey, 65, 155),
        1,
        np.pi / 360,
        max(20, short // 8),
        minLineLength=short * 0.26,
        maxLineGap=short * 0.03,
    )
    if detected is None:
        return []
    result = []
    # OpenCV 4 returns (N, 1, 4), OpenCV 5 returns (N, 4).
    for x, y, a, b in detected.reshape(-1, 4).tolist():
        dx, dy = a - x, b - y
        angle = math.degrees(math.atan2(dy, dx))
        skew = (angle + 45) % 90 - 45
        if abs(skew) > 15:
            continue
        result.append(
            {
                "x": x / width,
                "y": y / height,
                "endX": a / width,
                "endY": b / height,
                "vertical": abs(dx) < abs(dy),
                "angle": round(skew, 1),
                "length": round(math.hypot(dx, dy)),
            }
        )
    return sorted(result, key=lambda r: -r["length"])[:16]


def border(rgb):
    h, w = rgb.shape[:2]
    m = max(1, min(h, w) // 20)
    corners = [
        float(np.mean(patch)) for patch in (rgb[:m, :m], rgb[:m, -m:], rgb[-m:, :m], rgb[-m:, -m:])
    ]
    out = {"corners": [round(v, 1) for v in corners], "box": None}
    if min(corners) < 225:
        return out
    fg = (np.min(rgb, axis=2) < min(207, min(corners) - 38)).astype("uint8")
    _, _, stats, _ = cv2.connectedComponentsWithStats(fg)
    regions = [s for s in stats[1:].tolist() if s[4] > 0.003 * w * h]
    if not regions or sum(s[4] for s in regions) < w * h * 0.03:
        return out
    left = min(s[0] for s in regions)
    top = min(s[1] for s in regions)
    right = max(s[0] + s[2] for s in regions)
    bottom = max(s[1] + s[3] for s in regions)
    out.update(
        box=[left / w, top / h, right / w, bottom / h],
        touches=left == 0 or top == 0 or right == w or bottom == h,
        area=round(sum(s[4] for s in regions) * 100 / w / h, 1),
    )
    return out


def registration(ref, grey, *, panorama=False):
    """Map source into reference. Reject weak consensus or implausible breathing."""
    orb = cv2.ORB_create(nfeatures=1200)
    a, da = orb.detectAndCompute(ref, None)
    b, db = orb.detectAndCompute(grey, None)
    if da is None or db is None or len(da) < 15 or len(db) < 15:
        return None
    pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(db, da, k=2)
    good = [
        pair[0] for pair in pairs if len(pair) == 2 and pair[0].distance < 0.73 * pair[1].distance
    ]
    if len(good) < 14:
        return None
    src = np.float32([b[m.queryIdx].pt for m in good])
    dst = np.float32([a[m.trainIdx].pt for m in good])
    mat, inliers = cv2.estimateAffinePartial2D(src, dst, ransacReprojThreshold=2.5)
    if mat is None or inliers is None or not np.isfinite(mat).all():
        return None
    mask = inliers.ravel().astype(bool)
    if np.sum(mask) < 12 or np.mean(mask) < 0.55:
        return None
    h, w = ref.shape
    if np.any(np.ptp(dst[mask], axis=0) < np.array([w, h]) * (0.09 if panorama else 0.18)):
        return None
    scale = math.hypot(mat[0, 0], mat[0, 1])
    if not 0.87 <= scale <= 1.15 or abs(mat[0, 1]) > 0.13 or mat[0, 0] < 0:
        return None
    valid = cv2.warpAffine(np.ones_like(grey), mat, (w, h), flags=cv2.INTER_NEAREST)
    overlap = float(np.mean(valid))
    if overlap < (0.12 if panorama else 0.7):
        return None
    residual = np.linalg.norm(cv2.transform(src[mask, None, :], mat)[:, 0, :] - dst[mask], axis=1)
    return {
        "matrix": mat.tolist(),
        "overlap": round(overlap * 100, 1),
        "scale": round(scale, 4),
        "error": round(float(np.median(residual)), 2),
        "inliers": int(mask.sum()),
    }


def sample(rgb, point, radius):
    h, w = rgb.shape[:2]
    x, y = round(point[0] * (w - 1)), round(point[1] * (h - 1))
    d = max(4, round(radius * min(w, h)))
    x0, x1 = max(0, x - d), min(w, x + d + 1)
    y0, y1 = max(0, y - d), min(h, y + d + 1)
    patch = rgb[y0:y1, x0:x1]
    info = zone(patch)
    grey = cv2.cvtColor(patch, cv2.COLOR_RGB2GRAY)
    sharp = float(cv2.Laplacian(grey, cv2.CV_32F).var())
    return info | {
        "partial": min(x, y, w-1-x, h-1-y) < d,
        "sharp": round(sharp, 2) if grey.std() > 4 and sharp > 2 else None,
        "rect": [x0 / w, y0 / h, x1 / w, y1 / h],
    }


def motion_regions(changed, valid):
    """Separate spatial evidence from a photographer's explanation of the motion."""
    h, w = changed.shape
    area = h * w
    valid = cv2.erode(valid.astype("uint8"), np.ones((5, 5), np.uint8))
    diff = cv2.morphologyEx(
        changed.astype("uint8") & valid, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)
    )
    clusters = cv2.dilate(diff, np.ones((7, 7), np.uint8))
    n, labels, boxes, _ = cv2.connectedComponentsWithStats(clusters)
    mass = np.bincount(labels[diff > 0], minlength=n)
    parts = []
    for k in range(1, n):
        if mass[k] < max(16, area * 0.0008):
            continue
        x, y, width, height, _ = map(int, boxes[k])
        parts.append(
            {"rect": [x / w, y / h, (x + width) / w, (y + height) / h], "pixels": int(mass[k])}
        )
    parts.sort(key=lambda p: -p["pixels"])
    if not parts:
        return []
    # Only offer a demonstrably unchanged reference patch within the overlap.
    side = max(12, min(w, h) // 8)
    for y in range(0, h - side + 1, side):
        for x in range(0, w - side + 1, side):
            roi = np.s_[y : y + side, x : x + side]
            if valid[roi].all() and not changed[roi].any():
                return parts[:8] + [
                    {"rect": [x / w, y / h, (x + side) / w, (y + side) / h], "pixels": 0}
                ]
    return parts[:8]


def geometry(rgb, reference=None):
    from pixcull.studio_perspective import directions

    h, w = rgb.shape[:2]
    if min(w, h) < 24:
        raise ValueError("预览尺寸不足")
    grey = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    out = {
        "size": [w, h],
        "top": zone(rgb[: h // 2]),
        "bottom": zone(rgb[h // 2 :]),
        "edges": lines(grey),
        "border": border(rgb),
        "mapping": None,
        "change": None,
    }
    out["directions"] = directions(out["edges"], (w,h))
    if reference is None:
        out["mapping"] = {"overlap": 100, "error": 0, "scale": 1}
    else:
        match = registration(reference, grey)
        out["mapping"] = match
        if match:
            mat = np.asarray(match["matrix"])
            rh, rw = reference.shape
            aligned = cv2.warpAffine(grey, mat, (rw, rh))
            valid = cv2.warpAffine(np.ones_like(grey), mat, (rw, rh), flags=cv2.INTER_NEAREST) > 0
            diff = aligned.astype(np.int16) - reference
            changed = (np.abs(diff - np.median(diff[valid])) > 32) & valid
            grid = cv2.resize(changed.astype(np.float32), (12, 8), interpolation=cv2.INTER_AREA)
            out["change"] = [round(float(v), 2) for v in grid.ravel()]
            out["regions"] = motion_regions(changed, valid)
    return out


def inspect_point(rgb, point, radius, base, reference_size):
    out = base.copy()
    h, w = rgb.shape[:2]
    if out["mapping"] and "matrix" in out["mapping"]:
        rh, rw = reference_size
        mat = np.asarray(out["mapping"]["matrix"])
        pos = cv2.invertAffineTransform(mat) @ np.array(
            [point[0] * (rw - 1), point[1] * (rh - 1), 1]
        )
        point = [float(pos[0] / (w - 1)), float(pos[1] / (h - 1))]
    out["point"] = point
    out["sample"] = sample(rgb, point, radius) if all(0 <= x <= 1 for x in point) else None
    return out


def analyze(rgb, point, radius, reference=None):
    return inspect_point(
        rgb,
        point,
        radius,
        geometry(rgb, reference),
        reference.shape if reference is not None else rgb.shape[:2],
    )


def identity(path):
    st = path.stat()
    return path, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


# One active selection. Never write preview pixels or source metadata to a project.
@lru_cache(maxsize=24)
def preview(key):
    path = key[0]
    metadata = describe(path)
    photo = load_preview(path, SIDE)
    if photo is None:
        raise ValueError("无法读取题材检查预览")
    with photo:
        origin = photo.info.get("pixcull_preview")
        metadata["previewOrigin"] = (
            (origin if origin in ("embedded", "developed") else "unknown")
            if path.suffix.lower() in RAW_EXTS
            else "image"
        )
        rgb = np.asarray(photo.convert("RGB"))
    if identity(path) != key:
        raise ValueError("原片已更改，请重新核对")
    return metadata, rgb


@lru_cache(maxsize=48)
def measured(key, reference):
    rgb = preview(key)[1]
    if key == reference:
        return geometry(rgb)
    return geometry(rgb, cv2.cvtColor(preview(reference)[1], cv2.COLOR_RGB2GRAY))


def _overlap_polygon(mapping, size, ref_size):
    """Clip the footprint of the reference to this frame, in native coordinates."""
    w, h = size
    rh, rw = ref_size
    rect = np.float32([[0, 0], [rw - 1, 0], [rw - 1, rh - 1], [0, rh - 1]])
    inverse = cv2.invertAffineTransform(np.asarray(mapping["matrix"], dtype=np.float64))
    quad = cv2.transform(rect[None, :, :], inverse)[0]
    frame = np.float32([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]])
    area, poly = cv2.intersectConvexConvex(quad, frame)
    if area <= 0 or poly is None:
        return []
    return np.clip(poly.reshape(-1, 2) / [w - 1, h - 1], 0, 1).round(6).tolist()


def _local_change(target, aligned, shift, error):
    """Only label a displacement when it exceeds the global alignment error."""
    floor = max(2.0, 2 * error + 1)
    if math.hypot(*shift) > floor:
        return "shift"

    def highlight(patch):
        light = np.argwhere(patch >= 245)
        if not 5 <= len(light) <= 0.09 * patch.size:
            return None
        if np.max(np.ptp(light, axis=0)) > 0.45 * len(patch):
            return None
        return len(light), light.mean(axis=0)

    a, b = highlight(target), highlight(aligned)
    if a and b and 0.6 < a[0] / b[0] < 1.67 and np.linalg.norm(a[1] - b[1]) > floor + 1.5:
        return "glint"
    return "uncertain" if error > 1.5 else "steady"


def _match_detail(source, reference, point, radius, mapping):
    """Verify a global fit in a bounded local window. Only sample unwarped pixels."""
    h, w = source.shape[:2]
    rh, rw = reference.shape[:2]
    scale = mapping["scale"]
    d = max(4, round(radius * min(rh, rw)))
    x, y = np.array(point) * [rw - 1, rh - 1]
    if min(x, y, rw - 1 - x, rh - 1 - y) < d:
        return {"status": "edge"}
    # A small search region bounds work at full zoom and limits accidental matches.
    half = min(d, 36)
    pad = min(14, max(5, round(min(rh, rw) * 0.025)))
    extent = half + pad
    ix, iy = round(x), round(y)
    patch = reference[iy - half : iy + half + 1, ix - half : ix + half + 1]
    target = cv2.cvtColor(patch, cv2.COLOR_RGB2GRAY)
    if target.std() <= 4:
        return {"status": "flat"}
    mat = np.array(mapping["matrix"], dtype=np.float64)
    mat[:, 2] -= [ix - extent, iy - extent]
    search = cv2.warpAffine(source, mat, (2 * extent + 1,) * 2)
    grey = cv2.cvtColor(search, cv2.COLOR_RGB2GRAY)
    # Blur only the match buffers. Sharpness is measured on the original preview.
    corr = cv2.matchTemplate(
        cv2.GaussianBlur(grey, (5, 5), 1.1),
        cv2.GaussianBlur(target, (5, 5), 1.1),
        cv2.TM_CCOEFF_NORMED,
    )
    _, score, _, (mx, my) = cv2.minMaxLoc(corr)
    if not math.isfinite(score) or score < 0.65:
        return {"status": "mismatch"}
    if min(mx, my, 2 * pad - mx, 2 * pad - my) == 0:
        return {"status": "drift"}
    corr[my - min(my, 3) : my + 4, mx - min(mx, 3) : mx + 4] = -1
    if np.max(corr) >= score - 0.055:
        return {"status": "ambiguous"}
    shift = [mx - pad, my - pad]
    px, py = cv2.invertAffineTransform(np.asarray(mapping["matrix"])) @ [
        x + shift[0],
        y + shift[1],
        1,
    ]
    if min(px, py, w - 1 - px, h - 1 - py) < max(4, round(d / scale)):
        return {"status": "edge"}
    anchor = [float(px / (w - 1)), float(py / (h - 1))]
    region = sample(source, anchor, d / (scale * min(w, h)))
    return {
        "status": "aligned",
        "point": anchor,
        "offset": shift,
        "change": _local_change(
            target,
            grey[my : my + len(target), mx : mx + len(target)],
            shift,
            mapping.get("error", 0),
        ),
        "correlation": round(score, 3),
        "sample": region,
    }


@lru_cache(maxsize=192)
def _focus_probe(key, reference_key, point, radius):
    # File identities include ctime. Neither exclusions nor group boundaries
    # change the pixels, so keep the measurements across these operations.
    source = preview(key)[1]
    if key == reference_key:
        return {
            "status": "reference",
            "point": list(point),
            "sample": sample(source, point, radius),
        }
    mapping = measured(key, reference_key)["mapping"]
    if not mapping:
        return {"status": "unregistered"}
    return _match_detail(source, preview(reference_key)[1], point, radius, mapping)


def _focus_areas(req, valid):
    areas = req.get("focusAreas", [])
    align = req.get("focusAlign", False)
    if (
        type(align) is not bool
        or not isinstance(areas, list)
        or len(areas) > 6
        or (areas and not align)
    ):
        raise ValueError("请选择最多六个同一参考帧的观察区")
    params = []
    for area in areas:
        if not isinstance(area, dict):
            raise ValueError("观察区格式无效")
        pt, radius = area.get("point"), area.get("radius")
        if not (
            isinstance(pt, list)
            and len(pt) == 2
            and all(valid(x) and 0 <= x <= 1 for x in pt)
            and valid(radius)
            and 0.02 <= radius <= 0.25
            and (tuple(pt), radius) not in params
        ):
            raise ValueError("请检查重复的观察区、坐标或半径")
        params.append((tuple(pt), radius))
    return align, params


def _focus_measures(keys, ref, point, radius):
    return {i: _focus_probe(key, keys[ref], tuple(point), radius) for i, key in keys.items()}


def _probe_records(probes):
    return {
        i: {"mapping": bool(v.get("point")), "sample": v.get("sample")} for i, v in probes.items()
    }


def capture_delta(reference, frame):
    """Expose only a relative interval, never an identifier or capture timestamp."""
    if reference["i"] == frame["i"]:
        return {"seconds": 0, "basis": "reference"}
    if all(r.get("utc") is not None for r in (reference, frame)):
        field, basis = "utc", "offset"
    elif (
        reference.get("camera")
        and reference["camera"] == frame.get("camera")
        and all(r.get("local") is not None and not r.get("zone") for r in (reference, frame))
    ):
        field, basis = "local", "body"
    else:
        return {"seconds": None, "basis": "unknown"}
    return {"seconds": round(frame[field] - reference[field], 6), "basis": basis}


def _focus_choices(req, indices):
    def valid(v):
        return type(v) in (int, float) and math.isfinite(v)

    ref = req.get("reference", indices[0])
    if type(ref) is not int or ref not in indices:
        raise ValueError("请选择组内参考帧")
    focus_gap = req.get("focusGap", 6)
    focus_split = req.get("focusSplit", [])
    excluded = req.get("focusExcluded", [])
    if not valid(focus_gap) or not 1 <= focus_gap <= 600:
        raise ValueError("焦点序列间隔应为 1–600 秒")
    for selection in (focus_split, excluded):
        if not (
            isinstance(selection, list)
            and all(type(i) is int and i in indices for i in selection)
            and len(set(selection)) == len(selection)
        ):
            raise ValueError("焦点序列成员无效")
    if indices[0] in focus_split or ref in excluded:
        raise ValueError("首帧不可拆分，参考帧不可排除")
    align, areas = _focus_areas(req, valid)
    return ref, focus_gap, focus_split, excluded, align, areas


def run(req, indices, source):
    points = req.get("point", [0.5, 0.5])
    radius = req.get("radius", 0.08)
    levels = req.get("levels", [-2, 0, 2])
    gap = req.get("gap", 6)
    split = req.get("split", [])
    horizon = req.get("horizon", 50)
    if type(horizon) is not int or not 5 <= horizon <= 95:
        raise ValueError("分界线须在画面高度的 5% 到 95% 之间")

    def valid(v):
        return type(v) in (int, float) and math.isfinite(v)

    if not (
        1 <= len(indices) <= 24
        and isinstance(points, list)
        and len(points) == 2
        and all(valid(v) and 0 <= v <= 1 for v in points)
        and valid(radius)
        and 0.02 <= radius <= 0.25
    ):
        raise ValueError("请选 1–24 张，并检查观察点与范围")
    if not (
        isinstance(levels, list)
        and len(levels) in (3, 5, 7)
        and all(valid(v) and abs(v) <= 12 for v in levels)
        and all(b - a >= 0.25 for a, b in zip(levels, levels[1:], strict=False))
        and valid(gap)
        and 1 <= gap <= 600
        and isinstance(split, list)
        and all(type(i) is int and i in indices[1:] for i in split)
        and len(set(split)) == len(split)
    ):
        raise ValueError("曝光档位或分组间隔无效")
    ref, focus_gap, focus_split, excluded, align, areas = _focus_choices(req, indices)
    records = {}
    keys = {i: identity(source(i)) for i in indices}
    ref_size = preview(keys[ref])[1].shape[:2]
    for i in indices:
        metadata, rgb = preview(keys[i])
        row = inspect_point(rgb, points, radius, measured(keys[i], keys[ref]), ref_size)
        boundary = len(rgb) * horizon // 100
        if horizon != 50:
            row["top"] = zone(rgb[:boundary])
            row["bottom"] = zone(rgb[boundary:])
        records[i] = {
            "i": i,
            "boundaryY": boundary,
            "previewOrigin": metadata["previewOrigin"],
            **row,
            **{
                key: metadata.get(key)
                for key in (
                    "ev",
                    "focal",
                    "local",
                    "camera",
                    "zone",
                    "model",
                    "raw",
                    "focus",
                    "utc",
                )
            },
        }
    signals = records
    saved = []
    if align:
        probes = _focus_measures(keys, ref, points, radius)
        signals = _probe_records(probes)
        for i, row in records.items():
            row["focusProbe"] = probes[i]
            if row["mapping"] and i != ref:
                row["commonArea"] = _overlap_polygon(row["mapping"], row["size"], ref_size)
        for pt, rad in areas:
            saved.append((pt, rad, _probe_records(_focus_measures(keys, ref, pt, rad))))
    if any(identity(source(i)) != key for i, key in keys.items()):
        raise ValueError("原片已更改，请重新检查")
    rows = [records[i] for i in indices]
    groups = brackets(rows, levels, gap, split)
    sequences = sweeps(rows, focus_gap, focus_split)
    for group in sequences:
        group["coverage"] = coverage(group, signals, excluded)
        group["baseline"] = coverage(group, signals)
    area_report = [
        {
            "point": list(pt),
            "radius": rad,
            "segments": [
                {
                    "indices": group["indices"],
                    "coverage": coverage(group, values, excluded),
                    "baseline": coverage(group, values),
                }
                for group in sequences
            ],
        }
        for pt, rad, values in saved
    ]
    for row in rows:
        row["delta"] = capture_delta(records[ref], row)
    for row in rows:
        for k in ("camera", "model", "local", "zone", "utc"):
            row.pop(k)
    return {
        "rows": rows,
        "reference": ref,
        "groups": groups,
        "levels": levels,
        "horizon": horizon,
        "sequences": sequences,
        "measuredPoint": points,
        "focusAreas": area_report,
    }

def trial_insert(req, indices, source):
    """Compare a later reshoot in one segment without rewriting capture times or layer order."""
    from pixcull.studio_focus import _classify, _distance

    ref, gap, split, excluded, align, areas = _focus_choices(req, indices)
    candidate, start = req.get("candidate"), req.get("start")
    if (
        type(candidate) is not int
        or candidate in indices
        or type(start) is not int
        or start not in indices
        or not align
        or not areas
    ):
        raise ValueError("请选择已有分区与另一张补拍帧")
    keys = {i: identity(source(i)) for i in [*indices, candidate]}
    # Only inspect EXIF to identify the segment. Leave other groups' pixels alone.
    metadata = {i: describe(key[0]) | {"i": i} for i, key in keys.items()}
    groups = sweeps([metadata[i] for i in indices], gap, split)
    group = next((g for g in groups if g["indices"][0] == start), None)
    if not group or group["kind"] != "focus" or group["unverified"]:
        raise ValueError("当前段的机位、对焦距离或曝光不足以核实插入位置")
    extra, first = metadata[candidate], metadata[start]
    distance = _distance(extra)
    if distance is None or any(first[k] != extra[k] for k in ("camera", "focal", "model")):
        raise ValueError("请核对补拍帧的机身、焦距和对焦距离")
    retained = [i for i in group["indices"] if i not in excluded]
    if len(retained) < 2 or any(_distance(metadata[i]) == distance for i in retained):
        raise ValueError("至少保留两帧，补拍距离不能与保留帧重复")
    order = sorted(
        [*retained, candidate],
        key=lambda i: _distance(metadata[i]),
        reverse=group["direction"] == -1,
    )
    # Manual depth order applies only to this trial. Never constrain a later
    # reshoot to the original time window or alter its EXIF capture time.
    trial = _classify([metadata[i] for i in order], "manual")
    if trial["kind"] != "focus" or trial["unverified"]:
        raise ValueError("当前补拍曝光或对焦信息无法与原段比较")
    output = []
    subset = {i: keys[i] for i in [*group["indices"], candidate]}
    for pt, rad in areas:
        probes = _focus_measures(subset, ref, pt, rad)
        signal = _probe_records(probes)
        before = coverage(group, signal, excluded)
        after = coverage(trial, signal)
        if after["state"] == "interior" and before["state"] == "check":
            # A weaker replacement must not hide the loss of a known sharper frame.
            baseline = coverage(group, signal)
            if baseline["best"] is not None:
                peak = signal[baseline["best"]]["sample"]["sharp"]
                if peak > 1.08 * signal[after["best"]]["sample"]["sharp"]:
                    after["state"] = "check"
                    after["gaps"].append({"kind": "weaker", "refs": [candidate]})
        output.append({"point": list(pt), "radius": rad, "before": before, "after": after})
    if any(identity(source(i)) != key for i, key in keys.items()):
        raise ValueError("试插期间原片已变化")
    return {"candidate": candidate, "start": start, "order": order, "regions": output}
