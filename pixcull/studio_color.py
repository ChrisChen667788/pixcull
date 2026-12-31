"""Read-only ICC and session reference proofs for Studio. Never assume untagged RGB."""

from __future__ import annotations

import base64
import hashlib
import io
import math
import threading
from pathlib import Path

import numpy as np
from PIL import Image, ImageCms, ImageOps

from pixcull.io.formats import RAW_EXTS

_P3 = Path("/System/Library/ColorSync/Profiles/Display P3.icc")


def _destination(target):
    if target == "srgb":
        return ImageCms.createProfile("sRGB")
    if target == "p3" and _P3.is_file():
        return ImageCms.getOpenProfile(str(_P3))
    raise ValueError("未找到所选目标的 ICC 配置，请改用 sRGB")


def _profile(blob):
    if not blob:
        return {"state": "unknown", "name": None}, None
    if not isinstance(blob, bytes) or len(blob) > 4 * 1024**2:
        return {"state": "invalid", "name": None}, None
    try:
        profile = ImageCms.ImageCmsProfile(io.BytesIO(blob))
        name = ImageCms.getProfileDescription(profile).strip()
        if not name.isprintable():
            name = ""
        return {
            "state": "embedded",
            "name": name[:100] or "ICC",
            "sha256": hashlib.sha256(blob).hexdigest(),
        }, profile
    except (TypeError, ValueError, OSError, ImageCms.PyCMSError):
        return {"state": "invalid", "name": None}, None


def _raw_profiles(path):
    """Keep capture/current ICC separately. Do not inherit an RGB preview's ICC."""
    import tifffile

    unknown = {"state": "unknown", "name": None, "source": "raw", "profiles": []}
    if path.suffix.lower() == ".cr3":
        from pixcull.studio_field import canon_tags

        try:
            primary, _ = canon_tags(path)
            if 34675 not in primary:
                return unknown | {"reason": "absent"}
            tag, _ = _profile(primary.get(34675))
            record = tag | {"kind": "container", "tag": 34675, "directory": "CMT1"}
            return (
                unknown | tag | {"source": "rawMetadata", "reason": "rawOnly", "profiles": [record]}
            )
        except (OSError, ValueError, TypeError, IndexError, KeyError, SyntaxError):
            return unknown | {"reason": "container"}
    with path.open("rb") as stream:
        if stream.read(4) not in (b"II*\0", b"MM\0*", b"II+\0", b"MM\0+"):
            return unknown | {"reason": "container"}
    records = []
    omitted = False

    def read(page, directory, *, root=False):
        nonlocal omitted
        reduced = int(page.subfiletype) & 1
        sensor = int(page.photometric) in (32803, 34892)
        for code, kind in ((50833, "current"), (50831, "capture"), (34675, "sensor")):
            tag = page.tags.get(code)
            if tag is None:
                continue
            # Standard TIFF ICC on a rendered preview describes only that preview.
            if (kind == "sensor" and (reduced or not sensor)) or (
                not root and (reduced or not sensor)
            ):
                omitted = True
                continue
            if not 0 < tag.valuebytecount <= 4 * 1024**2:
                record = {"state": "invalid", "name": None}
            else:
                blob = tag.value
                if isinstance(blob, tuple) and tag.dtype == 1:
                    blob = bytes(blob)
                record, _ = _profile(blob)
            records.append(record | {"kind": kind, "directory": directory, "tag": code})

    try:
        with tifffile.TiffFile(path) as file:
            primary = file.pages[0]
            read(primary, "IFD0", root=True)
            if primary.subifds:
                if len(primary.subifds) > 16:
                    return unknown | {"reason": "structure"}
                for i, sub in enumerate(primary.pages):
                    read(sub, f"SubIFD {i + 1}")
    except (OSError, ValueError, OverflowError, TypeError, IndexError, KeyError, AttributeError):
        return unknown | {"reason": "structure"}
    if not records:
        return unknown | {"reason": "previewOnly" if omitted else "absent"}
    # Ranking only chooses the on-screen headline, never an input transform.
    priority = {"current": 0, "capture": 1, "sensor": 2}
    headline = min(records, key=lambda r: priority[r["kind"]])
    peers = [r for r in records if r["kind"] == headline["kind"]]
    conflict = len({(r["state"], r.get("sha256")) for r in peers}) > 1
    return {
        **({} if conflict else headline),
        "source": "rawMetadata",
        "profiles": records,
        "state": "unknown" if conflict else headline["state"],
        "name": None if conflict else headline["name"],
        "reason": "conflict" if conflict else "rawOnly",
    }


def _target(name):
    dest = _destination(name)
    device = ImageCms.ImageCmsProfile(dest) if name == "srgb" else dest
    return device, {
        "id": name,
        "name": ImageCms.getProfileDescription(device).strip()[:96],
        "source": "builtin" if name == "srgb" else "system",
        "key": "lcms-srgb" if name == "srgb" else hashlib.sha256(device.tobytes()).hexdigest(),
        "intent": "relative",
        "calibrated": False,
    }


def _converters(profile, dest):
    screen = ImageCms.createProfile("sRGB")

    def convert(a, b):
        return ImageCms.buildTransformFromOpenProfiles(a, b, "RGB", "RGB", renderingIntent=1)

    # Compare the proof with and without LittleCMS's alarm. A constant grey pixel
    # alone cannot identify a warning. Pillow 10 also accepts numeric flags.
    def proof(flags):
        return ImageCms.buildProofTransformFromOpenProfiles(
            profile,
            screen,
            dest,
            "RGB",
            "RGB",
            renderingIntent=1,
            proofRenderingIntent=1,
            flags=flags,
        )

    return (
        convert(profile, screen),
        convert(profile, dest),
        convert(dest, profile),
        proof(0x4000),
        proof(0x4000 | 0x1000),
    )


# Only immutable transform inputs enter the shared cache. Do not retain photos,
# pixel buffers, paths or sample choices. A LittleCMS transform can own mutable
# internal state, so serialize calls on each shared instance.
_PROOFS = {}
_PROOF_LOCK = threading.Lock()


def _compiled(profile, dest, key, share):
    if not share:
        return threading.Lock(), _converters(profile, dest)
    with _PROOF_LOCK:
        existing = _PROOFS.pop(key, None)
        if existing is None:
            existing = threading.Lock(), _converters(profile, dest)
            if len(_PROOFS) >= 2:
                _PROOFS.pop(next(iter(_PROOFS)))
        _PROOFS[key] = existing
        return existing


def _png(rgb):
    with Image.fromarray(rgb) as image, io.BytesIO() as stream:
        image.save(stream, format="PNG", compress_level=2)
        return base64.b64encode(stream.getvalue()).decode("ascii")


def _box(mask):
    ys, xs = np.nonzero(mask)
    if not len(xs):
        return None
    h, w = mask.shape
    return [
        float(xs.min() / w),
        float(ys.min() / h),
        float((xs.max() + 1) / w),
        float((ys.max() + 1) / h),
    ]


def _sample(rgb, spec):
    point = spec["point"]
    h, w = rgb.shape[:2]
    x, y = round((w - 1) * point[0]), round((h - 1) * point[1])
    r = max(2, round(min(h, w) * spec.get("width", 7) / 200))
    if x - r < 0 or y - r < 0 or x + r >= w or y + r >= h:
        return None, "edge"
    patch = rgb[y - r : y + r + 1, x - r : x + r + 1]
    if np.mean(np.any((patch <= 2) | (patch >= 253), axis=2)) > 0.02:
        return None, "clip"
    median = np.median(patch, axis=(0, 1)).astype(int)
    return {
        "rgb": median.tolist(),
        "rect": [(x - r) / w, (y - r) / h, (x + r + 1) / w, (y + r + 1) / h],
        "size": 2 * r + 1,
        "spread": int(
            np.max(np.percentile(patch, 90, axis=(0, 1)) - np.percentile(patch, 10, axis=(0, 1)))
        ),
    }, None


def _check(path, dest, spec, render, transforms):
    raw = path.suffix.lower() in RAW_EXTS
    info = {
        "role": "raw" if raw else spec["role"],
        "risk": None,
        "gamut": None,
        "sample": None,
        "roleSource": "format" if raw else "selection",
    }
    if raw:
        return info | _raw_profiles(path)
    with Image.open(path) as im:
        tag, profile = _profile(im.info.get("icc_profile"))
        info.update(tag, source="file", container=im.format)
        if not profile:
            return info | {"reason": "absent" if tag["state"] == "unknown" else "invalid"}
        if im.mode != "RGB" or profile.profile.xcolor_space.strip() != "RGB":
            return info | {"state": "incompatible", "reason": "mode"}
        if im.width * im.height > 85_000_000:
            return info | {"reason": "dimensions"}
        im.draft("RGB", (640, 640))
        im.thumbnail((640, 640))
        with ImageOps.exif_transpose(im) as preview:
            try:
                local, device_key = transforms
                key = (tag["sha256"], device_key)
                if key not in local:
                    if len(local) >= 4:
                        local.pop(next(iter(local)))
                    share = bool(device_key) and len(im.info["icc_profile"]) <= 64 * 1024
                    local[key] = _compiled(profile, dest, key, share)
                lock, (screen, forward, back, simulate, alarm) = local[key]
                with lock:
                    rgb = np.asarray(ImageCms.applyTransform(preview, screen))
                    converted = ImageCms.applyTransform(preview, forward)
                    back_rgb = np.asarray(ImageCms.applyTransform(converted, back))
                    sim = np.asarray(ImageCms.applyTransform(preview, simulate))
                    flagged = np.asarray(ImageCms.applyTransform(preview, alarm))
            except (ValueError, OSError, ImageCms.PyCMSError):
                return info | {"state": "incompatible", "reason": "transform"}
            risk = np.max(np.abs(np.asarray(preview, dtype=np.int16) - back_rgb), axis=2) > 5
            gamut = np.any(flagged != sim, axis=2)
            info.update(
                risk=round(float(risk.mean()) * 100, 2),
                gamut=round(float(gamut.mean()) * 100, 2),
                bounds=_box(gamut),
                gamutPixels=int(gamut.sum()),
                previewSize=list(preview.size),
            )
            info["sample"], info["sampleIssue"] = _sample(rgb, spec)
            if render:
                # Preserve the existing layer API. Do not allocate or encode an
                # extra canvas for a proof that has no visible differences.
                original = _png(rgb)
                info.update(screen=original, overlay=original, drift=original)
                info["simulation"] = original if np.array_equal(rgb, sim) else _png(sim)
                if info["gamutPixels"]:
                    mask = rgb.copy()
                    mask[gamut] = [255, 52, 143]
                    info["overlay"] = _png(mask)
                if risk.any():
                    drift = rgb.copy()
                    drift[risk] = [255, 187, 40]
                    info["drift"] = _png(drift)
    return info


def _valid(spec):
    if not isinstance(spec, dict):
        return False
    point = spec.get("point")
    return (
        spec.get("role") in ("source", "proxy", "output")
        and spec.get("use") in ("check", "grey", "face", "intent")
        and type(spec.get("camera")) is int
        and 0 <= spec["camera"] <= 8
        and type(spec.get("segment")) is int
        and 1 <= spec["segment"] <= 24
        and type(spec.get("covered")) is int
        and 0 <= spec["covered"] <= 100
        and type(spec.get("subject")) is int
        and 0 <= spec["subject"] <= 12
        and spec.get("area", "manual") in ("manual", "left", "right", "forehead")
        and type(spec.get("width", 7)) is int
        and spec.get("width", 7) in (3, 7, 12)
        and type(spec.get("mask", 0)) is int
        and 0 <= spec.get("mask", 0) < 512
        and isinstance(point, list)
        and len(point) == 2
        and all(type(x) in (int, float) and math.isfinite(x) and 0 <= x <= 1 for x in point)
    )


def _usable(row):
    if row["coverage"] > 0:
        return "covered"
    if not row["sample"]:
        return row.get("sampleIssue") or "unavailable"
    return None


def _grey_issue(row):
    issue = _usable(row)
    if issue:
        return issue
    rgb = row["sample"]["rgb"]
    if min(rgb) < 25 or max(rgb) > 232:
        return "range"
    if max(rgb) - min(rgb) > 65 or row["sample"]["spread"] > 32:
        return "uneven"
    return None


def _grey_values(row):
    # Ratios are relative to green in linear display RGB, not sensor multipliers.
    linear = ((np.array(row["sample"]["rgb"]) / 255 + 0.055) / 1.055) ** 2.4
    return {
        "frame": row["i"],
        "rgb": row["sample"]["rgb"],
        "relative": (linear[1] / linear).round(3).tolist(),
    }


def _face(row, previous):
    spec = row["spec"]
    if not spec["subject"]:
        return "subject"
    if problem := _usable(row):
        return problem
    if not previous or previous["spec"]["use"] != "face":
        return "prior"
    other = previous["spec"]
    if other["segment"] != spec["segment"]:
        return "scene"
    if other["subject"] != spec["subject"]:
        return "person"
    if other["area"] != spec["area"] or other["width"] != spec["width"]:
        return "region"
    if _usable(previous):
        return "priorBlocked"
    a, b = row["sample"], previous["sample"]
    diff = [x - y for x, y in zip(a["rgb"], b["rgb"], strict=True)]
    row["faceDelta"] = {"from": previous["i"], "rgb": diff, "flag": max(map(abs, diff)) >= 20}
    row["facePair"] = {
        "previous": b,
        "current": a,
        "differentBody": bool(
            other["camera"] and spec["camera"] and other["camera"] != spec["camera"]
        ),
    }
    return None


def _references(rows):
    grey = {}
    previous = None
    for row in rows:
        spec = row["spec"]
        camera = spec["camera"]
        row.update(reference=None, faceDelta=None)
        if (previous and previous["spec"]["segment"] != spec["segment"]) or spec["use"] == "intent":
            grey.clear()
        if spec["use"] == "intent":
            previous = None
            continue
        if spec["use"] == "grey":
            grey.pop(camera, None)
            issue = _grey_issue(row) if camera else "body"
            if issue:
                row["greyIssue"] = issue
            else:
                grey[camera] = _grey_values(row)
        if camera in grey:
            row["grey"] = grey[camera]
            row["reference"] = grey[camera]["frame"]
        if spec["use"] == "face":
            row["faceIssue"] = _face(row, previous)
        previous = row


def _series(records, gap):
    bodies = {}
    previous = None
    segment = 0
    for i, meta in records:
        camera = meta.get("camera")
        if camera and camera not in bodies and len(bodies) < 8:
            bodies[camera] = len(bodies) + 1
        code = bodies.get(camera, 0)
        utc = meta.get("utc")
        when = meta.get("local") if utc is None else utc
        kind = "local" if utc is None else "utc"
        reason = None
        if not code:
            reason = "limit" if camera else "noBody"
        elif when is None:
            reason = "noTime"
        elif previous is None:
            reason = "start"
        else:
            prev_kind, prev_clock = previous
            if kind != prev_kind:
                reason = "zone"
            elif when < prev_clock:
                reason = "reverse"
            elif when - prev_clock > gap * 60:
                reason = "gap"
        if reason:
            segment += 1
        yield {
            "i": i,
            "camera": code,
            "segment": segment,
            "clock": kind if when is not None else None,
            "reason": reason,
        }
        previous = (kind, when) if when is not None and code else None


def suggest(req, ids, source, guard):
    from pixcull.studio_field import capture_info

    gap = req.get("minutes")
    if type(gap) is not int or not 1 <= gap <= 180 or sorted(ids) != list(ids):
        raise ValueError("按图库顺序选择照片，分段间隔应为 1 至 180 分钟")
    records = []
    for i in ids:
        with guard():
            path = source(i)
            try:
                # A RAW thumbnail can have another camera or date. Do not use its EXIF.
                meta = capture_info(path)
            except (OSError, ValueError, TypeError, KeyError, SyntaxError):
                meta = {}
            records.append((i, meta))
    return {"groups": list(_series(records, gap)), "minutes": gap}


def _spec(row):
    return {
        k: row[k] for k in ("role", "camera", "segment", "point", "use", "subject", "covered")
    } | {
        "mask": row.get("mask", 0),
        "area": row.get("area", "manual"),
        "width": row.get("width", 7),
    }


def inspect(req, ids, source, *, guard=None):
    from contextlib import nullcontext

    from pixcull.studio_proof import token

    specs = req.get("samples")
    frame = req.get("frame")
    if (
        type(frame) is not int
        or frame not in ids
        or not isinstance(specs, list)
        or len(specs) != len(ids)
        or sorted(ids) != list(ids)
        or not all(_valid(s) for s in specs)
    ):
        raise ValueError("请检查图库顺序、取样位置、机位和拍摄段")
    dest, device = _target(req.get("target"))
    action = req.get("action")
    binding = token("pixcull.color.v2", ids, device, [_spec(s) for s in specs])
    if action in ("colorView", "colorVerify"):
        if binding != req.get("binding") or not req.get("stamp"):
            raise ValueError("取样或目标设备已变化，请重新检查选区")
        if action == "colorVerify":
            return {"binding": binding}
    rows = []
    transforms = ({}, device["key"] if req.get("shareLayers") is True else None)
    for i, s in zip(ids, specs, strict=True):
        if action == "colorView" and i != frame:
            continue
        spec = _spec(s)
        with (guard or nullcontext)():
            info = _check(source(i), dest, spec, i == frame, transforms)
        if req.get("shareLayers") is True and "screen" in info:
            same = [k for k in ("simulation", "overlay", "drift") if info[k] is info["screen"]]
            if same:
                info["sameAsScreen"] = same
                for k in same:
                    del info[k]
        coverage = max(spec["covered"], round(100 * spec["mask"].bit_count() / 9, 1))
        rows.append({"i": i, "spec": spec, "coverage": coverage, **info})
    if action != "colorView":
        _references(rows)
    return {"rows": rows, "target": req["target"], "device": device, "binding": binding}


def soft_proof(req, ids, source):
    """Render two sRGB previews locally. Never write printer data to a project."""
    encoded = req.get("paper")
    if len(ids) != 1 or not isinstance(encoded, str) or not 0 < len(encoded) <= 5592408:
        raise ValueError("请为当前照片选择 4 MiB 以内的打印 ICC 配置")
    try:
        blob = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError) as exc:
        raise ValueError("打印配置无法读取") from exc
    tag, paper = _profile(blob)
    if not paper or paper.profile.device_class != "prtr":
        raise ValueError("请选择打印输出设备的 ICC 配置，显示器配置不能用于相纸模拟")
    path = source(ids[0])
    if path.suffix.lower() in RAW_EXTS:
        raise ValueError("请先选择带嵌入 ICC 的已显影成品")
    with Image.open(path) as original:
        _, profile = _profile(original.info.get("icc_profile"))
        if (
            not profile
            or original.mode != "RGB"
            or profile.profile.xcolor_space.strip() != "RGB"
            or original.width * original.height > 85_000_000
        ):
            raise ValueError("请使用嵌入有效 RGB 配置的照片，无法生成打印校样")
        original.draft("RGB", (880, 880))
        original.thumbnail((880, 880))
        preview = ImageOps.exif_transpose(original)
        try:
            screen = ImageCms.createProfile("sRGB")
            web = ImageCms.profileToProfile(
                preview, profile, screen, outputMode="RGB", renderingIntent=1
            )
            transform = ImageCms.buildProofTransformFromOpenProfiles(
                profile, screen, paper, "RGB", "RGB", renderingIntent=1, proofRenderingIntent=3
            )
            print_view = ImageCms.applyTransform(preview, transform)
        except (ImageCms.PyCMSError, ValueError, OSError) as exc:
            raise ValueError("无法模拟此打印配置，请核对纸张、墨水与设备") from exc

        def png(image):
            with io.BytesIO() as stream:
                image.save(
                    stream,
                    format="PNG",
                    icc_profile=ImageCms.ImageCmsProfile(screen).tobytes(),
                    exif=b"",
                )
                return base64.b64encode(stream.getvalue()).decode("ascii")

        return {"web": png(web), "print": png(print_view), "paper": tag, "size": list(web.size)}
