"""Physical margin checks on already laid-out spreads, measured in millimetres."""

from __future__ import annotations

import math

from PIL import Image

from pixcull.io.formats import RAW_EXTS


def _within(value, low, high):
    return type(value) in (float, int) and math.isfinite(value) and low <= value <= high


def check(req, ids, source):
    sheet = req.get("sheet")
    spreads = req.get("spreads")
    bounds = {
        "width": (50, 1500),
        "height": (30, 1000),
        "bleed": (0, 25),
        "gutter": (0, 50),
        "safe": (0, 50),
        "ppi": (72, 1200),
    }
    if (
        not isinstance(sheet, dict)
        or set(sheet) != set(bounds)
        or any(not _within(sheet[k], *span) for k, span in bounds.items())
        or not isinstance(spreads, list)
        or len(spreads) != len(ids)
    ):
        raise ValueError("请检查跨页尺寸、出血和安全边距")
    width, height = sheet["width"], sheet["height"]
    if min(width / 2 - sheet["gutter"], height / 2) <= sheet["safe"]:
        raise ValueError("装订与安全边距已超出可用页面")
    results = []
    for n, (i, entry) in enumerate(zip(ids, spreads, strict=True)):
        if not isinstance(entry, dict) or not _within(entry.get("actual"), 0, 25):
            raise ValueError("请逐页填写排版时实际预留的出血值")
        boxes = entry.get("faces")
        if not isinstance(boxes, list) or len(boxes) > 200:
            raise ValueError("请检查每页的人脸位置")
        path = source(i)
        if path.suffix.lower() in RAW_EXTS:
            raise ValueError("请先选择已排版的跨页成品")
        with Image.open(path) as image:
            w, h = image.size
            if image.getexif().get(274, 1) in (5, 6, 7, 8):
                w, h = h, w
        actual = entry["actual"]
        ww, hh = width + 2 * actual, height + 2 * actual
        dpi = round(min(w / ww, h / hh) * 25.4, 1)
        gutter = sheet["gutter"] / ww
        mx, my = (actual + sheet["safe"]) / ww, (actual + sheet["safe"]) / hh
        issues = []
        if actual < sheet["bleed"]:
            issues.append("bleed")
        if abs(w / h / (ww / hh) - 1) > 0.01:
            issues.append("ratio")
        if dpi < sheet["ppi"]:
            issues.append("pixels")
        flagged = []
        for face in boxes:
            if (
                not isinstance(face, list)
                or len(face) != 4
                or not all(_within(v, 0, 1) for v in face)
                or face[0] >= face[2]
                or face[1] >= face[3]
            ):
                raise ValueError("人脸框超出当前跨页")
            x, y, r, b = face
            risks = []
            if x <= 0.5 + gutter and r >= 0.5 - gutter:
                risks.append("gutter")
            if x < mx or y < my or r > 1 - mx or b > 1 - my:
                risks.append("margin")
            flagged.append({"rect": face, "risks": risks})
        results.append(
            {
                "i": i,
                "pages": [2 * n + 1, 2 * n + 2],
                "actual": actual,
                "issues": issues,
                "ppi": dpi,
                "faces": flagged,
                "safe": [mx, my],
                "gutter": gutter,
            }
        )
    return {"sheet": sheet, "spreads": results}
