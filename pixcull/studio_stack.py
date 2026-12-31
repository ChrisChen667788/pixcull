"""Project-local focus layers and registered, read-only return inspection."""

import base64
import io
import json
import os
import tempfile
import threading
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from pixcull import studio_edit, studio_inspect, studio_night
from pixcull.studio_proof import digest, token

_GATE = threading.Lock()


def _sequence(req):
    from pixcull import studio

    p = studio._project(req["id"])
    state = studio._load(p / "state.json")
    if req["action"] == "stackExport":
        studio._check_media_guard(state)
    items = studio._load(p / "inventory.json")
    if (
        type(req.get("revision")) is not int
        or state["revision"] != req["revision"]
        or state["task"] is not None
        or req.get("itemOrder") != studio._item_order(items)
    ):
        raise ValueError("项目已变化，请重新分析")
    ids = studio._indices(req, len(items))
    if (
        len(ids) > 24
        or ids != req["indices"]
        or type(req.get("frame")) is not int
        or req["frame"] not in ids
    ):
        raise ValueError("请在当前序列选择一帧")
    files = {i: studio._source(p, state, items[i]) for i in ids}
    from pixcull.studio_field import _signature

    signatures = [(i, _signature(path.stat())) for i, path in files.items()]
    import hashlib

    stamp = hashlib.sha256(repr((p.name, state["revision"], signatures)).encode()).hexdigest()
    if req.get("stamp") != stamp:
        raise ValueError("照片或顺序已变化，请重新分析")
    return p, state, files


def _write(root, files, order, key, reference, depth, before_render):
    # Produce unedited renders. Do not copy original metadata into the handoff.
    for i in order:
        path = files[i]
        if path.suffix.lower() in (".tiff", ".tif", ".png"):
            with Image.open(path) as im:
                if im.getexif().get(274, 1) != 1 or "A" in im.getbands():
                    raise ValueError("请先将透明或方向未统一的源层转为正向 RGB 图像")
    records = [(f"layer-{n:02}" + files[i].suffix, files[i], {}) for n, i in enumerate(order, 1)]
    result = studio_edit.export(
        root, records, "TIFF16", 65535, {"space": "sRGB", "location": "strip"},
        before_render=before_render,
    )
    folder = Path(result["directory"])
    receipt = studio_edit.receipt_path(folder)
    proof = json.loads(receipt.read_bytes())
    layers = []
    for (name, _, _), i in zip(records, order, strict=True):
        record = proof[name]
        if digest(folder / record["output"]) != record["digest"]:
            raise ValueError("图层回读不一致")
        layers.append({"i": i, **{k: record[k] for k in ("source", "output", "size", "digest")}})
    folder.rename(root / "layers")
    (root / "returns").mkdir()
    receipt.unlink()
    doc = {
        "schema": "pixcull.focus-layers.v1",
        "group": key,
        "reference": reference,
        "depthOrder": depth,
        "space": "sRGB",
        "bits": 16,
        "layers": layers,
    }
    with (root / "composition.json").open("x", encoding="utf-8") as handle:
        json.dump(doc, handle)
        handle.flush()
        os.fsync(handle.fileno())
    return doc


def _verify(root, files, order, key, receipt):
    path = root / "composition.json"
    directory = root / "layers"
    if (
        path.resolve() != path
        or directory.resolve() != directory
        or receipt.resolve() != receipt
        or not path.is_file()
        or not receipt.is_file()
        or not directory.is_dir()
    ):
        raise ValueError("未找到本组完整图层与清单，请核对分段和顺序")
    data = path.read_bytes()
    if token(data.hex()) != receipt.read_text(encoding="ascii"):
        raise ValueError("合成清单已变化，拒绝关联")
    doc = json.loads(data)
    if (
        doc["group"] != key
        or type(doc.get("reference")) is not int
        or doc["reference"] not in order
        or order != [r["i"] for r in doc["layers"]]
    ):
        raise ValueError("图层不属于当前序列")
    if {p.name for p in directory.iterdir()} != {r["output"] for r in doc["layers"]}:
        raise ValueError("图层数量或名称不符")
    for n, row in enumerate(doc["layers"], 1):
        target = directory / f"layer-{n:02}.tif"
        if (
            target.resolve() != target
            or not target.is_file()
            or target.name != row["output"]
            or digest(target) != row["digest"]
            or digest(files[row["i"]]) != row["source"]
        ):
            raise ValueError("图层或原片已变化，请重新复核")
    return doc


def _crop(rgb, point, side):
    h, w = rgb.shape[:2]
    x, y = [round(v * (s - 1)) for v, s in zip(point, (w, h), strict=True)]
    d = side // 2
    box = (max(0, x - d), max(0, y - d), min(w, x + d), min(h, y + d))
    stream = io.BytesIO()
    a, b, c, e = box
    Image.fromarray(rgb[b:e, a:c]).save(stream, format="PNG")
    return {
        "preview": base64.b64encode(stream.getvalue()).decode(),
        "box": list(box),
        "pixel": [x, y],
        "size": [w, h],
    }


def _compare(root, doc, sequence, req):
    matches = [
        root / name
        for name in ("result.tif", "result.tiff", "result.jpg", "result.png")
        if (root / name).exists() or (root / name).is_symlink()
    ]
    if "selectedReturn" in req:
        from pixcull.studio_returns import selected

        matches = [selected(root, req["selectedReturn"])]
    if len(matches) != 1 or matches[0].resolve() != matches[0] or not matches[0].is_file():
        raise ValueError(
            "请在本组目录中仅放一张 result.tif、result.tiff、result.png 或 result.jpg，不接受链接"
        )
    result = matches[0]
    frame = req["frame"]
    layer = next(r for r in doc["layers"] if r["i"] == frame)
    origin = root / "layers" / layer["output"]
    row = next(r for r in sequence["rows"] if r["i"] == frame)
    probe = row.get("focusProbe", row)
    anchor = req.get("anchor", "point")
    anchors = {
        f"{x}-{y}": [x / 100, y / 100] for x in (5, 50, 95) for y in (5, 50, 95)
    }
    if not isinstance(anchor, str) or anchor not in ("point", *anchors):
        raise ValueError("请在九个边界与中心位置或当前观察点中选择")
    if not row["mapping"] or (anchor == "point" and not probe.get("sample")):
        raise ValueError("此层与观察点未对齐，请改选源层或重新指定参考帧")
    side = req.get("cropSide")
    if type(side) is not int or side not in (128, 256, 512):
        raise ValueError("请选择有效的查看范围")
    fingerprint = digest(result)
    if "selectedReturn" in req and fingerprint != req["selectedReturn"]["digest"]:
        raise ValueError("回流内容已变，请重新检查")
    with Image.open(result) as im:
        if (
            im.getexif().get(274, 1) != 1
            or im.mode != "RGB"
            or im.format not in ("TIFF", "JPEG", "PNG")
            or getattr(im, "n_frames", 1) != 1
        ):
            raise ValueError("请提供正向单页 RGB 成品")

    def decode(path):
        rgb = studio_edit._decode(path)
        return (rgb // 257).astype("uint8")

    def small(rgb):
        h, w = rgb.shape[:2]
        scale = min(1, 960 / max(w, h))
        if min(h, w) * scale < 24:
            raise ValueError("成品尺寸不足以对齐")
        return cv2.cvtColor(
            cv2.resize(rgb, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA),
            cv2.COLOR_RGB2GRAY,
        )

    src = decode(origin)
    # Preview and render may cover different areas, especially embedded RAW previews.
    ph, pw = studio_inspect.preview(studio_inspect.identity(req["_source"]))[1].shape[:2]
    if abs(pw / ph - src.shape[1] / src.shape[0]) > 0.002 or row["raw"]:
        raise ValueError("预览与显影范围待核，当前请用同构图的正向 TIFF 图层")
    # A named inspection location belongs to the selected native layer.
    # The global alignment below maps that exact pixel into the returned result.
    pos = probe["point"] if anchor == "point" else anchors[anchor]
    left = _crop(src, pos, side)
    ref = small(src)
    del src
    dst = decode(result)
    test = small(dst)
    match = studio_inspect.registration(ref, test)
    right = None
    if match:
        y, x = ref.shape
        q = cv2.invertAffineTransform(np.asarray(match["matrix"])) @ np.array(
            [pos[0] * (x - 1), pos[1] * (y - 1), 1]
        )
        mapped = [q[0] / (test.shape[1] - 1), q[1] / (test.shape[0] - 1)]
        if all(0 <= c <= 1 for c in mapped):
            right = _crop(dst, mapped, side)
    if digest(result) != fingerprint or digest(origin) != layer["digest"]:
        raise ValueError("回读时成品或图层变化，请重试")
    return {
        "source": left,
        "result": right,
        "mapping": match if right else None,
        "fingerprint": fingerprint,
        "frame": frame,
        "anchor": anchor,
        "reference": sequence["reference"],
        "point": pos,
        "side": side,
    }


def _run(req):
    from pixcull import studio

    with studio._LOCK:
        p, state, files = _sequence(req)

    if req["action"] == "stackWatch":
        from pixcull.studio_returns import watch

        order = req.get("order")
        if (
            not isinstance(order, list)
            or not 2 <= len(order) <= len(files)
            or any(type(i) is not int or i not in files for i in order)
            or len(set(order)) != len(order)
        ):
            raise ValueError("图层顺序无效")
        archived = state.get("archiveGroups", {}).get(token(order), [])
        if len(archived) > 1:
            raise ValueError("请在归档目录核对同序图层")
        key = archived[0] if archived else token("focus-v1", req["stamp"], order)
        root = p / ("focus-" + key)
        if root.resolve() != root or root.parent != p or not root.is_dir():
            raise ValueError("图层目录有变，请重新回读")
        return {"stamp": req["stamp"], "watch": watch(root, key)}

    def pressured():
        return studio.budget.suspend_analysis(p)

    # Do not carry a decode slot into a project lock or publication.
    def slot():
        return studio.budget.slot(p, large=True, deadline=time.monotonic() + 30)

    with slot():
        sequence = studio_inspect.run(req, list(files), files.__getitem__)
    group = next(g for g in sequence["sequences"] if req["frame"] in g["indices"])
    order = group["coverage"]["retained"][:]
    direction = req.get("direction")
    depths = {r["i"]: r["focus"] for r in sequence["rows"]}
    trusted = (
        group["kind"] == "focus"
        and not group["unverified"]
        and len({depths[i] for i in order}) == len(order)
    )
    if direction in ("nearFirst", "farFirst"):
        if not trusted:
            raise ValueError("景深信息不全或有重复距离，请手动确认图层顺序")
        order.sort(key=depths.get, reverse=direction == "farFirst")
    elif direction == "reverse":
        order.reverse()
    elif direction != "forward":
        raise ValueError("请确认图层顺序")
    reference = sequence["reference"]
    if reference not in order:
        raise ValueError("请在当前段选择一张保留帧作为参考")
    if (
        len(order) < 2
        or req["frame"] not in order
        or req.get("order") != order
        or not all(type(i) is int for i in req["order"])
    ):
        raise ValueError("请保留同段至少两层并复核顺序")
    studio_night.guard(state, order)
    brief = state.get("brief")
    if brief and (
        brief["revision"] != state["revision"]
        or set(brief["indices"]) != set(order)
        or set(order) & set(brief["forbidden"])
        or not brief.get("ready")
    ):
        raise ValueError("图层与已确认交付范围不一致，已阻止输出")
    key = token("focus-v1", req["stamp"], order)
    # Restoration changes inode-based capture stamps. A locally verified archive
    # maps the original group by ordered sources, still checked by _verify below.
    archived = state.get("archiveGroups", {}).get(token(order), [])
    if len(archived) > 1:
        raise ValueError("还原项目有多组同序图层，请在归档目录核对各组")
    if archived:
        key = archived[0]
    root = p / ("focus-" + key)
    receipt = p / (".focus-" + key + ".receipt")
    if root.resolve() != root or receipt.resolve() != receipt:
        raise ValueError("图层路径不能使用链接")
    if req["action"] == "stackExport" and not archived and not root.exists():
        if req.get("confirm") is not True:
            raise ValueError("请确认输出未调色的 16 位 TIFF 图层")
        with tempfile.TemporaryDirectory(dir=p) as pending:
            work = Path(pending)
            staging = work / "batch"
            staging.mkdir()
            with slot():
                _sequence(req)
                depth = "unverified"
                if trusted:
                    depth = "nearFirst" if depths[order[0]] < depths[order[-1]] else "farFirst"

                def check_layer():
                    if studio.budget.suspend_analysis(p):
                        raise ValueError("系统持续繁忙，已停止写出并清理临时图层。请稍后重试")

                _write(staging, files, order, key, reference, depth, check_layer)
            check = work / "receipt"
            check.write_text(token((staging / "composition.json").read_bytes().hex()), encoding="ascii")
            _verify(staging, files, order, key, check)
            with studio._LOCK:
                _sequence(req)
                if root.exists() or root.is_symlink() or receipt.exists() or receipt.is_symlink():
                    raise ValueError("本组已存在，未覆盖")
                os.link(check, receipt)
                try:
                    staging.rename(root)
                except OSError:
                    receipt.unlink()
                    raise
    doc = _verify(root, files, order, key, receipt)
    if req["action"] == "stackExport" and doc["reference"] != reference:
        raise ValueError("本组已有不同参考帧的清单，未覆盖。请回读已有图层核对")
    info = {"manifest": doc, "directory": str(root)}
    if req["action"] in ("stackScan", "stackRegister"):
        from pixcull import studio_returns

        with slot():
            work = studio_returns.scan(root, doc, pressured=pressured)
        info["returns"] = work[0]
    if req["action"] == "stackCompare":
        with slot():
            info["pair"] = _compare(root, doc, sequence, {**req, "_source": files[req["frame"]]})
    with studio._LOCK:
        _sequence(req)
    if req["action"] == "stackRegister":
        # Large PSD copies must not hold the global project lock.
        with studio._project_writer(p):
            _sequence(req)
            info["returns"] = studio_returns.register(
                root, work, req.get("ticket"), req, pressured=pressured
            )
    return info


def handle(req):
    if req["action"] == "stackWatch":
        # No writes or content inspection. Full checks still gate every handoff.
        return _run(req)
    if not _GATE.acquire(blocking=False):
        raise ValueError("图层检查正在进行，请稍后重试")
    try:
        return _run(req)
    finally:
        _GATE.release()
