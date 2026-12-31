"""Offline product delivery. A confirmed shot assignment is the only source of filenames."""

import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import time
import unicodedata
from pathlib import Path

from PIL import Image, ImageStat

from pixcull import studio_edit, studio_night
from pixcull import studio_space_review as space
from pixcull.studio_field import _signature
from pixcull.studio_proof import digest, token

_GATE = threading.Lock()
_SUFFIX = {"JPEG": ".jpg", "PNG": ".png", "TIFF16": ".tif"}
_FIELDS = ("SKU", "色号", "规格", "角度", "渠道")
_SPACE = ("楼层", "房间", "机位", "朝向", "时段", "用途")


def _key(name):
    return unicodedata.normalize("NFKC", name).casefold()


def _bad(value):
    key = _key(value)
    return (
        not key.isprintable()
        or key != key.strip()
        or key.startswith(".")
        or key.endswith(".")
        or key in ("-", "—", "未知")
        or re.search(r'[\\/:*?"<>|]', key)
        or re.fullmatch(r"con|prn|aux|nul|com[0-9]|lpt[0-9]", key.split(".")[0].rstrip())
    )


def _scope(req, assignments, identity):
    purpose = req.get("purpose")
    audience = req.get("audience")
    order = req.get("sequence")
    if not isinstance(audience, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", audience):
        raise ValueError("请使用 1–32 位英数、连字符或下划线作为客户代号")
    scoped = [entry for entry in assignments if entry[1][5] == purpose]
    if not scoped or order not in ("sheet", "room", "period"):
        raise ValueError("请在已确认的必拍清单中选择用途及顺序")
    if order != "sheet":
        keys = [0, 1, 2, 3, 4] if order == "room" else [4, 0, 1, 2, 3]

        def natural(value):
            return tuple(
                (0, int(part)) if part.isdecimal() else (1, part)
                for part in re.split(r"(\d+)", _key(value))
            )

        legacy = sorted(scoped, key=lambda r: tuple(r[1][j] for j in keys))
        scoped.sort(key=lambda r: tuple(natural(r[1][j]) for j in keys))
        if legacy != scoped:
            # Never reuse a previous numbered folder after a change in file order.
            identity = token(identity, "natural", [(row[0], row[3]) for row in scoped])
    return scoped, token(identity, purpose, audience, order)


def _privacy(root, job, result, req, guard):
    from pixcull import studio

    rows = result["rows"]
    if not result["clean"] or result["audit"] != req.get("audit"):
        raise ValueError("成品不一致，请重新回读")
    checks = req.get("checks")
    if (
        not isinstance(checks, list)
        or len(checks) != len(rows)
        or any(
            not isinstance(check, dict)
            or check.get("digest") != row["digest"]
            or check.get("file") != row["file"]
            or any(check.get(k) is not True for k in ("mirror", "number", "screen", "private"))
            for check, row in zip(checks, rows, strict=True)
        )
    ):
        raise ValueError("请逐张核对镜中人物、门牌、屏幕和其他隐私区域")
    regions = space.validated_regions(checks)
    if result["approved"]:
        if "regions" in job["review"] and job["review"]["regions"] != regions:
            raise ValueError("隐私复核记录不一致，请重新回读")
        # A lost response must not turn a retry into a second delivery.
        if not _approved_directory(root, job, result):
            raise ValueError("已复核副本变化，请先重新回读")
        return
    # Copy, never link, so a later change in the working set cannot alter a reviewed copy.
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        work = Path(tmp) / "checked"
        work.mkdir()
        for row in rows:
            source = _files(root) / row["file"]
            target = work / row["file"]
            if source.is_symlink() or not source.is_file():
                raise ValueError("成品已变化，请重新回读")
            shutil.copyfile(source, target)
            if digest(target) != row["digest"]:
                raise ValueError("复制期间成品已变化，请重新回读")
        if _directory_check(_files(root), rows):
            raise ValueError("复核期间文件变化，请重新回读")
        with studio._LOCK:
            guard()
            # A new private batch directory avoids replacing any prior approval.
            approved = Path(tempfile.mkdtemp(dir=root, prefix="reviewed-"))
            work.rename(approved / "files")
            job["review"] = {
                "scope": result["audit"],
                "folder": approved.name,
                "categories": list(space.CATEGORIES),
                "regions": regions,
            }
            _sync(approved)


def _directory_check(directory, rows):
    if (
        directory.resolve() != directory
        or not directory.is_dir()
        or {p.name for p in directory.iterdir()} != {r["file"] for r in rows}
    ):
        return True
    for row in rows:
        path = directory / row["file"]
        if path.is_symlink() or not path.is_file() or digest(path) != row["digest"]:
            return True
    return False


def _approved_directory(root, job, result):
    review = job.get("review", {})
    name = review.get("folder")
    if (
        review.get("scope") != result["audit"]
        or not isinstance(name, str)
        or not re.fullmatch("reviewed-[a-z0-9_]+", name)
    ):
        return None
    folder = root / name / "files"
    return None if _directory_check(folder, result["rows"]) else str(folder)


def _snapshot(req):
    from pixcull import studio

    p = studio._project(req["id"])
    s = studio._load(p / "state.json")
    if req["action"] in ("orderStart", "orderStep", "orderApprove"):
        studio._check_media_guard(s)
    items = studio._load(p / "inventory.json")
    saved = s.get("brief") or {}
    if (
        type(req.get("revision")) is not int
        or req["revision"] != s["revision"]
        or req.get("itemOrder") != studio._item_order(items)
        or s["task"] is not None
        or saved.get("revision") != s["revision"]
        or saved.get("ready") is not True
    ):
        raise ValueError("项目已变化或尚未确认，请重新核对清单")
    required = [r for r in saved["brief"]["items"] if r["minimum"]]
    kinds = {r.get("kind") for r in required}
    if kinds not in ({"product"}, {"space"}):
        raise ValueError("请选择独立的商品或空间必拍清单")
    banned = set(saved["forbidden"]) | set(saved["brief"].get("cancelled", []))
    sources, assignments = {}, []
    for row, ids in zip(required, saved["coverage"], strict=True):
        if len(ids) != row["minimum"] or not set(ids).issubset(row["indices"]):
            raise ValueError("照片关联不足，请重新确认")
        for seq, i in enumerate(ids, 1):
            if i in sources or i in banned:
                raise ValueError("照片关联重复、已取消或禁发")
            path = studio._source(p, s, items[i])
            sources[i] = (path, s.get("edits", {}).get(str(i), {}), _signature(path.stat()))
            assignments.append((row["sourceLine"], row["fields"], seq, i))
    if set(sources) != set(saved["indices"]):
        raise ValueError("选区含清单外照片，请单独确认输出范围")
    studio_night.guard(s, sources)
    identity = token(
        "products-v1",
        p.name,
        req["itemOrder"],
        saved,
        {str(i): (edit, sig) for i, (_, edit, sig) in sources.items()},
    )
    if kinds == {"space"}:
        assignments, identity = _scope(req, assignments, identity)
    return p, identity, assignments, sources


def _preview(snapshot, channels):
    p, identity, assignments, _ = snapshot
    specs = {}
    if not isinstance(channels, list):
        raise ValueError("请按渠道设置输出规格")
    for c in channels:
        if (
            not isinstance(c, dict)
            or c.keys() != {"channel", "side", "white", "kind"}
            or not isinstance(c["channel"], str)
            or c["channel"] in specs
            or type(c["side"]) is not int
            or not 64 <= c["side"] <= 65535
            or not isinstance(c["kind"], str)
            or c["kind"] not in _SUFFIX
            or type(c["white"]) is not bool
        ):
            raise ValueError("请为每个渠道设置有效的长边、格式与白底要求")
        specs[c["channel"]] = c
    if specs.keys() != {fields[-1] for _, fields, _, _ in assignments}:
        raise ValueError("渠道或用途与已确认清单不一致")
    stamp = token(identity, specs)
    root = p / ("order-" + stamp) / "files"
    rows, seen = [], {}
    for line, fields, seq, i in assignments:
        spec = specs[fields[-1]]
        spatial = len(fields) == 6
        stem = f"view-{len(rows) + 1:04}" if spatial else "-".join(fields) + f"-{seq:02}"
        name = stem + _SUFFIX[spec["kind"]]
        issues = [
            f"{k} 含保留名、非法字符或未知值"
            for k, v in zip(_SPACE if spatial else _FIELDS, fields, strict=True)
            if not spatial and _bad(v)
        ]
        length = len(os.fsencode(root / name))
        if len(os.fsencode(name)) > 255 or length >= 1024:
            issues.append("文件名或完整路径过长")
        key = _key(name)
        if key in seen:
            other = seen[key]
            issues.append(f"与第 {other['line']} 行重名")
            other["issues"].append(f"与第 {line} 行重名")
        row = dict(spec, i=i, file=name, fields=fields, length=length, line=line, issues=issues)
        seen[key] = row
        rows.append(row)
    return {"rows": rows, "stamp": stamp, "ready": not any(r["issues"] for r in rows)}


def _sync(folder):
    fd = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _save(root, job):
    with tempfile.NamedTemporaryFile(dir=root, delete=False) as tmp:
        tmp.write(json.dumps(job, ensure_ascii=False).encode())
        tmp.flush()
        os.fsync(tmp.fileno())
    try:
        os.replace(tmp.name, root / "job.json")
        _sync(root)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def _read(root):
    path = root / "job.json"
    if path.resolve() != path or not path.is_file():
        raise ValueError("未找到有效输出记录，请重新预演")
    data = json.loads(path.read_bytes())
    if not isinstance(data, dict) or data.get("checksum") != token(
        data.get("records"), data.get("pending")
    ):
        raise ValueError("输出记录不完整，请保留目录并复核")
    if ("edition" in data or "regions" in data.get("review", {})) and data.get(
        "editionCheck"
    ) != token(data.get("edition"), data.get("review"), data.get("approval"), data.get("stamp")):
        raise ValueError("交付修订记录不完整，请先核对本地文件")
    return data


def _record(root, job):
    if "edition" in job:
        job["editionCheck"] = token(
            job["edition"], job["review"], job.get("approval"), job["stamp"]
        )
    job["checksum"] = token(job["records"], job["pending"])
    _save(root, job)


def _files(root):
    directory = root / "files"
    if directory.resolve() != directory or not directory.is_dir():
        raise ValueError("成品目录已变化，请保留现场")
    return directory


def _step(root, job, rows, sources, guard):
    # Journal the verified content before linking. A crash on either side of link()
    # is recoverable, with no rename or overwrite of any delivered photo.
    from pixcull import studio

    n = len(job["records"])
    if n == len(rows):
        return
    row = rows[n]
    path, recipe, _ = sources[row["i"]]
    target = _files(root) / row["file"]
    pending = job["pending"]
    if target.is_symlink():
        raise ValueError("目标文件是链接，已停止")
    if target.exists():
        if (
            not pending
            or not target.is_file()
            or digest(target) != pending["digest"]
            or digest(path) != pending["source"]
        ):
            raise ValueError("目标文件已存在或已变化，未覆盖")
    else:
        with tempfile.TemporaryDirectory(dir=root) as scratch:
            name = "frame" + path.suffix
            result = studio_edit.export(
                Path(scratch),
                [(name, path, recipe)],
                row["kind"],
                row["side"],
                {"space": "sRGB", "location": "strip"},
            )
            directory = Path(result["directory"])
            proof = json.loads(studio_edit.receipt_path(directory).read_bytes())[name]
            rendered = directory / proof["output"]
            with rendered.open("rb") as image:
                os.fsync(image.fileno())
            with Image.open(rendered) as im:
                profile = hashlib.sha256(im.info["icc_profile"]).hexdigest()
            with studio._LOCK:
                guard()
                _files(root)
                job["pending"] = {
                    "source": proof["source"],
                    "digest": proof["digest"],
                    "size": proof["size"],
                    "icc": profile,
                }
                _record(root, job)
                os.link(rendered, target)
                _sync(target.parent)
    with studio._LOCK:
        guard()
        job["records"].append(job["pending"])
        job["pending"] = None
        _record(root, job)


def _inspect(path, row, proof):
    issues = []
    if path.is_symlink() or not path.is_file():
        return {"issues": ["链接或缺件"]}
    try:
        before = _signature(path.stat())
        fingerprint = digest(path)
        if fingerprint != proof["digest"]:
            issues.append("文件已替换")
        with Image.open(path) as im:
            if im.getexif().get(274, 1) != 1:
                issues.append("成品方向未归一")
            if list(im.size) != proof["size"] or max(im.size) > row["side"]:
                issues.append("尺寸不符")
            if im.mode != "RGB" or (
                im.format != ("TIFF" if row["kind"] == "TIFF16" else row["kind"])
            ):
                issues.append("格式不符")
            if row["kind"] == "TIFF16" and (
                im.format != "TIFF" or im.tag_v2.get(258) != (16, 16, 16)
            ):
                issues.append("位深不符")
            icc = im.info.get("icc_profile", b"")
            if hashlib.sha256(icc).hexdigest() != proof["icc"]:
                issues.append("ICC 不符")
            if 34853 in im.getexif():
                issues.append("含定位信息")
            info = {
                "size": list(im.size),
                "digest": fingerprint,
                "space": "sRGB" if "ICC 不符" not in issues else "未知",
            }
            # Don't decompress an untrusted replacement with arbitrary dimensions.
            if row["white"] and not issues:
                w, h = im.size
                a, b = max(1, w // 20), max(1, h // 20)
                means = [
                    min(ImageStat.Stat(im.crop((x, y, x + a, y + b))).mean)
                    for x in (0, w - a)
                    for y in (0, h - b)
                ]
                info["cornerMin"] = round(min(means), 2)
                if min(means) < 245:
                    issues.append("白底四角低于 245")
        if before != _signature(path.stat()):
            return {"issues": ["核对期间文件变化"]}
        return {**info, "issues": issues}
    except (OSError, ValueError, Image.DecompressionBombError, SyntaxError):
        return {"issues": [*issues, "无法读取成品"]}


def _verify(root, job, rows, sources):
    directory = _files(root)
    if len(job["records"]) != len(rows):
        raise ValueError("尚未全部输出，请先续做")
    names = {unicodedata.normalize("NFC", path.name) for path in directory.iterdir()}
    results = []
    by_digest = {}
    for row, record in zip(rows, job["records"], strict=True):
        by_digest.setdefault(record["digest"], []).append(row)
    for row, record in zip(rows, job["records"], strict=True):
        name = unicodedata.normalize("NFC", row["file"])
        data = _inspect(directory / row["file"], row, record)
        if name not in names and not data["issues"]:
            data["issues"].append("文件名不符")
        names.discard(name)
        if record["source"] != digest(sources[row["i"]][0]):
            data["issues"].append("原片内容已变化")
        if data.get("digest") != record["digest"]:
            others = by_digest.get(data.get("digest"), [])
            for n, label in enumerate(_SPACE if len(row["fields"]) == 6 else _FIELDS):
                if others and all(other["fields"][n] != row["fields"][n] for other in others):
                    data["issues"].append(label + "错配")
        results.append({**row, **data})
    extras = sorted(names)
    clean = not extras and not any(r["issues"] for r in results)
    audit = token(job["stamp"], job["records"], results, extras)
    return {
        "rows": results,
        "extras": extras,
        "audit": audit,
        "clean": clean,
        "approved": clean and job.get("approval") == audit,
    }


def _history(p, req, result, sources):
    """Only compare on an explicit request. History cannot restore approval."""
    scope = space.group(req)
    history = []
    skipped = 0
    for root in p.glob("order-*"):
        if not re.fullmatch("order-[a-f0-9]{64}", root.name) or root.is_symlink():
            continue
        try:
            saved = _read(root)
            version = saved.get("edition")
            if (
                not version
                or version.get("group") != scope
                or saved.get("stamp") == result["stamp"]
                or root.name != "order-" + saved["stamp"]
                or saved.get("approval") != version["audit"]
            ):
                continue
            history.append(version)
        except (ValueError, OSError, KeyError, TypeError, AttributeError):
            skipped += 1
    current = space.trace(result["rows"], sources)
    return {
        "history": [
            {
                "revision": v["revision"],
                "sequence": v["sequence"],
                "count": len(v["rows"]),
                "edition": v["audit"][:10],
                "changes": space.changes(v["rows"], current),
            }
            for v in sorted(history, key=lambda r: r["at"], reverse=True)[:6]
        ],
        "skipped": skipped,
    }


def _run(req):
    from pixcull import studio

    with studio._LOCK:
        initial = _snapshot(req)
    p, identity, _, sources = initial

    def guard():
        if _snapshot(req)[1] != identity:
            raise ValueError("项目或原片已变化，请重新预演")

    action = req["action"]
    channels = req.get("channels")
    if action == "orderStatus":
        # Only offer settings from this exact approved revision on re-opening.
        candidates = []
        for root in p.glob("order-*"):
            if not re.fullmatch("order-[a-f0-9]{64}", root.name) or root.is_symlink():
                continue
            try:
                saved = _read(root)
                if saved.get("identity") == identity and root.name == "order-" + token(
                    identity, {c["channel"]: c for c in saved["channels"]}
                ):
                    candidates.append(((root / "job.json").stat().st_mtime_ns, saved["channels"]))
            except (KeyError, OSError, TypeError, ValueError):
                continue
        if not candidates:
            return {"found": False}
        channels = max(candidates, key=lambda x: x[0])[1]
    result = _preview(initial, channels)
    stamp = result["stamp"]
    root = p / ("order-" + stamp)
    if action == "orderPreview" and (not result["ready"] or not root.exists()):
        return {**result, "done": 0, "started": False}
    if not result["ready"] or (
        action not in ("orderPreview", "orderStatus") and req.get("stamp") != stamp
    ):
        raise ValueError("输出规格、原片或清单已变化，请重新预演")
    if root.resolve() != root:
        raise ValueError("拒绝通过链接输出")
    spatial = len(result["rows"][0]["fields"]) == 6
    if action in ("orderHistory", "orderLoupe") and not spatial:
        raise ValueError("仅适用于已确认的空间清单")
    if action == "orderHistory":
        report = _history(p, req, result, sources)
        with studio._LOCK:
            guard()
        return report
    if action == "orderStart":
        if req.get("confirm") is not True:
            raise ValueError("请确认名称、照片与输出规格")
        with studio._LOCK:
            guard()
            root.mkdir(exist_ok=True, mode=0o700)
            if not (root / "job.json").exists():
                if any(root.iterdir()) and not (
                    (root / "files").is_dir()
                    and not any(_files(root).iterdir())
                    and len(list(root.iterdir())) == 1
                ):
                    raise ValueError("原目录记录缺失，已停止以免覆盖")
                (root / "files").mkdir(exist_ok=True, mode=0o700)
                _record(
                    root,
                    {
                        "identity": identity,
                        "stamp": stamp,
                        "channels": channels,
                        "records": [],
                        "pending": None,
                    },
                )
                _sync(p)
    job = _read(root)
    if job.get("identity") != identity or job.get("stamp") != stamp:
        raise ValueError("输出记录与清单不符")
    directory = _files(root)
    if action == "orderLoupe":
        n = req.get("position")
        if (
            type(n) is not int
            or not 0 <= n < len(result["rows"])
            or len(job["records"]) != len(result["rows"])
        ):
            raise ValueError("请选择本批已回读的成品")
        path = directory / result["rows"][n]["file"]
        with studio.budget.slot(p, large=True, deadline=time.monotonic() + 30):
            sample = space.inspect_view(
                path, job["records"][n], req.get("digest"), studio.budget.suspend_analysis(p)
            )
        with studio._LOCK:
            guard()
        return sample
    if action == "orderStep":
        if type(req.get("done")) is not int or req["done"] != len(job["records"]):
            raise ValueError("输出进度已变化，请重新预演")
        # Pause only at file boundaries. Older API clients expect each step to
        # advance and cannot consume a paused response without busy-looping.
        with studio.budget.slot(p, large=True, deadline=time.monotonic() + 30):
            if req.get("allowPause") is True and studio.budget.suspend_analysis(p):
                result["pressurePaused"] = True
            else:
                _step(root, job, result["rows"], sources, guard)
    if action in ("orderVerify", "orderApprove"):
        result.update(_verify(root, job, result["rows"], sources))
        if spatial and action == "orderApprove" and req.get("confirm") is True:
            _privacy(root, job, result, req, guard)
        if spatial and result["clean"] and (result["approved"] or action == "orderApprove"):
            result["reviewedDirectory"] = _approved_directory(root, job, result)
            if not result["reviewedDirectory"]:
                result["approved"] = False
                result["reviewChanged"] = True
        with studio._LOCK:
            guard()
            if action == "orderApprove":
                if (
                    not result["clean"]
                    or req.get("confirm") is not True
                    or (spatial and not result.get("reviewedDirectory"))
                    or req.get("audit") != result["audit"]
                ):
                    raise ValueError("存在例外、成品变化或尚未人工确认，请重新核对")
                if spatial and (not result["approved"] or "edition" not in job):
                    job["edition"] = space.edition(req, result, sources)
                job["approval"] = result["audit"]
                result["approved"] = True
                _record(root, job)
            elif job.get("approval") and not result["approved"]:
                job.pop("approval")
                _record(root, job)
            if spatial and result["approved"]:
                result["regions"] = job["review"].get("regions", [])
    with studio._LOCK:
        guard()
    return {
        **result,
        "found": True,
        "started": True,
        "channels": channels,
        "done": len(job["records"]),
        "directory": str(directory),
    }


def handle(req):
    if not _GATE.acquire(blocking=False):
        raise ValueError("另一项输出正在进行，请稍后重试")
    try:
        return _run(req)
    finally:
        _GATE.release()
