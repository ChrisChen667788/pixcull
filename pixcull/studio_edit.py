"""Non-destructive local photo recipes. The same renderer is used for review and output."""

import base64
import io
import json
import math
import os
import secrets
import shutil
import tempfile
from collections import Counter
from contextlib import nullcontext
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
import tifffile
from PIL import Image, ImageCms, ImageDraw, ImageFont, ImageOps

from pixcull.io.formats import RAW_EXTS
from pixcull.studio_delivery import _key, _name
from pixcull.studio_proof import digest

LIMITS = {
    "exposure": 3,
    "temperature": 100,
    "tint": 100,
    "contrast": 100,
    "saturation": 100,
    "shadows": 100,
    "highlights": 100,
    "sharpness": 100,
    "straighten": 15,
    "x": 100,
    "y": 100,
}
ASPECTS = {
    "original": 0,
    "1:1": 1,
    "4:5": 0.8,
    "3:2": 1.5,
    "2:3": 2 / 3,
    "16:9": 16 / 9,
    "9:16": 9 / 16,
}


def validate(recipe):
    if not isinstance(recipe, dict) or recipe.keys() - (
        LIMITS.keys() | {"rotate", "mirror", "aspect", "masks", "curve"}
    ):
        raise ValueError("未知调节参数")
    for k, v in recipe.items():
        if k in LIMITS and (
            type(v) not in (float, int) or not math.isfinite(v) or abs(v) > LIMITS[k]
        ):
            raise ValueError("调节参数越界")
    if (
        type(recipe.get("rotate", 0)) is not int
        or recipe.get("rotate", 0) not in range(4)
        or type(recipe.get("mirror", False)) is not bool
        or recipe.get("aspect", "original") not in ASPECTS
    ):
        raise ValueError("旋转或裁切参数错误")
    if "curve" in recipe:
        points = recipe["curve"]
        if (
            not isinstance(points, list)
            or len(points) != 5
            or any(type(p) is not int or not 0 <= p <= 65535 for p in points)
            or points != sorted(points)
        ):
            raise ValueError("曲线需要 5 个递增或相等的 16 位码值")
    masks = recipe.get("masks", [])
    if not isinstance(masks, list) or len(masks) > 24:
        raise ValueError("最多支持 24 个局部蒙版")
    ranges = {
        "x": (0, 1),
        "y": (0, 1),
        "rx": (0.005, 1),
        "ry": (0.005, 1),
        "feather": (0.01, 1),
        "amount": (-100, 100),
    }
    for mask in masks:
        if (
            not isinstance(mask, dict)
            or mask.keys() - {"enabled", "parts", "region", "anchor"} != ranges.keys() | {"tool"}
            or type(mask.get("enabled", True)) is not bool
            or mask["tool"] not in ("dodge", "skin", "detail", "warm", "spot", "protect")
        ):
            raise ValueError("局部工具错误")
        if any(
            type(mask[k]) not in (float, int) or not a <= mask[k] <= b
            for k, (a, b) in ranges.items()
        ):
            raise ValueError("蒙版范围错误")
        region = mask.get("region", "general")
        if region not in ("general", "skin", "hair", "background"):
            raise ValueError("请选择局部调整区域")
        if region == "hair" and mask["tool"] in ("skin", "spot"):
            raise ValueError("发丝区域请使用保护或细节工具")
        parts = mask.get("parts", [])
        if not isinstance(parts, list) or len(parts) > 12:
            raise ValueError("单层最多组合 12 个选区")
        for part in parts:
            if (
                not isinstance(part, dict)
                or part.keys() - {"anchor"} != {"op", "x", "y", "rx", "ry", "feather"}
                or part["op"] not in ("add", "subtract", "intersect")
                or any(
                    type(part[k]) not in (int, float) or not a <= part[k] <= b
                    for k, (a, b) in ranges.items()
                    if k != "amount"
                )
            ):
                raise ValueError("组合选区无效")
        for shape in (mask, *parts):
            if "anchor" in shape:
                anchor = shape["anchor"]
                if not isinstance(anchor, dict) or anchor.keys() - {
                    "rotate",
                    "mirror",
                    "straighten",
                    "aspect",
                    "x",
                    "y",
                }:
                    raise ValueError("蒙版构图记录无效")
                validate(anchor)
        if mask["tool"] in ("spot", "protect") and mask["amount"] < 0:
            raise ValueError("修饰和保护强度不能为负")
    return recipe


def _upright_native(rgb, orientation):
    """Transform the stored raster once, before crop and mask coordinates are applied."""
    if orientation not in range(1, 9):
        raise ValueError("图像方向无效，请核对原片")
    if orientation >= 5:
        rgb = rgb.swapaxes(0, 1)
    if orientation in (2, 3, 6, 7):
        rgb = rgb[:, ::-1]
    if orientation in (3, 4, 7, 8):
        rgb = rgb[::-1]
    return np.ascontiguousarray(rgb)


def _oriented_tiff(path, orientation):
    # Unlike OpenCV's TIFF backend, tifffile returns stored samples without
    # applying a decoder-specific subset of the orientation transform.
    with tifffile.TiffFile(path) as source:
        page = source.pages[0]
        if page.photometric not in (1, 2) or page.dtype != np.uint16:
            raise ValueError("此 TIFF 不能按原始位深校正方向，请先转换为 16 位 sRGB")
        try:
            pixels = page.asarray(maxworkers=1)
        except (ValueError, RuntimeError, NotImplementedError) as exc:
            raise ValueError("无法无损读取带方向的 TIFF，请转存为无压缩 16 位 sRGB") from exc
        if pixels.ndim == 3 and page.planarconfig == 2:
            pixels = pixels.transpose(1, 2, 0)
        if page.photometric == 1:
            if pixels.ndim == 3:
                pixels = pixels[..., 0]
            pixels = np.repeat(pixels[:, :, None], 3, axis=2)
        if pixels.ndim != 3 or pixels.shape[2] < 3:
            raise ValueError("TIFF 通道异常，无法校正方向")
        return _upright_native(pixels[:, :, :3], orientation)


def _decode(path):
    if path.suffix.lower() in RAW_EXTS:
        try:
            import rawpy

            with rawpy.imread(str(path)) as raw:
                return raw.postprocess(
                    use_camera_wb=True,
                    output_bps=16,
                    gamma=(2.4, 12.92),
                    output_color=rawpy.ColorSpace.sRGB,
                )
        except Exception as exc:
            raise ValueError("无法显影此 RAW，请检查 LibRaw 支持或先导出 16 位 TIFF") from exc
    if path.suffix.lower() == ".heic" and ".heic" not in Image.registered_extensions():
        raise ValueError("当前环境缺少 HEIC 解码器，请先转换为 TIFF 或 JPEG")
    with Image.open(path) as image:
        icc = image.info.get("icc_profile")
        profile = ImageCms.ImageCmsProfile(io.BytesIO(icc)) if icc else None
        kind = image.format
        depth = 8
        if kind == "PNG":
            # Pillow also presents 16-bit RGB PNGs as RGB. Read the actual IHDR
            # bit depth before deciding whether its 8-bit fallback is safe.
            with path.open("rb") as header:
                header.seek(24)
                depth = int.from_bytes(header.read(1), "big")
        elif kind == "TIFF":
            depth = image.tag_v2.get(258, (8,))[0]
        if depth > 8:
            if profile and "srgb" not in ImageCms.getProfileName(profile).lower():
                raise ValueError("高位深输入请先转换为 sRGB")
            orientation = image.getexif().get(274, 1)
            # Looking for trailing PNG metadata may have decoded a second image.
            image.close()
            if kind == "TIFF" and orientation != 1 and depth == 16:
                return _oriented_tiff(path, orientation)
            try:
                rgb = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
            except cv2.error as exc:
                raise ValueError(f"无法无损读取高位深 {kind}") from exc
            if rgb is None or rgb.dtype != np.uint16:
                raise ValueError(f"无法无损读取高位深 {kind}")
            conversion = cv2.COLOR_GRAY2RGB if rgb.ndim == 2 else cv2.COLOR_BGR2RGB
            return _upright_native(cv2.cvtColor(rgb, conversion), orientation)
        oriented = ImageOps.exif_transpose(image)
        if profile:
            try:
                oriented = ImageCms.profileToProfile(
                    oriented, profile, ImageCms.createProfile("sRGB"), outputMode="RGB"
                )
            except ImageCms.PyCMSError as exc:
                raise ValueError("无法转换输入色彩配置") from exc
        return np.asarray(oriented.convert("RGB"), np.uint16) * 257


def _layout(w, h, v):
    """Plan the native straightening and crop after rotation and mirroring."""
    matrix = None
    if angle := v.get("straighten"):
        a = math.radians(abs(angle))
        scale = math.cos(a) + max(w / h, h / w) * math.sin(a)
        matrix = cv2.getRotationMatrix2D(((w - 1) / 2, (h - 1) / 2), -angle, 1)
        nw, nh = max(1, int(w / scale)), max(1, int(h / scale))
        matrix[:, 2] -= [(w - nw) / 2, (h - nh) / 2]
        h, w = nh, nw
    x = y = 0
    nw, nh = w, h
    aspect = ASPECTS[v.get("aspect", "original")]
    if aspect:
        nw, nh = max(1, min(w, round(h * aspect))), max(1, min(h, round(w / aspect)))
        x = round((w - nw) * (0.5 + v.get("x", 0) / 200))
        y = round((h - nh) * (0.5 + v.get("y", 0) / 200))
    return matrix, (w, h), (x, y, nw, nh)


def _geometry(rgb, v, side, *, trace=None):
    source = rgb.shape[:2]
    rgb = np.rot90(rgb, -v.get("rotate", 0))
    if v.get("mirror"):
        rgb = rgb[:, ::-1]
    matrix, size, (x, y, w, h) = _layout(rgb.shape[1], rgb.shape[0], v)
    if trace is not None:
        trace.update(
            source=source,
            offset=(x, y),
            inverse=(cv2.invertAffineTransform(matrix) if matrix is not None else None),
        )
    if matrix is not None:
        rgb = cv2.warpAffine(
            rgb, matrix, size, flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE
        )
    rgb = rgb[y : y + h, x : x + w]
    if max(w, h) > side:
        ratio = side / max(w, h)
        return cv2.resize(
            rgb, (max(1, round(w * ratio)), max(1, round(h * ratio))), interpolation=cv2.INTER_AREA
        )
    return np.ascontiguousarray(rgb)


def _placed(recipe, native_size, *, motion=None):
    """Transform each ellipse from its own draw-time crop. Never mutate saved geometry."""
    masks = recipe.get("masks", [])
    if not any("anchor" in s for mask in masks for s in [mask, *mask.get("parts", [])]):
        return recipe

    def plane(settings):
        a, b, _, d = _project_tone((0, 0, 1, 1), native_size, settings, outside=True)
        return np.vstack((np.column_stack((b - a, d - a, a)), [0, 0, 1]))

    dest = plane(recipe)
    transforms = {}

    def project(s):
        if "anchor" not in s:
            return s.copy()
        anchor = s["anchor"]
        k = tuple(sorted(anchor.items()))
        if k not in transforms:
            transforms[k] = (dest @ np.linalg.inv(plane(anchor)))[:2]
        transform = transforms[k]
        x, y = transform @ [s["x"], s["y"], 1]
        basis = transform[:, :2] @ np.diag([s["rx"], s["ry"]])
        rx, ry = np.linalg.norm(basis, axis=1)
        return {
            **s,
            "x": float(x),
            "y": float(y),
            "rx": float(rx),
            "ry": float(ry),
            "_inverse": np.linalg.inv(basis),
        }

    # The active brush was drawn on a different crop. Return the inverse
    # mapping for keyboard nudges in *display* coordinates, using exactly the
    # same rounded native crop as the renderer. Never persist it in a recipe.
    if motion is not None:
        layer = masks[-1]
        last = layer["parts"][-1] if layer.get("parts") else layer
        if "anchor" in last:
            motion.extend((plane(last["anchor"]) @ np.linalg.inv(dest))[:2].ravel().tolist())

    result = []
    for mask in masks:
        projected = project(mask)
        if mask.get("parts"):
            projected["parts"] = [project(part) for part in mask["parts"]]
        result.append(projected)
    return {**recipe, "masks": result}


def _linear(a):
    return np.where(a <= 0.04045, a / 12.92, ((a + 0.055) / 1.055) ** 2.4)


def _encode(a):
    a = np.maximum(0, a)
    return np.where(a <= 0.0031308, 12.92 * a, 1.055 * a ** (1 / 2.4) - 0.055)


def _extent(mask, w, h):
    shapes = [mask] + [part for part in mask.get("parts", []) if part["op"] == "add"]
    x = min(int((s["x"] - s["rx"]) * w) for s in shapes)
    y = min(int((s["y"] - s["ry"]) * h) for s in shapes)
    r = max(int((s["x"] + s["rx"]) * w) + 1 for s in shapes)
    b = max(int((s["y"] + s["ry"]) * h) + 1 for s in shapes)
    return x, y, r, b


def _opacity(mask, size, rect):
    """Evaluate in the affected crop. Combining shapes never compounds the color operation."""
    h, w = size
    x, y, r, b = rect
    yy, xx = np.ogrid[y:b, x:r]

    def ellipse(m):
        if "_inverse" in m:
            dx = (xx + 0.5) / w - m["x"]
            dy = (yy + 0.5) / h - m["y"]
            (a, b), (c, d) = m["_inverse"]
            dist = np.sqrt((a * dx + b * dy) ** 2 + (c * dx + d * dy) ** 2)
        else:
            dx = (xx + 0.5 - m["x"] * w) / (m["rx"] * w)
            dy = (yy + 0.5 - m["y"] * h) / (m["ry"] * h)
            dist = np.sqrt(dx**2 + dy**2)
        t = np.clip((1 - dist) / m["feather"], 0, 1).astype("float32")
        return t * t * (3 - 2 * t)

    alpha = ellipse(mask)
    for part in mask.get("parts", []):
        shape = ellipse(part)
        if part["op"] == "add":
            np.maximum(alpha, shape, out=alpha)
        elif part["op"] == "intersect":
            np.minimum(alpha, shape, out=alpha)
        else:
            alpha *= 1 - shape
    return alpha * mask["amount"] / 100


def _protect(alpha, bounds, size, masks):
    """Exclude hand-marked detail from smoothing, independent of layer order."""
    h, w = size
    x, y = bounds
    for mask in masks:
        x0, y0, r, b = _extent(mask, w, h)
        left, top = max(x0, x), max(y0, y)
        right, bottom = min(r, alpha.shape[1] + x), min(b, alpha.shape[0] + y)
        if left >= right or top >= bottom:
            continue
        alpha[top - y : bottom - y, left - x : right - x, 0] *= 1 - _opacity(
            mask, size, (left, top, right, bottom)
        )


def _local(rgb, m, protection=()):
    h, w = rgb.shape[:2]
    left, top, right, bottom = _extent(m, w, h)
    x, y = max(0, left - 8), max(0, top - 8)
    r, b = min(w, right + 8), min(h, bottom + 8)
    if x >= r or y >= b:
        return
    patch = rgb[y:b, x:r]
    a = patch.astype("float32") / 65535
    alpha = _opacity(m, (h, w), (x, y, r, b))[..., None]
    if m["tool"] in ("skin", "spot"):
        _protect(alpha, (x, y), (h, w), protection)
    if m["tool"] == "spot":
        # Small isolated blemishes only. Work on uint16 to keep export precision.
        change = cv2.medianBlur(patch, 5).astype("float32") / 65535 - a
    elif m["tool"] == "skin":
        low = cv2.bilateralFilter(a, 11, 0.115, 4)
        texture = a - cv2.GaussianBlur(a, (0, 0), 0.85)
        protect = np.clip(1 - np.abs(texture).max(axis=2, keepdims=True) * 9, 0, 1)
        change = (low - a + 0.32 * texture) * protect
    elif m["tool"] == "detail":
        change = (a - cv2.GaussianBlur(a, (0, 0), 1.4)) * 1.8
    elif m["tool"] == "warm":
        change = a * np.array([0.18, 0, -0.18], np.float32)
    else:
        change = a * 0.5
    patch[:] = np.clip((a + alpha * change) * 65535 + 0.5, 0, 65535).astype("uint16")


def develop(path, recipe, side, *, motion=None):
    v = validate(recipe)
    pixels = _decode(Path(path))
    v = _placed(v, pixels.shape[1::-1], motion=motion)
    rgb = _geometry(pixels, v, side)
    del pixels
    return _adjust(rgb, v)


_LAYER_TOOLS = {
    "texture": {"skin", "detail"},
    "blemish": {"spot"},
    "light": {"dodge", "warm"},
    "protect": {"protect"},
}


def layer_proof(path, recipe, layer, center):
    """Isolate one group on the native post-crop grid. Never change the stored recipe."""
    v = validate(recipe)
    if not isinstance(layer, str) or (
        layer not in _LAYER_TOOLS and layer not in ("skinArea", "hairArea", "backgroundArea")
    ):
        raise ValueError("请选择要核对的调整层")
    if (
        not isinstance(center, list)
        or len(center) != 2
        or not all(type(c) in (float, int) and 0 <= c <= 1 for c in center)
    ):
        raise ValueError("请在画面内选择对比位置")
    masks = v.get("masks", [])

    def matches(mask):
        if layer.endswith("Area"):
            return mask.get("region") == layer[:-4]
        return mask["tool"] in _LAYER_TOOLS[layer]

    retained = [m for m in masks if not matches(m)]
    affected = [m for m in masks if matches(m) and m.get("enabled", True) and m["amount"]]
    if not affected:
        raise ValueError("这组没有启用的调整，请先绘制蒙版并设置强度")

    def pack(image, fmt):
        with io.BytesIO() as buf:
            image.save(buf, fmt, quality=92)
            return base64.b64encode(buf.getvalue()).decode("ascii")

    def render_state(settings):
        # Use the same native-resolution filters as full-size export. Only the
        # patch and a navigation thumbnail survive into the second pass.
        pixels = develop(path, settings, side=2**31 - 1)
        h, w = pixels.shape[:2]
        x, y = [
            max(0, min(n - 192, round(c * n) - 96)) for n, c in zip((w, h), center, strict=True)
        ]
        patch = pixels[y : y + 192, x : x + 192].copy()
        ratio = min(1, 1280 / max(w, h))
        size = (max(1, round(w * ratio)), max(1, round(h * ratio)))
        thumb = cv2.resize(pixels, size, interpolation=cv2.INTER_AREA)
        return {
            "overview": pack(_eight(thumb), "JPEG"),
            "patch": pack(_eight(patch), "PNG"),
            "bounds": [x, y, patch.shape[1], patch.shape[0]],
            "size": [w, h],
        }, patch

    before, a = render_state({**v, "masks": retained})
    after, b = render_state(v)
    if before["size"] != after["size"]:
        raise ValueError("画面尺寸已变化，请重新核对")

    def texture(patch):
        grey = cv2.cvtColor(patch, cv2.COLOR_RGB2GRAY).astype("float32") / 65535
        return round(float(np.mean(np.abs(grey - cv2.GaussianBlur(grey, (0, 0), 1)))) * 100, 3)

    return {
        "before": before,
        "after": after,
        "texture": [texture(a), texture(b)],
        "count": len(affected),
        "changed": int(np.count_nonzero(np.any(a != b, axis=2))),
    }


def _project_tone(rect, size, v, *, outside=False):
    """Project EXIF-oriented source pixel edges into the exact native crop."""
    x0, y0, x1, y1 = rect
    pts = np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], dtype=np.float64)
    w, h = size
    pts *= [w, h]
    for _ in range(v.get("rotate", 0)):
        pts = np.column_stack((h - pts[:, 1], pts[:, 0]))
        w, h = h, w
    if v.get("mirror"):
        pts[:, 0] = w - pts[:, 0]
    matrix, _, (x, y, w, h) = _layout(w, h, v)
    if matrix is not None:
        # OpenCV affine transforms use pixel centres, not corner coordinates.
        pts = (pts - 0.5) @ matrix[:, :2].T + matrix[:, 2] + 0.5
    pts = (pts - [x, y]) / [w, h]
    if outside:
        return pts
    if pts.min() < -1e-9 or pts.max() > 1 + 1e-9:
        raise ValueError("裁切后取样框部分或全部在画面外，请将原图框移入保留区域再取样。")
    return np.clip(pts, 0, 1)


def _projected_values(rgb, polygon, *, black=False):
    """Count only pixel centres in the projected quadrilateral, in bounded strips."""
    h, w = rgb.shape[:2]
    corners = polygon * [w, h]
    axes = (corners[[1, 3]] - corners[0]).T
    if min(np.linalg.norm(axes, axis=0)) < 6 - 1e-8:
        raise ValueError("构图变换后区域不足 6 像素，请扩大原图取样框。")
    inverse = np.linalg.inv(axes)
    x0, y0 = np.floor(corners.min(axis=0)).astype(int)
    x1, y1 = np.ceil(corners.max(axis=0)).astype(int)
    dx = np.arange(x0, x1) + 0.5 - corners[0, 0]
    total = np.zeros(3, dtype=np.float64)
    count = high = low = 0
    for start in range(y0, y1, 64):
        stop = min(y1, start + 64)
        dy = (np.arange(start, stop) + 0.5 - corners[0, 1])[:, None]
        inside = np.ones((len(dy), len(dx)), dtype=bool)
        for a, b in inverse:
            pos = a * dx + b * dy
            inside &= (pos >= -1e-10) & (pos < 1 - 1e-10)
        pixels = rgb[start:stop, x0:x1][inside]
        count += len(pixels)
        total += pixels.sum(axis=0, dtype=np.float64)
        high += np.any(pixels == 65535, axis=1).sum()
        if black:
            low += np.any(pixels == 0, axis=1).sum()
    if count < 36:
        raise ValueError("构图变换后有效像素过少，请扩大取样框。")
    mean = total / count / 257
    return {
        "rgb": mean.tolist(),
        "luma": float(mean @ [0.2126, 0.7152, 0.0722]),
        "clipped": float(high * 100 / count),
        "count": count,
        **({"black": float(low * 100 / count)} if black else {}),
    }


def _tone_region(path, recipe, rect, *, basis=None):
    v = validate(recipe)
    if (
        not isinstance(rect, list)
        or len(rect) != 4
        or not all(type(x) in (int, float) and 0 <= x <= 1 for x in rect)
        or rect[0] >= rect[2]
        or rect[1] >= rect[3]
    ):
        raise ValueError("请重新圈选有效取样区域")
    mapped = v.get("aspect", "original") != "original" or any(
        v.get(k) for k in ("rotate", "straighten", "mirror")
    )
    if basis not in (None, "oriented-original") or (mapped and basis is None):
        raise ValueError("构图已变化，请从原图重新框选后取样。")
    if path.suffix.lower() in RAW_EXTS:
        raise ValueError("RAW 嵌入图与显影范围可能不同，请在显影后的 TIFF 上核对。")
    with Image.open(path) as image:
        if image.getexif().get(274, 1) != 1 and path.suffix.lower() in (".tif", ".tiff", ".png"):
            raise ValueError("高位深图像的方向未统一，请先核对构图。")
        size = image.size
        if image.getexif().get(274, 1) in (5, 6, 7, 8):
            size = size[::-1]
    return v, _project_tone(rect, size, v) if mapped else None


def _bounds(rgb, rect):
    h, w = rgb.shape[:2]
    x0, y0, x1, y1 = (int(a * b) for a, b in zip(rect, (w, h, w, h), strict=True))
    if min(x1 - x0, y1 - y0) < 6:
        raise ValueError("区域不足 6 像素，请扩大取样框。")

    return x0, y0, x1, y1


def _tone_values(area):
    mean = area.mean(axis=(0, 1)) / 257
    return {
        "rgb": mean.tolist(),
        "luma": float(mean @ [0.2126, 0.7152, 0.0722]),
        "clipped": float(np.any(area == 65535, axis=2).mean() * 100),
        "count": area.shape[0] * area.shape[1],
    }


def _delivered_pixels(target, space):
    """Read native codes only for a render bound to its verified local recipe."""
    if space == "sRGB":
        return _decode(target)
    if space != "P3":
        raise ValueError("无法核对成品的色彩空间")
    expected = Path("/System/Library/ColorSync/Profiles/Display P3.icc")
    with Image.open(target) as image:
        if not expected.is_file() or image.info.get("icc_profile") != expected.read_bytes():
            raise ValueError("成品的 Display P3 配置与输出配置不一致")
        if image.mode != "RGB" or image.getexif().get(274, 1) != 1:
            raise ValueError("无法核对成品的通道或方向")
        if image.format == "TIFF" and image.tag_v2.get(258) == (16, 16, 16):
            pixels = tifffile.imread(target)
            if pixels.dtype != np.uint16 or pixels.shape != (image.height, image.width, 3):
                raise ValueError("成品的 16 位通道不完整")
            return pixels
        return np.asarray(image, np.uint16) * 257


def _edge_samples(rgb, polygon):
    """Read the nine native-code neighbourhoods without creating any crop previews."""
    h, w = rgb.shape[:2]
    a, b, _, d = polygon
    # Use the same source axes for the navigator and the selected patch.
    # A small window keeps separate features distinguishable even when the
    # entire output fits in the loupe. Never sum overlapping windows.
    samples = []
    for i in range(9):
        focus = a + (b - a) * (i % 3) / 2 + (d - a) * (i // 3) / 2
        px = min(w - 1, max(0, int(focus[0] * w)))
        py = min(h - 1, max(0, int(focus[1] * h)))
        area = rgb[max(0, py - 16) : py + 17, max(0, px - 16) : px + 17]
        clipped = np.any((area == 65535) | (area == 0), axis=2)
        samples.append(
            {
                "focus": [px, py],
                "limited": int(clipped.sum()),
                "pixels": int(clipped.size),
            }
        )
    return samples


def _edge_detail(rgb, polygon, point, space, *, samples=None):
    """One transient loupe on the verified render. The 3x3 grid follows source axes."""
    h, w = rgb.shape[:2]
    if samples is None:
        samples = _edge_samples(rgb, polygon)
    x, y = samples[point]["focus"]
    left = max(0, min(x - 80, w - 160))
    top = max(0, min(y - 80, h - 160))
    patch = rgb[top : top + 160, left : left + 160]
    # Compute limits on native codes. A 16-bit near-white may look white in
    # the 8-bit preview but must not be marked as clipped.
    high = np.any(patch == 65535, axis=2)
    low = np.any(patch == 0, axis=2)
    flags = np.zeros((*patch.shape[:2], 4), dtype=np.uint8)
    flags[high] = (255, 90, 59, 230)
    flags[low] = (53, 188, 255, 230)
    flags[high & low] = (221, 110, 255, 230)

    def png(pixels, **opts):
        with io.BytesIO() as buf:
            Image.fromarray(pixels).save(buf, "PNG", **opts)
            return base64.b64encode(buf.getvalue()).decode("ascii")

    profile = {}
    if space == "P3":
        profile["icc_profile"] = Path(
            "/System/Library/ColorSync/Profiles/Display P3.icc"
        ).read_bytes()
    return {
        "point": point,
        "samples": samples,
        "focus": [x, y],
        "origin": [left, top],
        "size": list(patch.shape[1::-1]),
        "high": int(high.sum()),
        "low": int(low.sum()),
        "both": int((high & low).sum()),
        "image": png(np.rint(patch / 257).astype(np.uint8), **profile),
        "limits": png(flags),
    }


def output_tone(source, target, row, rect, *, basis=None, edge_point=None):
    """Measure native channel codes before any display conversion or gamut clipping."""
    if edge_point is not None and (type(edge_point) is not int or not 0 <= edge_point <= 8):
        raise ValueError("请重新选择取样框上的位置")
    _, polygon = _tone_region(source, row["recipe"], rect, basis=basis)
    if digest(source) != row["source"] or digest(target) != row["digest"]:
        raise ValueError("原片或成品已变更，请重新输出并核对")
    space = row["space"]
    rgb = _delivered_pixels(target, space)
    if list(rgb.shape[1::-1]) != row["size"]:
        raise ValueError("成品尺寸与输出记录不符")
    if polygon is not None:
        values = _projected_values(rgb, polygon, black=True)
        values["polygon"] = polygon.tolist()
    else:
        x0, y0, x1, y1 = _bounds(rgb, rect)
        area = rgb[y0:y1, x0:x1]
        values = _tone_values(area)
        values["black"] = float(np.any(area == 0, axis=2).mean() * 100)
    if space == "P3":
        # As in the sRGB view, this is an encoded-channel brightness index,
        # not a measurement of absolute luminance or scene exposure.
        values["luma"] = float(np.dot(values["rgb"], [0.22897456, 0.69173852, 0.07928692]))
    if polygon is None:
        w, h = row["size"]
        polygon = np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]]) / [w, h]
    samples = _edge_samples(rgb, polygon)
    # Keep only counts for the series comparison. No pixels or crop URLs are stored.
    values["edgeCounts"] = [[s["limited"], s["pixels"]] for s in samples]
    if edge_point is not None:
        values["detail"] = _edge_detail(rgb, polygon, edge_point, space, samples=samples)
    return {**values, "space": space, "size": row["size"]}


def tone_proof(path, recipe, rect, *, basis=None):
    """Compare the same patch before and after a saved recipe. No image leaves the renderer."""
    v, polygon = _tone_region(path, recipe, rect, basis=basis)
    pixels = _decode(path)
    v = _placed(v, pixels.shape[1::-1])
    rgb = _geometry(pixels, v, 1600)
    del pixels
    h, w = rgb.shape[:2]
    if polygon is not None:
        before = _projected_values(rgb, polygon)
        _adjust(rgb, v)
        return {
            "before": before,
            "after": _projected_values(rgb, polygon),
            "side": max(h, w),
            "size": [w, h],
            "polygon": polygon.tolist(),
        }
    x0, y0, x1, y1 = _bounds(rgb, rect)
    before = _tone_values(rgb[y0:y1, x0:x1])
    # Render the whole preview so feathering and spatial filters see the same neighbours.
    _adjust(rgb, v)
    return {"before": before, "after": _tone_values(rgb[y0:y1, x0:x1]), "side": max(h, w)}


CURVE_X = (0, 16384, 32768, 49152, 65535)


def curve_proof(path, recipe):
    """Measure the same native 16-bit codes sent to the sRGB TIFF writer."""
    rgb = develop(path, recipe, 2**31 - 1)
    low = np.zeros(3, np.int64)
    high = low.copy()
    for y in range(0, len(rgb), 128):
        strip = rgb[y : y + 128]
        low += (strip == 0).sum(axis=(0, 1))
        high += (strip == 65535).sum(axis=(0, 1))
    return {
        "space": "sRGB",
        "depth": 16,
        "count": rgb.shape[0] * rgb.shape[1],
        "high": high.tolist(),
        "low": low.tolist(),
        "points": list(recipe.get("curve", CURVE_X)),
    }


def _adjust(rgb, v):
    temp, tint = v.get("temperature", 0) / 350, v.get("tint", 0) / 450
    gain = np.array([1 + temp + tint, 1 - tint, 1 - temp + tint], np.float32) * 2 ** v.get(
        "exposure", 0
    )
    if any(
        v.get(k)
        for k in (
            "exposure",
            "temperature",
            "tint",
            "contrast",
            "saturation",
            "highlights",
            "shadows",
        )
    ):
        for y in range(0, len(rgb), 128):
            strip = rgb[y : y + 128]
            a = _encode(_linear(strip.astype("float32") / 65535) * gain)
            light = np.clip(a @ np.array([0.2126, 0.7152, 0.0722], np.float32), 0, 1)[..., None]
            a += (a - light) * (v.get("saturation", 0) / 100)
            a += (
                light
                * (1 - light)
                * ((1 - light) * v.get("shadows", 0) + light * v.get("highlights", 0))
                / 80
            )
            a = (a - 0.5) * (1 + v.get("contrast", 0) / 100) + 0.5
            strip[:] = np.clip(a * 65535 + 0.5, 0, 65535).astype("uint16")
    if "curve" in v:
        lut = np.rint(np.interp(np.arange(65536), CURVE_X, v["curve"])).astype("uint16")
        for y in range(0, len(rgb), 128):
            strip = rgb[y : y + 128]
            strip[:] = lut[strip]
    if sharp := v.get("sharpness"):
        blur = cv2.GaussianBlur(rgb, (0, 0), 1.5)
        cv2.addWeighted(rgb, 1 + sharp / 100, blur, -sharp / 100, 0, dst=rgb)
    active = [mask for mask in v.get("masks", []) if mask.get("enabled", True) and mask["amount"]]
    protection = [mask for mask in active if mask["tool"] == "protect"]
    for mask in active:
        if mask["tool"] != "protect":
            _local(rgb, mask, protection)
    return rgb


def _eight(rgb):
    return Image.fromarray(cv2.convertScaleAbs(rgb, alpha=1 / 257))


def render(path, recipe, side=4096):
    return _eight(develop(path, recipe, side))


def render_channels(path, recipe, sides):
    """Render in ascending size order using one decode of one original.

    Results are read-only inputs for channel-specific copies. Always resize
    from the native pixels before tone, sharpening, and mask adjustments.
    """
    if (
        not sides
        or any(type(side) is not int or side < 1 for side in sides)
        or list(sides) != sorted(sides)
    ):
        raise ValueError("请按长边从小到大生成渠道副本")
    settings = validate(recipe)
    pixels = _decode(Path(path))
    settings = _placed(settings, pixels.shape[1::-1])
    for index, side in enumerate(sides):
        scaled = _geometry(pixels, settings, side)
        # _adjust is in-place. An alias of the native buffer means that
        # geometry didn't downsample, so no larger size needs that buffer.
        if (
            index == len(sides) - 1
            or max(scaled.shape[:2]) < side
            or np.shares_memory(scaled, pixels)
        ):
            del pixels
            image = _eight(_adjust(scaled, settings))
            del scaled
            for _ in range(index, len(sides)):
                yield image
            return
        image = _eight(_adjust(scaled, settings))
        del scaled
        yield image
        del image


def jpeg_pair(path, before, after, side):
    """Produce a complete saved/draft pair from a single native decode."""
    left, right = validate(before), validate(after)
    pixels = _decode(Path(path))
    left = _placed(left, pixels.shape[1::-1])
    right = _placed(right, pixels.shape[1::-1])
    same_geometry = all(
        left.get(k) == right.get(k) for k in ("rotate", "mirror", "aspect", "straighten", "x", "y")
    )

    def encode(view, recipe):
        with io.BytesIO() as stream, _eight(_adjust(view, recipe)) as image:
            image.save(stream, format="JPEG", quality=95, subsampling=0)
            return stream.getvalue()

    first = _geometry(pixels, left, side)
    if same_geometry:
        del pixels
        # _adjust writes in place. Never pass the modified pixels to the other side.
        a = encode(first if left == right else first.copy(), left)
        b = a if left == right else encode(first, right)
    else:
        if np.shares_memory(first, pixels):
            first = first.copy()
        a = encode(first, left)
        del first
        second = _geometry(pixels, right, side)
        del pixels
        b = encode(second, right)
    return b"".join((len(a).to_bytes(4, "big"), len(b).to_bytes(4, "big"), a, b))


@lru_cache(maxsize=12)
def _preview(path, recipe, side, stamp):
    stream = io.BytesIO()
    settings = json.loads(recipe)
    motion = []
    if settings.get("masks"):
        image = _eight(develop(path, settings, side, motion=motion))
    else:
        image = render(path, settings, side)
    image.save(stream, format="JPEG", quality=95, subsampling=0)
    return stream.getvalue(), tuple(motion)


def jpeg(path, recipe, side, *, cache=True, motion=None):
    """Use the local display cache only for in-app previews, never for recipient copies."""
    s = Path(path).stat()
    fn = _preview if cache and side <= 1600 else _preview.__wrapped__
    payload, transform = fn(
        path,
        json.dumps(validate(recipe), sort_keys=True),
        side,
        (s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns),
    )
    if motion is not None:
        motion.extend(transform)
    return payload


@lru_cache(maxsize=1)
def _srgb_bytes():
    # Fixed LittleCMS sRGB built-in profile. Its embedded rights notice reads
    # "No copyright, use freely". Generated once with
    # ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes().
    # Creating it per process puts a different creation time in otherwise
    # identical exports. Never normalize an input or a device profile.
    return base64.b64decode(
        b"AAACTGxjbXMEQAAAbW50clJHQiBYWVogB+oADAAdAA0ALgAiYWNzcEFQUEwAAAAAAAAAAAAAAAAAAAAAAAAA"
        b"AAAAAAAAAPbWAAEAAAAA0y1sY21zAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
        b"AAAAAAALZGVzYwAAAQgAAAA2Y3BydAAAAUAAAABMd3RwdAAAAYwAAAAUY2hhZAAAAaAAAAAsclhZWgAAAcwA"
        b"AAAUYlhZWgAAAeAAAAAUZ1hZWgAAAfQAAAAUclRSQwAAAggAAAAgZ1RSQwAAAggAAAAgYlRSQwAAAggAAAAg"
        b"Y2hybQAAAigAAAAkbWx1YwAAAAAAAAABAAAADGVuVVMAAAAaAAAAHABzAFIARwBCACAAYgB1AGkAbAB0AC0A"
        b"aQBuAABtbHVjAAAAAAAAAAEAAAAMZW5VUwAAADAAAAAcAE4AbwAgAGMAbwBwAHkAcgBpAGcAaAB0ACwAIAB1"
        b"AHMAZQAgAGYAcgBlAGUAbAB5WFlaIAAAAAAAAPbWAAEAAAAA0y1zZjMyAAAAAAABDEIAAAXe///zJQAAB5MA"
        b"AP2Q///7of///aIAAAPcAADAblhZWiAAAAAAAABvoAAAOPUAAAOQWFlaIAAAAAAAACSfAAAPhAAAtsNYWVog"
        b"AAAAAAAAYpcAALeHAAAY2XBhcmEAAAAAAAMAAAACZmYAAPKnAAANWQAAE9AAAApbY2hybQAAAAAAAwAAAACj"
        b"1wAAVHsAAEzNAACZmgAAJmYAAA9c",
        validate=True,
    )


def _finish(rgb, watermark, space):
    if watermark:
        h, w = rgb.shape[:2]
        size = max(9, min(w, h) // 36)
        font = Path("/System/Library/Fonts/Hiragino Sans GB.ttc")
        face = (
            ImageFont.truetype(str(font), size)
            if font.exists()
            else ImageFont.load_default(size=size)
        )
        mask = Image.new("L", (w, h))
        draw = ImageDraw.Draw(mask)
        if draw.textlength(watermark, font=face) > w - size:
            raise ValueError("水印过长，请缩短文字")
        draw.text((w - size // 2, h - size // 2), watermark, font=face, fill=180, anchor="rb")
        for y in range(0, h, 128):
            a = rgb[y : y + 128]
            opacity = (
                np.asarray(mask.crop((0, y, w, y + len(a))))[..., None].astype("float32") / 255
            )
            a[:] = a + (65535 - a) * opacity
    if space == "P3":
        path = Path("/System/Library/ColorSync/Profiles/Display P3.icc")
        if not path.is_file():
            raise ValueError("本机没有 Display P3 配置文件，请选 sRGB")
        transform = np.array(
            [[0.822462, 0.177538, 0], [0.033194, 0.966806, 0], [0.017083, 0.072397, 0.91052]],
            np.float32,
        )
        for y in range(0, len(rgb), 128):
            a = rgb[y : y + 128]
            a[:] = np.clip(
                _encode(_linear(a.astype("float32") / 65535) @ transform.T) * 65535 + 0.5, 0, 65535
            )
        return path.read_bytes()
    return _srgb_bytes()


def receipt_path(directory):
    root = directory.parent
    if root.name.startswith("sizes-eco_") and len(root.name) > 14 and directory.name.startswith("max-"):
        return root.with_name(f".{root.name}.{directory.name}.receipt.json")
    return directory.with_name("." + directory.name + ".receipt.json")


def output_names(names, suffix):
    """Use one extension, keeping conflicting RAW/JPEG stems distinct in any input order."""
    stems = {name: str(Path(name).with_suffix("")) for name in names}
    counts = Counter(_key(stem) for stem in stems.values())
    reserved = {_key(stem) for stem in stems.values()}
    result = {}
    for name in sorted(stems, key=_key):
        stem = stems[name]
        if counts[_key(stem)] > 1:
            base = f"{stem}-{Path(name).suffix[1:].lower() or 'original'}"
            stem = base
            n = 2
            while _key(stem) in reserved:
                stem = f"{base}-{n}"
                n += 1
            reserved.add(_key(stem))
        result[name] = stem + suffix
    return result


def _public_inventory(folder, proof, level):
    """Rebuild public metadata from rendered dimensions and opaque aliases only."""
    files = {row["output"] for row in proof.values()}
    sidecars = {}
    catalog = []
    for row in sorted(proof.values(), key=lambda x: x["output"]):
        name = row["output"]
        width, height = row["size"]
        catalog.append({"file": name, "width": width, "height": height})
        if level == "habitat":
            sidecars[Path(name).with_suffix(".xmp").name] = (
                '<x:xmpmeta xmlns:x="adobe:ns:meta/">'
                '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
                '<rdf:Description rdf:about="" xmlns:tiff="http://ns.adobe.com/tiff/1.0/" '
                f'tiff:ImageWidth="{width}" tiff:ImageLength="{height}"/>'
                "</rdf:RDF></x:xmpmeta>"
            ).encode()
    sidecars["manifest.json"] = json.dumps(catalog, indent=2).encode()
    for name, data in sidecars.items():
        with (folder / name).open("xb") as f:
            f.write(data)
    if (
        {p.name for p in folder.iterdir()} != files | sidecars.keys()
        or any(p.is_symlink() or not p.is_file() for p in folder.iterdir())
        or any((folder / name).read_bytes() != data for name, data in sidecars.items())
    ):
        raise ValueError("生态输出含有未核对的文件，已取消本次输出")


def export(
    project, records, kind, side, output=None, *, aliases=None, before_render=None,
    before_publish=None, frame_guard=None,
):
    options = {} if output is None else output
    suffix = {"JPEG": ".jpg", "PNG": ".png", "TIFF": ".tif", "TIFF16": ".tif"}
    if not isinstance(options, dict) or options.keys() - {
        "space",
        "watermark",
        "quality",
        "location",
        "wildlife",
    }:
        raise ValueError("未知输出参数")
    space, mark = options.get("space", "sRGB"), options.get("watermark", "")
    quality = options.get("quality", 96)
    location = options.get("location", "strip")
    protection = options.get("wildlife", "off")
    if protection not in ("off", "habitat", "sensitive"):
        raise ValueError("请选择生态位置保护级别")
    if protection != "off" and (location != "strip" or mark != ""):
        raise ValueError("生态输出不能保留定位或文字水印")
    if (
        kind not in suffix
        or type(side) is not int
        or not 64 <= side <= 65535
        or space not in ("sRGB", "P3")
        or not isinstance(mark, str)
        or len(mark) > 80
        or not mark.isprintable()
        or type(quality) is not int
        or not 60 <= quality <= 100
        or location not in ("strip", "gps")
        or (location == "gps" and kind != "JPEG")
    ):
        raise ValueError("输出设置无效，保留定位仅支持 JPEG")
    records = list(records)
    if not records or len({_key(_name(n)) for n, _, _ in records}) != len(records):
        raise ValueError("输出为空或名称冲突")
    outputs = output_names([name for name, _, _ in records], suffix[kind])
    if protection != "off":
        if protection == "habitat":
            outputs = {name: f"frame-{i:06d}{suffix[kind]}" for i, name in enumerate(outputs, 1)}
        else:
            outputs = {
                name: (aliases or {}).get(name) or secrets.token_hex(12) + suffix[kind]
                for name in outputs
            }
            for alias in outputs.values():
                stem = alias.removesuffix(suffix[kind])
                if (
                    not alias.endswith(suffix[kind])
                    or len(stem) != 24
                    or set(stem) - set("0123456789abcdef")
                ):
                    raise ValueError("生态编号无效")
        if len(set(outputs.values())) != len(outputs):
            raise ValueError("生态编号冲突，请重试")
    pending = Path(tempfile.mkdtemp(prefix=".develop-", dir=project))
    directory = pending.with_name(pending.name[1:])
    receipt = receipt_path(directory)
    files, proof = {}, {}
    created = False
    try:
        for name, source, recipe in records:
            with frame_guard() if frame_guard else nullcontext():
                if before_render is not None:
                    before_render()
                relative = outputs[name]
                target = pending / relative
                target.parent.mkdir(exist_ok=True, parents=True)
                before = digest(source)
                rgb = develop(source, recipe, side)
                h, w = rgb.shape[:2]
                if shutil.disk_usage(project).free < rgb.nbytes + 1024**2:
                    raise ValueError("磁盘空间不足")
                profile = _finish(rgb, mark, space)
                if kind == "TIFF16":
                    tifffile.imwrite(target, rgb, photometric="rgb", metadata=None, iccprofile=profile)
                    with tifffile.TiffFile(target) as t:
                        if t.pages[0].bitspersample != 16 or not np.array_equal(t.asarray(), rgb):
                            raise ValueError("16 位像素回读失败")
                else:
                    extra = {}
                    if location == "gps":
                        with Image.open(source) as im:
                            gps = im.getexif().get_ifd(34853)
                            if gps:
                                exif = Image.Exif()
                                exif[34853] = gps
                                extra["exif"] = exif
                    _eight(rgb).save(target, format=kind, quality=quality, icc_profile=profile, **extra)
                with Image.open(target) as check:
                    if (
                        check.size != (w, h)
                        or not check.info.get("icc_profile")
                        or (location == "strip" and 34853 in check.getexif())
                    ):
                        raise ValueError("成品尺寸、配置或定位信息错误")
                    check.load()
                    if location == "strip":
                        from pixcull.studio_privacy import verify_stripped

                        verify_stripped(check)
                if digest(source) != before:
                    raise ValueError("输出期间原片已改变")
                files[name] = relative
                proof[name] = {
                    "output": relative,
                    "source": before,
                    "digest": digest(target),
                    "size": [w, h],
                    "space": space,
                    "recipe": recipe,
                    "options": options,
                }
                del rgb
        if protection != "off":
            _public_inventory(pending, proof, protection)
        if directory.exists():
            raise ValueError("成品目录已存在")
        with receipt.open("x", encoding="utf-8") as f:
            created = True
            json.dump(proof, f)
            f.flush()
            os.fsync(f.fileno())
        result = {
            "directory": str(directory),
            "mapping": files,
            "originals": str(Path(records[0][1]).parents[len(Path(records[0][0]).parts) - 1]),
        }
        if before_publish:
            before_publish(result, pending)
        pending.rename(directory)
        return result
    except BaseException:
        shutil.rmtree(pending, ignore_errors=True)
        if created:
            receipt.unlink(missing_ok=True)
        raise


def export_pair(project, records, kind, side, second, output, *, before_publish=None, frame_guard=None):
    """Publish both sizes and their independent receipts in one directory rename."""
    if any(type(n) is not int or not 64 <= n <= 65535 for n in (side, second)) or side == second:
        raise ValueError("请设置两个不同的长边上限，范围 64–65535 px")
    records = list(records)
    protected = isinstance(output, dict) and output.get("wildlife", "off") != "off"
    prefix = ".sizes-eco_" if protected else ".sizes-"
    pending = Path(tempfile.mkdtemp(prefix=prefix, dir=project))
    private_receipts = []
    final = pending.with_name(pending.name[1:])
    variants = []
    try:
        sources = None
        for cap in (side, second):
            options = {"frame_guard": frame_guard} if frame_guard else {}
            if protected and variants:
                options["aliases"] = variants[0]["mapping"]
            variant = export(pending, records, kind, cap, output, **options)
            directory = Path(variant["directory"])
            proof = json.loads(receipt_path(directory).read_text(encoding="utf-8"))
            current = {name: row["source"] for name, row in proof.items()}
            if sources is not None and current != sources:
                raise ValueError("两次渲染间原片发生变化，已取消整批输出")
            sources = current
            grouped = pending / f"max-{cap}px"
            directory.rename(grouped)
            if protected:
                # Never publish a hidden source-name ledger in the shared parent.
                receipt = receipt_path(final / grouped.name)
                with receipt.open("xb") as f:
                    private_receipts.append(receipt)
                    f.write(receipt_path(directory).read_bytes())
                    f.flush()
                    os.fsync(f.fileno())
                receipt_path(directory).unlink()
            else:
                receipt_path(directory).rename(receipt_path(grouped))
            variants.append({**variant, "directory": str(final / grouped.name), "side": cap})
        if protected and {p.name for p in pending.iterdir()} != {f"max-{cap}px" for cap in (side, second)}:
            raise ValueError("导出目录含有未核对的文件")
        if final.exists():
            raise ValueError("成品目录已存在")
        result = {**variants[0], "variants": variants}
        if before_publish:
            before_publish(result, pending)
        pending.rename(final)
        return result
    except BaseException:
        if pending.exists():
            for receipt in private_receipts:
                receipt.unlink(missing_ok=True)
        shutil.rmtree(pending, ignore_errors=True)
        raise
