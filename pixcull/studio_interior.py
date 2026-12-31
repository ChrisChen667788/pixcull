"""Operator-bound exposure layers for one architectural shot-list row."""

import cv2
import numpy as np

from pixcull import studio_inspect as lab
from pixcull.studio_shots import line


def verify_binding(req, ids, state, total):
    """Draft links are per view. A confirmed sheet additionally fixes original membership."""
    rows = req.get("siteLinks")
    raw = req.get("row")
    if (
        not isinstance(raw, str)
        or not raw.startswith("镜头表 ")
        or not isinstance(rows, list)
        or not 1 <= len(rows) <= 80
    ):
        raise ValueError("缺少当前空间清单，请重新选择视角")
    item = line(raw)
    if item["kind"] != "space" or item["state"] not in {"必拍", "备选"}:
        raise ValueError("请选择可用空间视角")
    requested = set(ids)
    # The same viewpoint may serve different clients. A different floor, time,
    # location or bearing cannot silently contribute another exposure layer.
    station = item["fields"][:5]

    def check(entries, confirmed):
        linked = 0
        for spec in entries:
            if not isinstance(spec, dict) or not isinstance(spec.get("raw"), str):
                raise ValueError("请核对机位关联")
            if not spec["raw"].startswith("镜头表 "):
                if confirmed:
                    continue
                raise ValueError("机位记录格式已改变")
            other = line(spec["raw"])
            if other["kind"] != "space":
                if confirmed:
                    continue
                raise ValueError("机位记录类型已改变")
            keys = spec.get("indices")
            if (
                not isinstance(keys, list)
                or len(keys) > total
                or any(type(i) is not int or not 0 <= i < total for i in keys)
                or len(keys) != len(set(keys))
            ):
                raise ValueError("机位列表超出项目范围")
            if spec["raw"] == raw:
                linked += 1
                if not requested.issubset(keys):
                    raise ValueError("照片并非全部来自当前机位")
            if requested.intersection(keys) and (
                other["forbidden"]
                or (other["state"] in {"必拍", "备选"} and other["fields"][:5] != station)
            ):
                raise ValueError("同一原片与其他机位或时段冲突，请先核对关联")
        if linked != 1:
            raise ValueError("当前机位不唯一或已变更，请重新核对清单")

    check(rows, False)
    saved = state.get("brief") or {}
    brief = saved.get("brief", {})
    if saved.get("ready") and any(r.get("kind") == "space" for r in brief.get("items", [])):
        if saved.get("revision") != state["revision"]:
            raise ValueError("项目已变化，请先重新确认空间清单")
        check(brief["items"], True)
    if requested.intersection(brief.get("cancelled", ())) or any(
        state.get("manual", {}).get(str(i)) == "cull" for i in ids
    ):
        raise ValueError("不能使用取消或淘汰的照片")


def _marks(row, risk, matrix, reference_size):
    """Return paired coordinates only. Full previews stay in the image endpoint."""
    if matrix is None:
        return []
    hints = []
    if risk and risk["point"]:
        hints.append(("edge", risk["point"]))
    for part in row.get("regions", []):
        if part.get("pixels"):
            x, y, u, v = part["rect"]
            hints.append(("change", [(x + u) / 2, (y + v) / 2]))
    inverse = cv2.invertAffineTransform(matrix)
    w, h = row["size"]
    rw, rh = reference_size
    output = []
    for kind, pt in hints:
        a, b = inverse @ [pt[0] * (rw - 1), pt[1] * (rh - 1), 1]
        if 0 <= a <= w - 1 and 0 <= b <= h - 1:
            output.append(
                {"kind": kind, "base": pt, "target": [float(a / (w - 1)), float(b / (h - 1))]}
            )
    return output


def _edges(base, aligned, valid):
    # Exposure offsets alone must not trigger edge-difference markers.
    a, b = base.astype("float32"), aligned.astype("float32")
    delta = b - a
    diff = delta - np.median(delta[valid])
    edge = cv2.Canny(base, 65, 150) > 0
    band = (cv2.dilate(edge.astype("uint8"), np.ones((9, 9), np.uint8)) > 0) & valid
    if band.sum() < 80:
        return None
    # Flag adjacent brighter and darker disagreement, never classify glass by color.
    high = (diff > 36) & band
    low = (diff < -36) & band
    paired = cv2.dilate(high.astype("uint8"), np.ones((7, 7), np.uint8)).astype(bool) & low
    y, x = np.where(paired)
    if len(x) < 12:
        return {"percent": 0, "point": None}
    heat = cv2.boxFilter(paired.astype("float32"), -1, (21, 21), normalize=False)
    k = int(np.argmax(heat[y, x]))
    return {
        "percent": round(float(len(x) * 100 / band.sum()), 2),
        "point": [round(float(x[k] / base.shape[1]), 5), round(float(y[k] / base.shape[0]), 5)],
    }


def compare(req, ids, source):
    item = line(req["row"])
    choices = req.get("layers")
    if (
        item["kind"] != "space"
        or item["state"] in ("禁发", "豁免", "暂缓")
        or not isinstance(choices, dict)
        or choices.keys() - {"room", "window", "flash", "ambient"}
        or "room" not in choices
        or len(choices) < 2
        or len(choices) != len(ids)
        or any(type(i) is not int for i in choices.values())
        or set(choices.values()) != set(ids)
    ):
        raise ValueError("请选择同一视角的室内层和至少一张不同的对照照片")
    if "window" in choices and req.get("skipWindow") is True:
        raise ValueError("已选择窗景层，不能同时跳过")
    if "window" not in choices and req.get("skipWindow") is not True:
        raise ValueError("缺少窗景层，请确认当前视角无需窗景")
    if req.get("surface") not in ("matte", "glass", "mirror", "unknown"):
        raise ValueError("请标明墙面或反光材质")
    ref = choices["room"]
    data = lab.run({"reference": ref, "point": req.get("point"), "radius": 0.04}, ids, source)

    def gray(i):
        return cv2.cvtColor(lab.preview(lab.identity(source(i)))[1], cv2.COLOR_RGB2GRAY)

    base = gray(ref)
    reference = next(r for r in data["rows"] if r["i"] == ref)
    by_id = {i: role for role, i in choices.items()}
    results = []
    for row in data["rows"]:
        i = row["i"]
        m = row["mapping"]
        warnings = []
        risk = offset = mat = None
        if not m:
            warnings.append("未可靠对齐")
        elif i != ref:
            mat = np.asarray(m["matrix"])
            image = gray(i)
            shape = base.shape[::-1]
            footprint = cv2.warpAffine(np.ones_like(image), mat, shape, flags=cv2.INTER_NEAREST)
            valid = cv2.erode(footprint, np.ones((7, 7), np.uint8)) > 0
            if not valid.any():
                raise ValueError("无法确认重合范围")
            aligned = cv2.warpAffine(image, mat, shape)
            risk = _edges(base, aligned, valid)
            delta = np.array(shape) / 2 - mat @ np.array([*np.array(image.shape[::-1]) / 2, 1])
            offset = round(float(np.linalg.norm(delta) / min(shape) * 100), 2)
            if offset > 1 or abs(m["scale"] - 1) > 0.015:
                warnings.append("疑似移机或变焦")
            if row.get("regions"):
                warnings.append("局部变化待查")
        if row["ev"] is None or reference["ev"] is None:
            warnings.append("曝光补偿未知")
        elif by_id[i] == "window" and row["ev"] >= reference["ev"]:
            warnings.append("窗景补偿不低于室内，请核对曝光")
        sample = row["sample"]
        rgb = None
        if (
            m
            and sample
            and not sample["partial"]
            and sample["clipped"] == 0
            and min(sample["rgb"]) > 10
        ):
            rgb = sample["rgb"]
        else:
            warnings.append("取样位置或亮度不可靠")
        results.append(
            {
                "i": i,
                "role": by_id[i],
                "offset": offset,
                "edge": risk,
                "marks": _marks(row, risk, mat, reference["size"]),
                "confidence": "unknown"
                if not m
                else (
                    "limited"
                    if req["surface"] != "matte"
                    or (offset or 0) > 1
                    or abs(m["scale"] - 1) > 0.015
                    or m["error"] > 1.5
                    else "relative"
                ),
                "ev": row["ev"],
                "rgb": rgb,
                "warnings": warnings,
                "regions": len(row.get("regions", [])),
                "point": row["point"] if m and sample else None,
            }
        )
    return {
        "layers": results,
        "surface": req["surface"],
        "limited": req["surface"] != "matte",
        "point": data["measuredPoint"],
        "windowSkipped": "window" not in choices,
    }
