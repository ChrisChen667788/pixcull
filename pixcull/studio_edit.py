"""Non-destructive local photo recipes. The same renderer is used for review and output."""

import io
import math
import shutil
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter, ImageOps

from pixcull.io.loader import load_image_for_display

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
        LIMITS.keys() | {"rotate", "mirror", "aspect"}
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
    return recipe


def render(path, recipe, side=4096):
    v = validate(recipe)
    im = load_image_for_display(path, max_side=side)
    if im is None:
        raise ValueError("无法解码原片")
    im = im.convert("RGB")
    if v.get("rotate"):
        im = im.rotate(-90 * v["rotate"], expand=True)
    if v.get("mirror"):
        im = ImageOps.mirror(im)
    if v.get("straighten"):
        a = math.radians(abs(v["straighten"]))
        w, h = im.size
        scale = math.cos(a) + max(w / h, h / w) * math.sin(a)
        im = im.rotate(-v["straighten"], resample=Image.Resampling.BICUBIC)
        im = im.crop(
            ((w - w / scale) / 2, (h - h / scale) / 2, (w + w / scale) / 2, (h + h / scale) / 2)
        )
    aspect = ASPECTS[v.get("aspect", "original")]
    if aspect:
        w, h = im.size
        w1 = max(1, min(w, round(h * aspect)))
        h1 = max(1, min(h, round(w / aspect)))
        x = round((w - w1) * (0.5 + v.get("x", 0) / 200))
        y = round((h - h1) * (0.5 + v.get("y", 0) / 200))
        im = im.crop((x, y, x + w1, y + h1))
    # Apply in bounded strips so an R5 file does not require a second float image.
    if any(v.get(k) for k in ("exposure", "temperature", "tint", "shadows", "highlights")):
        temp, tint = v.get("temperature", 0) / 350, v.get("tint", 0) / 450
        rgb = np.array([1 + temp + tint, 1 - tint, 1 - temp + tint], np.float32) * 2 ** (
            v.get("exposure", 0) / 2.2
        )
        for y in range(0, im.height, 160):
            a = np.asarray(im.crop((0, y, im.width, min(y + 160, im.height))), np.float32) / 255
            luma = a.mean(axis=-1, keepdims=True)
            a = (
                a * rgb
                + luma
                * (1 - luma)
                * ((1 - luma) * v.get("shadows", 0) + luma * v.get("highlights", 0))
                / 80
            )
            im.paste(Image.fromarray(np.clip(a * 255 + 0.5, 0, 255).astype("uint8")), (0, y))
    for k, cls in (("contrast", ImageEnhance.Contrast), ("saturation", ImageEnhance.Color)):
        if v.get(k):
            im = cls(im).enhance(1 + v[k] / 100)
    sharp = v.get("sharpness", 0)
    if sharp > 0:
        im = im.filter(ImageFilter.UnsharpMask(1.5, round(sharp * 2), 2))
    elif sharp < 0:
        im = im.filter(ImageFilter.GaussianBlur(-sharp / 50))
    return im


def jpeg(path, recipe, side):
    stream = io.BytesIO()
    render(path, recipe, side).save(stream, format="JPEG", quality=95)
    return stream.getvalue()


def export(project, records, kind, side):
    if (
        kind not in ("JPEG", "PNG", "TIFF")
        or type(side) is not int
        or side not in (2048, 4096, 65535)
    ):
        raise ValueError("输出设置无效")
    from PIL import ImageCms

    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    pending = Path(tempfile.mkdtemp(prefix=".develop-", dir=project))
    files = {}
    try:
        for name, source, recipe in records:
            relative = name + {"JPEG": ".jpg", "PNG": ".png", "TIFF": ".tif"}[kind]
            target = pending / relative
            target.parent.mkdir(exist_ok=True, parents=True)
            frame = render(source, recipe, side)
            frame.info.clear()
            frame.save(target, format=kind, quality=96, icc_profile=profile)
            with Image.open(target) as check:
                if check.size != frame.size:
                    raise ValueError("成品尺寸错误")
                check.verify()
            files[name] = relative
        output = pending.with_name(pending.name[1:])
        if output.exists():
            raise ValueError("成品目录已存在")
        pending.rename(output)
        return {"directory": str(output), "mapping": files}
    except BaseException:
        shutil.rmtree(pending, ignore_errors=True)
        raise
