"""On-demand checks of one rendered view and private, project-local edition comparisons."""

import base64
import io
import math
import time
from collections import defaultdict
from pathlib import Path

from PIL import Image, ImageOps

from pixcull.studio_field import _signature
from pixcull.studio_proof import digest, token

CATEGORIES = ("mirror", "number", "screen", "private")


def validated_regions(checks):
    assessed = []
    for check in checks:
        zones = check.get("zones", [])
        if not isinstance(zones, list) or len(zones) > 16:
            raise ValueError("每张最多复核 16 处隐私区域")
        for item in zones:
            if (
                not isinstance(item, dict)
                or item.keys() != {"rect", "category", "decision"}
                or item["category"] not in CATEGORIES
                or item["decision"] not in ("clear", "covered")
            ):
                raise ValueError("隐私区域尚未核对或仍需遮挡，不能批准")
            rect = item["rect"]
            if (
                not isinstance(rect, list)
                or len(rect) != 4
                or any(
                    type(x) not in (float, int) or not 0 <= x <= 1 or not math.isfinite(x)
                    for x in rect
                )
                or rect[0] >= rect[2]
                or rect[1] >= rect[3]
            ):
                raise ValueError("隐私区域超出画面")
        assessed.append({"file": check["file"], "digest": check["digest"], "zones": zones})
    return assessed


def _candidates(image):
    """Coarse geometry and face hints. Never infer identity, OCR or approval."""
    import cv2
    import numpy as np

    small = image.copy()
    small.thumbnail((480, 480))
    gray = np.array(small.convert("L"))
    h, w = gray.shape
    hints = []

    def add(x, y, width, height, kind):
        rect = [int(x) / w, int(y) / h, int(x + width) / w, int(y + height) / h]
        if not any(
            max(abs(a - b) for a, b in zip(rect, r["rect"], strict=True)) < 0.025 for r in hints
        ):
            hints.append({"rect": rect, "kind": kind})

    available = False
    try:
        path = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
        if path.is_file() and not (detector := cv2.CascadeClassifier(str(path))).empty():
            available = True
            if min(w, h) >= 48:
                for box in detector.detectMultiScale(gray, 1.16, 5, minSize=(24, 24))[:6]:
                    add(*box, "face")
    except (AttributeError, cv2.error, OSError):
        available = False
    edges = cv2.Canny(gray, 65, 145)
    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    for c in sorted(contours, key=cv2.contourArea, reverse=True)[:80]:
        if len(hints) >= 10:
            break
        x, y, a, b = cv2.boundingRect(c)
        if (
            min(a, b) < 9
            or not 0.003 <= a * b / (w * h) <= 0.52
            or not 1.12 <= a / b <= 6
            or cv2.contourArea(c) < a * b * 0.72
            or len(cv2.approxPolyDP(c, 0.03 * cv2.arcLength(c, True), True)) != 4
        ):
            continue
        add(x, y, a, b, "panel")
    return hints, available


def inspect_view(path, record, expected, pressure):
    if path.is_symlink() or not path.is_file() or expected != record["digest"]:
        raise ValueError("成品记录有变化，请重新回读")
    before = _signature(path.stat())
    if digest(path) != expected:
        raise ValueError("成品有变化，请重新回读")
    with Image.open(path) as im:
        orientation = im.getexif().get(274, 1)
        if orientation not in range(1, 9):
            raise ValueError("成品方向无效，请重新导出")
        size = im.size[::-1] if orientation >= 5 else im.size
        if list(size) != record["size"] or im.mode != "RGB":
            raise ValueError("成品尺寸或色彩模式变化，请重新回读")
        im.draft("RGB", (1024, 1024))
        if im.width * im.height > (6_000_000 if pressure else 54_000_000):
            raise ValueError("成品较大，请从待审目录查看原尺寸文件")
        im.thumbnail((1024, 1024))
        rgb = ImageOps.exif_transpose(im).convert("RGB")
    if before != _signature(path.stat()):
        raise ValueError("成品读取期间有变化，请重新回读")
    hints, face_available = ([], False) if pressure else _candidates(rgb)
    buf = io.BytesIO()
    rgb.save(buf, "JPEG", quality=91, exif=b"")
    return {
        "digest": expected,
        "preview": base64.b64encode(buf.getvalue()).decode("ascii"),
        "hints": hints,
        "faceAvailable": face_available,
        "pressure": pressure,
    }


def group(req):
    return token("space-editions-v1", req["purpose"], req["audience"])


def trace(rows, sources):
    """Use local opaque references. A changed source signature must be reviewed."""
    return [
        {
            "line": row["line"],
            "file": row["file"],
            "view": [token(f) for f in row["fields"][:5]],
            "source": token(sources[row["i"]][0].name, sources[row["i"]][2]),
            "recipe": token(sources[row["i"]][1], row["side"], row["kind"]),
        }
        for row in rows
    ]


def edition(req, result, sources):
    return {
        "group": group(req),
        "at": time.time_ns(),
        "revision": req["revision"],
        "sequence": req["sequence"],
        "rows": trace(result["rows"], sources),
        "audit": result["audit"],
    }


def changes(previous, current):
    """Pair unique sources first, then unique stations. Do not guess on ties."""
    unmatched = set(range(len(previous)))
    matched = {}
    for key in ("source", "view"):
        old, new = defaultdict(list), defaultdict(list)
        for i in unmatched:
            old[token(previous[i][key])].append(i)
        for i, row in enumerate(current):
            if i not in matched:
                new[token(row[key])].append(i)
        for value, ids in new.items():
            if len(ids) == 1 and len(old[value]) == 1:
                matched[ids[0]] = old[value][0]
                unmatched.remove(old[value][0])
    events = []
    for j, row in enumerate(current):
        if j not in matched:
            events.append({"line": row["line"], "file": row["file"], "changes": ["新增"]})
            continue
        i = matched[j]
        old = previous[i]
        diff = [
            name
            for name, a, b in zip(
                ("楼层", "房间", "机位", "朝向", "时段"), old["view"], row["view"], strict=True
            )
            if a != b
        ]
        if old["source"] != row["source"]:
            diff.append("原片替换或变动")
        if old["recipe"] != row["recipe"]:
            diff.append("配方")
        if old["line"] != row["line"]:
            diff.append("清单行")
        if i != j:
            diff.append("排序")
        if diff:
            events.append(
                {"line": row["line"], "file": row["file"], "former": old["file"], "changes": diff}
            )
    for i in sorted(unmatched):
        events.append(
            {"line": previous[i]["line"], "former": previous[i]["file"], "changes": ["移出"]}
        )
    return events
