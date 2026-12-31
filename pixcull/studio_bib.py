"""On-demand, local race-number reading. No identity, vote or permission inference."""

from __future__ import annotations

import io
import json
import math
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

_READER = threading.BoundedSemaphore(1)


def _native():
    # Runs in a short-lived CPU-only worker. No filename, EXIF or roster is passed in.
    import objc
    from Foundation import NSData, NSDictionary

    source = sys.stdin.buffer.read()
    objc.loadBundle(
        "Vision",
        {},
        bundle_path="/System/Library/Frameworks/Vision.framework",
        scan_classes=False,
    )
    request = objc.lookUpClass("VNRecognizeTextRequest").alloc().init()
    request.setRecognitionLanguages_(["en-US"])
    request.setUsesLanguageCorrection_(False)
    request.setPreferBackgroundProcessing_(True)
    request.setRecognitionLevel_(1)  # VNRequestTextRecognitionLevelFast
    request.setUsesCPUOnly_(True)
    data = NSData.dataWithBytes_length_(source, len(source))
    handler = (
        objc.lookUpClass("VNImageRequestHandler")
        .alloc()
        .initWithData_options_(data, NSDictionary.dictionary())
    )
    if not handler.performRequests_error_([request], None):
        raise ValueError("OCR unavailable")
    suggestions = []
    for item in request.results():
        box = item.boundingBox()
        x, y = box.origin.x, box.origin.y
        w, h = box.size.width, box.size.height
        for candidate in item.topCandidates_(1):
            text = str(candidate.string()).strip()
            if re.fullmatch(r"[a-zA-Z0-9_-]{1,16}", text) and re.search(r"[0-9]", text):
                suggestions.append([text, x, 1 - y - h, w, h])
        if len(suggestions) == 8:
            break
    print(json.dumps(suggestions))


def _read(data):
    if sys.platform != "darwin" or getattr(sys, "frozen", False):
        raise ValueError("此环境没有本机号码识别，请手动核号")
    try:
        proc = subprocess.run(
            [sys.executable, "-I", str(Path(__file__).resolve())],
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=8,
        )
        findings = json.loads(proc.stdout)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("本机读号超时，请缩小区域或手动核号") from exc
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        raise ValueError("本机文字识别不可用，请检查 macOS 的 PyObjC 环境或手动核号") from exc
    if not isinstance(findings, list) or len(findings) > 8:
        raise ValueError("无法读取号码候选，请手动核号")
    matches = []
    for row in findings:
        if (
            not isinstance(row, list)
            or len(row) != 5
            or not isinstance(row[0], str)
            or not re.fullmatch(r"[a-zA-Z0-9_-]{1,16}", row[0])
            or not re.search("[0-9]", row[0])
            or any(type(v) not in (int, float) or not math.isfinite(v) for v in row[1:])
        ):
            continue
        text, x, y, w, h = row
        if w <= 0 or h <= 0 or x < -0.001 or y < -0.001 or x + w > 1.001 or y + h > 1.001:
            continue
        matches.append({"text": text, "rect": [round(n, 5) for n in (x, y, w, h)]})
    return matches


def _prepare(crop):
    """One bounded pass for legibility hints, never a judgement about the photo."""
    from PIL import ImageChops, ImageOps

    crop = crop.convert("RGB")
    grey = crop.convert("L")
    lo, hi = grey.getextrema()
    width, height = grey.size
    if hi == lo:
        return None, "选区没有可见明暗变化，请重新取景"
    # Only the worker receives the stretched image. Preserve the crop and box coordinates.
    if hi - lo <= 32:
        return ImageOps.autocontrast(grey, cutoff=1), "明暗差小，已增强读号副本"
    if width < height:
        return crop, "选区偏窄，请确认侧身和号码两端"
    # A sharp change along the crop border can be the cut edge of a character.
    borders = (
        (0, 0, 1, height),
        (width - 1, 0, width, height),
        (0, 0, width, 1),
        (0, height - 1, width, height),
    )
    for box in borders:
        low, high = grey.crop(box).getextrema()
        if high - low > (hi - lo) * 0.6:
            return crop, "选区边缘有明显反差，请核实号码是否被截断"
    for dx, dy in ((1, 0), (0, 1)):
        delta = ImageChops.difference(grey, ImageChops.offset(grey, dx, dy))
        if delta.crop((dx, dy, width, height)).getextrema()[1] > (hi - lo) * 0.07:
            return crop, ""
    return crop, "边缘较软，请核实模糊处与前导零"


def evidence(uid, revision, order, i, signature):
    from pixcull.studio_proof import token

    return token("bib-source-v1", uid, revision, order, i, signature)


def inspect(project, request, count):
    from PIL import Image, ImageOps

    from pixcull import studio
    from pixcull.studio_field import _signature

    i, bounds = request.get("index"), request.get("rect")
    if (
        type(i) is not int
        or not 0 <= i < count
        or not isinstance(bounds, list)
        or len(bounds) != 4
        or any(type(n) is not int or not 0 <= n <= 10000 for n in bounds)
    ):
        raise ValueError("请指定原片和有效的号码区域")
    x, y, width, height = bounds
    if min(width, height) < 500 or x + width > 10000 or y + height > 10000:
        raise ValueError("号码区域过小或超出照片")

    def verify():
        uid = request["id"]
        signature = _signature(studio.source_for(uid, i).stat())
        if request.get("evidence") != evidence(
            uid, request["revision"], request["itemOrder"], i, signature
        ):
            raise ValueError("核号原片已变化，请重新核对赛事候选")

    if not _READER.acquire(blocking=False):
        raise ValueError("正在读取另一张号码牌，请稍后再试")
    try:
        verify()
        # Use the exact orientation and pixels from the studio original preview.
        raw = studio.image(request["id"], i, "original")
        with studio.budget.slot(project, large=True, deadline=time.monotonic() + 3):
            with Image.open(io.BytesIO(raw)) as image:
                upright = ImageOps.exif_transpose(image)
                w, h = upright.size
                crop = upright.crop(
                    (
                        round(w * x / 10000),
                        round(h * y / 10000),
                        round(w * (x + width) / 10000),
                        round(h * (y + height) / 10000),
                    )
                )
                if min(crop.size) < 18:
                    raise ValueError("选区像素不足，请扩大范围或手动核号")
                crop.thumbnail((1200, 1200))
                prepared, caution = _prepare(crop)
            results = []
            if prepared is not None:
                with io.BytesIO() as stream:
                    prepared.save(stream, format="PNG", compress_level=1)
                    results = _read(stream.getvalue())
        verify()
        return {"candidates": results, "rect": bounds, "caution": caution}
    finally:
        _READER.release()


if __name__ == "__main__":
    _native()
