"""Review external retouching against a previously rendered, indexed local batch."""

import base64
import io
import json
import re
import threading
import time
from pathlib import Path

from PIL import Image, ImageCms

from pixcull import studio_night, studio_receipt, studio_returns
from pixcull.studio_delivery import _key
from pixcull.studio_field import _signature
from pixcull.studio_proof import digest, local, token

_GATE = threading.Lock()


def _snapshot(req):
    from pixcull import studio

    p = studio._project(req["id"])
    state = studio._load(p / "state.json")
    studio._check_media_guard(state)
    items = studio._load(p / "inventory.json")
    if (
        type(req.get("revision")) is not int
        or req["revision"] != state["revision"]
        or req.get("itemOrder") != studio._item_order(items)
        or state["task"] is not None
    ):
        raise ValueError("项目发生变化，请重新检查本批输出")
    directory, proof, current = studio_receipt._verified(p, state, items, req)
    if not 1 <= len(proof) <= 100:
        raise ValueError("每次精修交接支持 1–100 张，请分批输出")
    ids = {v["name"]: i for i, v in enumerate(items)}
    selection = {ids[name] for name in proof}
    studio_night.guard(state, selection)
    approved = state.get("brief")
    if approved and (
        not approved.get("ready")
        or approved["revision"] != state["revision"]
        or selection != set(approved["indices"])
        or selection.intersection(approved["forbidden"])
        or any(row.get("kind") == "space" for row in approved["brief"]["items"] if row["minimum"])
    ):
        raise ValueError("交付范围有变化，请重新确认清单和用途")
    group = token("retouch-v1", p.name, current["batch"], req["variant"])
    root = p / ("retouch-" + group)
    if root.resolve() != root or root.is_symlink():
        raise ValueError("精修目录不能使用链接")
    exports = []
    for name, record in proof.items():
        index = ids[name]
        studio._source(p, state, items[index])
        if record["recipe"] != state.get("edits", {}).get(str(index), {}):
            raise ValueError("精修配方有变化，请重新输出")
        path = local(directory, record["output"])
        exports.append(
            {
                "file": record["output"],
                "digest": record["digest"],
                "size": record["size"],
                "space": record["space"],
                "signature": _signature(path.stat()),
            }
        )
    return p, root, directory, group, exports


def _read_prior(project, group):
    """Flag exact repeats in other registered local batches. Never return their names."""
    known = set()
    incomplete = False
    remaining = 16 * 1024**2
    for folder in project.glob("retouch-*"):
        name = folder.name.removeprefix("retouch-")
        if name == group or not re.fullmatch("[a-f0-9]{64}", name) or folder.is_symlink():
            continue
        path = project / (".returns-" + name + ".json")
        if not path.exists():
            continue
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 8 * 1024**2:
            incomplete = True
            continue
        remaining -= path.stat().st_size
        if remaining < 0:
            incomplete = True
            break
        try:
            for rev in json.loads(path.read_bytes()):
                if rev["group"] != name:
                    incomplete = True
                    continue
                known.update(item["digest"] for item in rev["files"])
        except (ValueError, KeyError, TypeError, OSError):
            incomplete = True
    return known, incomplete


def _annotate(report, exports, known):
    for item in report["files"]:
        stem = _key(Path(item["name"]).stem)
        matches = [i for i, e in enumerate(exports) if _key(Path(e["file"]).stem) == stem]
        item["suggested"] = matches[0] if len(matches) == 1 else None
        if len(matches) != 1:
            item["warnings"].append("同名冲突或疑似改名，请手动核对")
        else:
            before = exports[matches[0]]
            if before["digest"] == item["digest"]:
                item["warnings"].append("与导出文件相同")
            elif item["format"] == "JPEG" and Path(before["file"]).suffix.lower() in (
                ".jpg",
                ".jpeg",
            ):
                item["warnings"].append("JPEG 再保存风险，请核对压缩与修订")
        if item["digest"] in known:
            item["warnings"].append("其他已登记批次出现过相同内容")


def _preview(path, expected, pressured):
    before = _signature(path.stat())
    if digest(path) != expected:
        raise ValueError("比对文件已变化，请重新扫描")
    with Image.open(path) as im:
        if im.mode != "RGB" or getattr(im, "n_frames", 1) != 1 or im.getexif().get(274, 1) != 1:
            raise ValueError("请提供正向、单页 RGB 回片")
        im.draft("RGB", (1024, 1024))
        if im.width * im.height > (6_000_000 if pressured else 54_000_000):
            raise ValueError("当前图像较大，请选择较小输出或稍后重试")
        im.thumbnail((1024, 1024))
        rgb = im.convert("RGB")
        profile = im.info.get("icc_profile")
        if profile:
            try:
                rgb = ImageCms.profileToProfile(
                    rgb,
                    ImageCms.ImageCmsProfile(io.BytesIO(profile)),
                    ImageCms.createProfile("sRGB"),
                    outputMode="RGB",
                )
            except (ImageCms.PyCMSError, ValueError, OSError) as e:
                raise ValueError("无法可靠读取颜色配置，请用原编辑器核对") from e
    if before != _signature(path.stat()):
        raise ValueError("文件正在变化，请重新扫描")
    buf = io.BytesIO()
    rgb.save(buf, "JPEG", quality=93, exif=b"")
    return {"jpeg": base64.b64encode(buf.getvalue()).decode("ascii"), "profile": bool(profile)}


def _run(req):
    from pixcull import studio

    with studio._LOCK:
        current = _snapshot(req)
    p, root, directory, group, exports = current

    def guard():
        if _snapshot(req) != current:
            raise ValueError("成品或来源有变化，请重新打开交接台")

    def pressured():
        return studio.budget.suspend_analysis(p)

    action = req["action"]
    if action == "retouchOpen":
        if req.get("confirm") is not True:
            raise ValueError("请先确认使用所选批次")
        with studio._project_writer(p):
            guard()
            root.mkdir(mode=0o700, exist_ok=True)
            (root / "returns").mkdir(mode=0o700, exist_ok=True)
            inbox = studio_returns._folder(root)
        return {
            "folder": str(inbox),
            "directory": str(directory),
            "group": group,
            "exports": [{k: r[k] for k in ("file", "size", "space")} for r in exports],
        }
    if req.get("group") != group:
        raise ValueError("精修组别不符，请重新打开交接台")
    studio_returns._folder(root)
    with studio.budget.slot(p, large=True, deadline=time.monotonic() + 30):
        if action == "retouchCompare":
            index = req.get("index")
            if (
                type(index) is not int
                or not 0 <= index < len(exports)
                or req.get("watch") != studio_returns.watch(root, group)
            ):
                raise ValueError("回流目录已变或未选定成品，请重新扫描")
            row = exports[index]
            returned = studio_returns.selected(root, req.get("selection"))
            result = {
                "source": _preview(local(directory, row["file"]), row["digest"], pressured()),
                "returned": _preview(returned, req["selection"]["digest"], pressured()),
            }
            guard()
            if req["watch"] != studio_returns.watch(root, group):
                raise ValueError("回片正在变化，请重新扫描")
            return result
        # Scan only the isolated inbox. Do not decode all source frames for a list.
        work = studio_returns.scan(root, {"group": group, "layers": exports}, pressured=pressured)
    report = work[0]
    known, incomplete = _read_prior(p, group)
    _annotate(report, exports, known)
    report["priorIncomplete"] = incomplete
    guard()
    if action == "retouchRegister":
        if req.get("watch") != report["watch"] or req.get("ticket") != report["ticket"]:
            raise ValueError("回片或版本变化，请重新确认")
        with studio._project_writer(p):
            guard()
            large = sum(local(directory, r["file"]).stat().st_size for r in exports) >= 32 * 1024**2
            for row in exports:
                if large and pressured():
                    raise ValueError("系统繁忙，请稍后重试")
                if digest(local(directory, row["file"])) != row["digest"]:
                    raise ValueError("导出的成品已变，请重新输出")
            guard()
            report = studio_returns.register(
                root, work, report["ticket"], req, pressured=pressured, before_publish=guard
            )
    return report


def handle(req):
    if not _GATE.acquire(blocking=False):
        raise ValueError("正在检查另一批回片，请稍候")
    try:
        return _run(req)
    finally:
        _GATE.release()
