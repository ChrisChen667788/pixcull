"""Manual facade review on a bounded preview. No image extension or project edit."""

import base64
import io

import cv2
import numpy as np
from PIL import Image

from pixcull import studio_edit, studio_inspect


def _points(value, n):
    if (
        not isinstance(value, list)
        or len(value) != n
        or not all(
            isinstance(p, list)
            and len(p) == 2
            and all(type(v) in (int, float) and 0 <= v <= 1 for v in p)
            for p in value
        )
    ):
        raise ValueError("请在原图范围内标记基准点")
    return np.array(value, dtype=np.float32)


def directions(edges, size):
    """Estimate finite vanishing points from independent long edges, in source pixels."""
    w, h = size
    estimates = {}
    for axis, vertical in (("vertical", True), ("horizontal", False)):
        lines, mids, spans, indices = [], [], [], []
        # Canny often reports both sides of a narrow frame. Count it only once.
        for i, edge in enumerate(edges[:16]):
            if edge["vertical"] != vertical:
                continue
            p = np.array([edge["x"] * w, edge["y"] * h])
            q = np.array([edge["endX"] * w, edge["endY"] * h])
            normal = np.array([p[1] - q[1], q[0] - p[0]])
            length = np.linalg.norm(normal)
            if length < min(w, h) * 0.20:
                continue
            normal /= length
            if normal[int(not vertical)] < 0:
                normal *= -1
            midpoint = (p + q) / 2
            if any(
                np.dot(normal, line[:2]) > 0.9998
                and abs(np.dot(midpoint, line[:2]) + line[2]) < max(5, 0.018 * min(w, h))
                for line in lines
            ):
                continue
            lines.append([*normal, -np.dot(normal, p)])
            mids.append(midpoint)
            spans.append(length)
            indices.append(i)
        if len(lines) < 3:
            estimates[axis] = {"state": "sparse", "lines": len(lines)}
            continue
        matrix = np.array(lines)
        points = np.array(mids)
        left, right = np.triu_indices(len(lines), 1)
        cross = np.cross(matrix[left], matrix[right])
        # Reject nearly parallel lines. They cannot give a stable finite intersection.
        usable = abs(cross[:, 2]) > 0.035
        if not np.any(usable):
            estimates[axis] = {"state": "parallel", "lines": len(lines)}
            continue
        candidates = cross[usable, :2] / cross[usable, 2:3]
        errors = abs(candidates @ matrix[:, :2].T + matrix[:, 2])
        dist = np.linalg.norm(candidates[:, None, :] - points, axis=2)
        inliers = (errors <= 0.012 * dist) & (dist >= min(w, h) / 4)
        best = inliers[np.argmax(inliers @ np.array(spans))]
        spread = np.ptp(points[best, int(not vertical)]) if best.any() else 0
        if best.sum() < max(3, len(lines) * 0.55) or spread < (w if vertical else h) * 0.20:
            estimates[axis] = {"state": "mixed", "lines": len(lines)}
            continue
        group = matrix[best]
        if np.linalg.cond(group[:, :2]) > 85:
            estimates[axis] = {"state": "parallel", "lines": len(lines)}
            continue
        point = np.linalg.lstsq(group[:, :2], -group[:, 2], rcond=None)[0]
        separation = np.linalg.norm(point - points[best], axis=1)
        residual = abs(group[:, :2] @ point + group[:, 2]) / np.maximum(1, separation)
        if (
            not np.isfinite(point).all()
            or np.max(abs(point / [w, h])) > 25
            or np.max(residual) > 0.02
            or np.min(separation) < min(w, h) / 4
        ):
            estimates[axis] = {"state": "mixed", "lines": len(lines)}
            continue
        estimates[axis] = {
            "state": "estimate",
            "point": (point / [w, h]).round(6).tolist(),
            "residual": round(float(np.degrees(np.arcsin(np.median(residual)))), 3),
            "lines": len(lines),
            "support": np.array(indices)[best].tolist(),
        }
    return estimates


def _residual(rgb):
    lines = studio_inspect.lines(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY))
    return {
        axis: round(float(np.median(values)), 2) if values else None
        for axis, is_vertical in (("vertical", True), ("horizontal", False))
        for values in [[abs(line["angle"]) for line in lines if line["vertical"] == is_vertical]]
    }


def _transform(points, matrix):
    v = np.c_[points, np.ones(len(points))] @ matrix.T
    if np.min(v[:, 2]) <= 1e-7:
        raise ValueError("基准线在保护区内相交，请重新放置")
    return v[:, :2] / v[:, 2:]


def project(rgb, quad, protect, *, zones=None):
    if zones is not None and protect is not None:
        raise ValueError("请勿重复提交保护区")
    if zones is None:
        zones = [] if protect is None else [{"kind": "facade", "box": protect}]
    if not isinstance(zones, list) or len(zones) > 6:
        raise ValueError("同一帧最多保留六个保护区")
    for zone in zones:
        if (
            not isinstance(zone, dict)
            or set(zone) != {"kind", "box"}
            or zone["kind"] not in ("facade", "furniture", "sign", "window", "other")
        ):
            raise ValueError("请选择保护区类型并填写两个角点")
        _points(zone["box"], 2)
    h, w = rgb.shape[:2]
    coords = _points(quad, 4)
    src = (coords * np.float32([w - 1, h - 1])).astype("float32")
    area = cv2.contourArea(src, oriented=True)
    if (
        not cv2.isContourConvex(src)
        or area < 0.04 * (w - 1) * (h - 1)
        or (
            max(coords[0, 0], coords[3, 0]) >= min(coords[1, 0], coords[2, 0])
            or max(coords[0, 1], coords[1, 1]) >= min(coords[2, 1], coords[3, 1])
        )
    ):
        raise ValueError("请按左上、右上、右下、左下顺序选择非交叉的立面四角")
    edges = np.linalg.norm(np.roll(src, -1, axis=0) - src, axis=1)
    if min(edges) < 16 or max(edges) / min(edges) > 12:
        raise ValueError("基准线太短或角度过大，请改为手工复核")
    width, height = [round(float(z)) + 1 for z in (edges[::2].mean(), edges[1::2].mean())]
    dst = np.float32([[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]])
    matrix = cv2.getPerspectiveTransform(src, dst)
    if not np.isfinite(matrix).all() or np.linalg.cond(matrix) > 1e8:
        raise ValueError("无法可靠恢复构图")
    inverse = np.linalg.inv(matrix)
    # The inverse of each output pixel must fall inside the original photo.
    corners = _transform(dst, inverse)
    if not np.allclose(corners, src, atol=1e-3):
        raise ValueError("修正范围超出图像，请重新放置基准线")
    mask = cv2.warpPerspective(np.full((h, w), 255, np.uint8), matrix, (width, height))
    if np.min(mask) != 255:
        raise ValueError("超出原片，无法在不填补画面的情况下修正")
    corrected = cv2.warpPerspective(rgb, matrix, (width, height))
    result = {
        "loss": round(100 * (1 - area / ((w - 1) * (h - 1))), 2),
        "size": [width, height],
        "matrix": matrix.tolist(),
        "inverse": inverse.tolist(),
        "quad": quad,
        "before": _residual(rgb),
        "after": _residual(corrected),
        "protected": None,
        "zones": [],
    }
    for zone in zones:
        protect = zone["box"]
        (x1, y1), (x2, y2) = _points(protect, 2)
        if x2 - x1 < 0.01 or y2 - y1 < 0.01:
            raise ValueError("请从左上到右下框出保护区")
        region = np.array([[x1, y1], [x2, y1], [x2, y2], [x1, y2]]) * [w - 1, h - 1]
        out = _transform(region, matrix)
        back = _transform(out, inverse)
        covered = bool(
            np.min(out) >= -1e-5 and np.all(out <= [width - 1 + 1e-5, height - 1 + 1e-5])
        )
        if np.max(np.abs(out)) > 1e7:
            raise ValueError("保护区投影不稳定，请重新放置基准线")
        result["zones"].append(
            {
                "kind": zone["kind"],
                "original": protect,
                "projected": (out / [width - 1, height - 1]).tolist(),
                "intact": covered,
                "roundTrip": round(float(np.max(np.abs(back - region))), 5),
            }
        )
        cv2.polylines(
            corrected,
            [np.rint(out).astype(np.int32)],
            True,
            (88, 235, 197) if covered else (255, 139, 62),
            max(1, width // 390),
            cv2.LINE_AA,
        )
    if result["zones"]:
        result["protected"] = result["zones"][0]
    stream = io.BytesIO()
    Image.fromarray(corrected).save(stream, format="JPEG", quality=94)
    result["preview"] = base64.b64encode(stream.getvalue()).decode()
    return result


def check(path, recipe, req):
    meta, rgb = studio_inspect.preview(studio_inspect.identity(path))
    protect = req.get("protect")
    result = project(rgb, req.get("quad"), protect, zones=req.get("zones"))
    if result["zones"] and not meta["raw"]:
        size = (meta["width"], meta["height"])
        edits = studio_edit.validate(recipe)
        # Compose the exact pixel-edge map used by the native crop editor.
        # The inverse is for a consistency check only, never for synthesizing pixels.
        corners = studio_edit._project_tone([0, 0, 1, 1], size, edits, outside=True)
        matrix = np.column_stack((corners[1] - corners[0], corners[3] - corners[0]))
        if not np.isfinite(matrix).all() or np.linalg.cond(matrix) > 1e8:
            raise ValueError("现有精修构图无法可靠反算")
        for zone in result["zones"]:
            (left, t), (r, b) = zone["original"]
            polygon = studio_edit._project_tone([left, t, r, b], size, edits, outside=True)
            restored = (polygon - corners[0]) @ np.linalg.inv(matrix).T
            error = np.max(np.abs(restored - [[left, t], [r, t], [r, b], [left, b]]) * size)
            if not np.isfinite(error) or error > 0.01:
                raise ValueError("保护区往返不一致，请核对原构图")
            zone["editedRoundTrip"] = round(float(error), 6)
            zone["edited"] = (
                np.clip(polygon, 0, 1).tolist()
                if polygon.min() >= -1e-9 and polygon.max() <= 1 + 1e-9
                else None
            )
    return result
