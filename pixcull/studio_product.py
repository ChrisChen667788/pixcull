"""Session-bound product proofs. Measurements never classify a photograph as approved."""

from __future__ import annotations

import base64
import io

import cv2
import numpy as np
from PIL import Image, ImageCms

from pixcull.io.formats import RAW_EXTS
from pixcull.studio_edit import _adjust, _decode, _eight, _geometry, _placed, develop, validate
from pixcull.studio_field import _signature
from pixcull.studio_inspect import border
from pixcull.studio_proof import digest, token
from pixcull.studio_shots import PREFIX, line


def _input_profile(path):
    if path.suffix.lower() in RAW_EXTS:
        return "RAW 显影预览", False
    with Image.open(path) as im:
        blob = im.info.get("icc_profile")
        if not blob:
            return "无 ICC", False
        try:
            profile = ImageCms.ImageCmsProfile(io.BytesIO(blob))
            name = ImageCms.getProfileName(profile).strip()
        except (OSError, ImageCms.PyCMSError, ValueError) as exc:
            raise ValueError("无法读取输入色彩配置") from exc
        # A product proof uses a tagged sRGB source only. Other profiles remain
        # available for visual inspection, not quantitative comparison.
        srgb = name.lower().startswith("srgb") and profile.profile.xcolor_space.strip() == "RGB"
        return ("sRGB → sRGB" if srgb else "其他 ICC → sRGB"), srgb


def _sample(rgb, point, radius, reliable):
    h, w = rgb.shape[:2]
    if (
        not isinstance(point, list)
        or len(point) != 2
        or not all(type(v) in (int, float) and 0 <= v <= 1 for v in point)
    ):
        raise ValueError("请在画面中选择取样中心")
    px, py = round(point[0] * w), round(point[1] * h)
    d = max(1, round(radius * min(w, h)))
    a, b, c, e = max(0, px - d), max(0, py - d), min(w, px + d), min(h, py + d)
    patch = rgb[b:e, a:c]
    if min(patch.shape[:2]) < 4:
        raise ValueError("取样区不足 4 像素，请扩大取样或离开边缘")
    flags = []
    if patch.min() <= 257 or patch.max() >= 65535 - 257:
        flags.append("通道接近截断")
    if not reliable:
        flags.append("配置或材料不适合定量比较")
    if np.ptp(patch.astype(np.float32), axis=(0, 1)).max() > 257 * 95:
        flags.append("区域反差过大，请避开反光或边缘")
    lab = None
    if not flags:
        lab = cv2.cvtColor(patch.astype(np.float32) / 65535, cv2.COLOR_RGB2LAB)
    return {
        "rect": [a / w, b / h, c / w, e / h],
        "rgb": np.round(patch.mean(axis=(0, 1)) / 257, 1).tolist(),
        "flags": flags,
        "pixels": int(patch.shape[0] * patch.shape[1]),
    }, lab


def _product_edges(rgb, material):
    """Withhold estimates if the silhouette depends on faint contrast."""
    edge = border(rgb)
    reason = None
    if material != "matte":
        reason = "反光或透明材质，人工核对边缘"
    elif not edge["box"]:
        reason = "白底或主体不明确，人工核对边缘"
    else:
        # Test how much of the putative subject is lost or added by a
        # stricter/looser cutoff. A grey shadow and a white package with
        # dark lettering can both produce a confident-looking false box.
        darkest = rgb.min(axis=2)
        core = int(np.count_nonzero(darkest < 164))
        relaxed = int(np.count_nonzero(darkest < 236))
        if (
            max(edge["corners"]) - min(edge["corners"]) > 14
            or relaxed == 0
            or core < 0.72 * relaxed
        ):
            reason = "浅色主体、阴影或背景亮度不稳，人工核对边缘"
    if reason:
        return {"box": None, "corners": edge["corners"], "reason": reason}
    return edge


def _measure(i, path, recipe, item, request, k):
    original = _signature(path.stat())
    profile, ok = _input_profile(path)
    pixels = develop(path, recipe, 960)
    sample, lab = _sample(
        pixels, request["points"][k], request["radius"], ok and request["material"] == "matte"
    )
    picture = _eight(pixels)
    stream = io.BytesIO()
    picture.save(stream, "PNG")
    threshold = _product_edges(np.asarray(picture), request["material"])
    source_key = digest(path)
    result = {
        "index": i,
        "angle": item["fields"][3],
        "channel": item["fields"][4],
        "profile": profile,
        "previewSize": list(picture.size),
        "sample": sample,
        "edge": threshold,
        "image": base64.b64encode(stream.getvalue()).decode("ascii"),
        "version": token(request["id"], request["revision"], i, source_key, recipe, item["raw"]),
    }
    if _signature(path.stat()) != original:
        raise ValueError("原片正在改变，请重新读取")
    # A portable reference is a recipe for a fresh measurement, never an approval.
    # Reuse the file digest. Moving a project or changing the order need not
    # invalidate the reference when the subject and rendering are unchanged.
    if not k:
        result["restoreKey"] = token(
            "pixcull.reference.v1",
            source_key,
            recipe,
            item["fields"],
            request["light"],
            request["target"],
            request["material"],
            request["radius"],
            request["points"][0],
            profile,
            sample,
            result["previewSize"],
        )
    return result, lab


def detail(path, recipe, point):
    """Return a patch and its exact target on the EXIF-oriented decoded source."""
    recipe = validate(recipe)
    trace = {}
    rgb = _geometry(_decode(path), recipe, 2**31 - 1, trace=trace)
    h, w = rgb.shape[:2]
    px = min(w - 1, int(point[0] * w))
    py = min(h - 1, int(point[1] * h))
    left = max(0, min(w - 192, px - 96))
    top = max(0, min(h - 192, py - 96))
    # Global per-pixel controls do not need the rest of a potentially huge frame.
    # Keep full context for sharpening and masks that sample their neighbours.
    params = _placed(recipe, trace["source"][::-1])
    region = np.s_[top : top + 192, left : left + 192]
    if params.get("sharpness") or params.get("masks"):
        patch = _adjust(rgb, params)[region]
    else:
        patch = _adjust(rgb[region].copy(), params)
    stream = io.BytesIO()
    _eight(patch).save(stream, "PNG")

    # Reverse crop, straightening, mirror and finally the quarter turns.
    ox, oy = trace["offset"]
    height, width = trace["source"]
    turns = recipe.get("rotate", 0)

    def source_at(u, v):
        x, y = u + ox, v + oy
        if trace["inverse"] is not None:
            x, y = trace["inverse"] @ [x, y, 1]
        if recipe.get("mirror"):
            x = (height if turns % 2 else width) - 1 - x
        sx, sy = ((x, y), (y, height - 1 - x), (width - 1 - x, height - 1 - y), (width - 1 - y, x))[
            turns
        ]
        return float(sx), float(sy)

    sx, sy = source_at(px, py)
    # Local patch pixel centres to EXIF-oriented source pixel centres.
    origin = source_at(left, top)
    axes = [origin] + [
        [n - o for n, o in zip(source_at(u, v), origin, strict=True)]
        for u, v in ((left + 1, top), (left, top + 1))
    ]
    return {
        "axes": axes,
        "image": base64.b64encode(stream.getvalue()).decode("ascii"),
        "size": [patch.shape[1], patch.shape[0]],
        "mark": [px - left, py - top],
        "edited": [px, py, w, h],
        "source": [round(float(sx), 3), round(float(sy), 3), width, height],
    }


def compare(proofs, request):
    if (
        request.get("light") not in ("day", "flash", "continuous", "mixed")
        or request.get("material") not in ("matte", "glass", "gloss")
        or request.get("target") not in ("grey", "chart", "surface")
        or type(request.get("radius")) not in (float, int)
        or request["radius"] not in (0.04, 0.08, 0.16)
        or not isinstance(request.get("points"), list)
        or len(request["points"]) != 2
    ):
        raise ValueError("请核对两幅画面的取样条件")
    if "detail" in request and (request["detail"] is not True or "stamp" not in request):
        raise ValueError("请先完成当前角度的对照")
    lines = request.get("lines")
    if (
        not isinstance(lines, list)
        or len(lines) != 2
        or not all(isinstance(v, str) and v.startswith(PREFIX) for v in lines)
    ):
        raise ValueError("请选择两个商品视角")
    items = [line(v) for v in lines]
    if (
        any(item["kind"] != "product" or item["state"] != "必拍" for item in items)
        or items[0]["fields"][:3] != items[1]["fields"][:3]
        or items[0]["fields"][3] == items[1]["fields"][3]
    ):
        raise ValueError("请使用相同 SKU、色号和规格的两个视角")
    if "restoreKey" in request and (
        not isinstance(request["restoreKey"], str)
        or len(request["restoreKey"]) != 64
        or any(key in request for key in ("stamp", "reference", "detail"))
    ):
        raise ValueError("请解除原参考后重新核对参考卡")
    images, labs = [], []
    for k, (i, path, recipe) in enumerate(proofs):
        data, lab = _measure(i, path, recipe, items[k], request, k)
        if k == 0:
            restore_key = data.pop("restoreKey")
            if "restoreKey" in request and request["restoreKey"] != restore_key:
                raise ValueError("参考卡与原片、商品行、调色或取样条件不一致，未固定")
        images.append(data)
        labs.append(lab)
    key = token(
        [r["version"] for r in images],
        request["light"],
        request["material"],
        request["target"],
        request["radius"],
        request["points"],
    )
    if "stamp" in request and request["stamp"] != key:
        raise ValueError("参考、样本或条件已变更，请重新对照")
    reference = token(
        images[0]["version"],
        request["light"],
        request["material"],
        request["target"],
        request["radius"],
        request["points"][0],
    )
    if "reference" in request and request["reference"] != reference:
        raise ValueError("已固定的参考发生变化，请解除固定并重新核对")
    comparison = {
        "stamp": key,
        "reference": reference,
        "restoreKey": restore_key,
        "rows": images,
        "difference": None,
    }
    if all(lab is not None for lab in labs) and request["light"] != "mixed":
        first, second = labs
        ref = first.mean(axis=(0, 1))
        # This is a chart of local change from a reference swatch, not a
        # correspondence map between different views or an instrument reading.
        tiles = cv2.resize(second, (4, 4), interpolation=cv2.INTER_AREA)
        comparison["difference"] = {
            "mean": round(float(np.linalg.norm(ref - second.mean(axis=(0, 1)))), 1),
            "cells": np.round(np.linalg.norm(tiles - ref, axis=2), 1).tolist(),
        }
    if request.get("detail"):
        comparison["details"] = [
            detail(path, recipe, request["points"][k]) for k, (_, path, recipe) in enumerate(proofs)
        ]
    return comparison


def check_marks(req):
    """Recheck a small selection of inspected original versions without rendering again."""
    import time

    from pixcull import studio, studio_night
    from pixcull.studio_resources import budget
    from pixcull.studio_shots import _snapshot

    p = studio._project(req["id"])
    state, items = _snapshot(p, req)
    proofs = req.get("proofs")
    if not isinstance(proofs, list) or not 1 <= len(proofs) <= 24:
        raise ValueError("请核对 1–24 条商品记录")
    forbidden = set((state.get("brief") or {}).get("forbidden", []))
    checked = {}
    versions = set()
    identity = None
    for proof in proofs:
        if not isinstance(proof, dict):
            raise ValueError("记录格式无效")
        i = proof.get("index")
        raw = proof.get("line")
        if type(i) is not int or not 0 <= i < len(items) or i in forbidden:
            raise ValueError("照片已受限或不在当前项目中")
        studio_night.guard(state, [i])
        if not isinstance(raw, str) or not raw.startswith(PREFIX):
            raise ValueError("请核对目标商品行")
        row = line(raw)
        group = row["fields"][:3]
        if (
            row["kind"] != "product"
            or row["state"] != "必拍"
            or "—" in group
            or (identity is not None and identity != group)
        ):
            raise ValueError("请分开核对不同货号、色号和规格")
        identity = group
        if i not in checked:
            with budget.slot(p, large=True, deadline=time.monotonic() + 12):
                path = studio._source(p, state, items[i])
                meta = path.stat()
                if meta.st_size > 16 * 1024 * 1024 and budget.suspend_analysis(p):
                    raise ValueError("设备负载较高，已在读取大文件前停止，请稍后再核对")
                checked[i] = (_signature(meta), digest(path))
        expected = token(
            req["id"],
            state["revision"],
            i,
            checked[i][1],
            state.get("edits", {}).get(str(i), {}),
            raw,
        )
        if proof.get("version") != expected or expected in versions:
            raise ValueError(f"第 {i + 1} 帧版本不符或重复，请重新核对")
        versions.add(expected)
    state, items = _snapshot(p, req)
    if any(
        _signature(studio._source(p, state, items[i]).stat()) != v[0] for i, v in checked.items()
    ):
        raise ValueError("原片已发生变化，请重新核对")
    return {"verified": len(checked), "versions": sorted(versions)}
