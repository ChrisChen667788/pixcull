"""Read-only multi-row panorama staging. A manifest is not a finished photograph."""

from __future__ import annotations

from functools import lru_cache

import cv2

from pixcull import studio_inspect as lab


def layout(request, count):
    w, h = request["width"], request["height"]
    sweep = request.get("sweep", "right")
    if not (
        type(w) is int
        and type(h) is int
        and 1 <= w <= 12
        and 1 <= h <= 8
        and w * h <= 48
        and sweep in ("left", "right", "snake", "reverse")
    ):
        raise ValueError("请检查全景尺寸与扫拍方向，最多 48 格")
    if count > w * h:
        raise ValueError(f"共 {count} 个机位，网格不足，请增加行列或核对曝光分组")
    if "slots" in request:
        slots = request["slots"]
        if (
            not isinstance(slots, list)
            or len(slots) != w * h
            or not all(i is None or type(i) is int for i in slots)
            or sorted(i for i in slots if i is not None) != list(range(count))
        ):
            raise ValueError("每个机位必须且只能放入一格")
        return slots
    out = [None] * (w * h)
    for n in range(count):
        y, x = divmod(n, w)
        reverse = (sweep in ("left", "reverse")) ^ (sweep in ("snake", "reverse") and bool(y % 2))
        out[y * w + (w - 1 - x if reverse else x)] = n
    return out


@lru_cache(maxsize=96)
def measure(a, b):
    ref = cv2.cvtColor(lab.preview(a)[1], cv2.COLOR_RGB2GRAY)
    image = cv2.cvtColor(lab.preview(b)[1], cv2.COLOR_RGB2GRAY)
    result = lab.registration(ref, image, panorama=True)
    if result is None:
        return None
    m = result["matrix"]
    h, w = image.shape
    dx = (m[0][0] * w + m[0][1] * h + 2 * m[0][2] - ref.shape[1]) / (2 * ref.shape[1])
    dy = (m[1][0] * w + m[1][1] * h + 2 * m[1][2] - ref.shape[0]) / (2 * ref.shape[0])
    return {
        "dx": round(dx, 3),
        "dy": round(dy, 3),
        "overlap": result["overlap"],
        "inliers": result["inliers"],
        "error": result["error"],
    }


def plan(req, indices, source):
    if not 1 <= len(indices) <= 24:
        raise ValueError("每次最多 24 张照片")
    keys = {i: lab.identity(source(i)) for i in indices}
    data = lab.run(req, indices, source)
    bracket = req.get("bracket", False)
    if type(bracket) is not bool:
        raise ValueError("曝光分组选项无效")
    groups = (
        data["groups"]
        if bracket
        else [
            {"indices": [i], "missing": [], "repeat": [], "unknown": [], "unverified": False}
            for i in indices
        ]
    )
    slots = layout(req, len(groups))
    cells = []
    edges = []
    w = req["width"]
    ev = {row["i"]: row["ev"] for row in data["rows"]}
    for seq, num in enumerate(slots):
        row, col = divmod(seq, w)
        cell = {"row": row + 1, "column": col + 1, "group": num, "state": "gap"}
        if num is not None:
            g = groups[num]
            members = g["indices"]
            representative = min(members, key=lambda i: abs(ev[i]) if ev[i] is not None else 100)
            state = "review" if g["unknown"] or g["unverified"] or g["repeat"] else "candidate"
            if g["missing"] and not g["unknown"]:
                state = "missingEV"
            cell.update(
                **g,
                state=state,
                representative=representative,
                frames=[{"index": i, "ev": ev[i]} for i in members],
            )
            for other, horizontal in ((seq - 1, True), (seq - w, False)):
                if other < 0 or (horizontal and col == 0) or slots[other] is None:
                    continue
                match = measure(keys[cells[other]["representative"]], keys[representative])
                state = "unknown"
                if match:
                    major, minor = (
                        (match["dx"], match["dy"]) if horizontal else (match["dy"], match["dx"])
                    )
                    state = "estimate" if major > 0.03 and abs(minor) < major else "checkDirection"
                edges.append({"a": other, "b": seq, "state": state, "measurement": match})
        cells.append(cell)
    if any(key != lab.identity(source(i)) for i, key in keys.items()):
        raise ValueError("核对期间原片已变化")
    return {
        "schema": "pixcull.panorama.v1",
        "deliveryCount": 0,
        "stage": "unmerged",
        "slots": slots,
        "columns": w,
        "rows": req["height"],
        "cells": cells,
        "edges": edges,
        "levels": data["levels"] if bracket else [],
        "sweep": req.get("sweep", "right"),
    }
