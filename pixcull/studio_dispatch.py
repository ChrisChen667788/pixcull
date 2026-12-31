"""Explicit, local contract deliveries. Never send, sign for, or delete a recipient copy."""

from __future__ import annotations

import base64
import hashlib
import io
import math
import re
import shutil
import tempfile
import threading
import uuid
import zipfile
from contextlib import ExitStack, closing, nullcontext
from datetime import UTC, datetime
from pathlib import Path

from PIL import Image, ImageDraw

from pixcull import studio, studio_edit, studio_night
from pixcull.studio_field import _signature
from pixcull.studio_proof import digest, token

_SPECS = {
    "client": ("private", 3000, 94),
    "social": ("public", 1440, 88),
    "print": ("private", 6000, 98),
}
_KINDS = ("person", "plate", "address")
_GATE = threading.Lock()


def _now():
    return datetime.now(UTC)


def _date(raw):
    if isinstance(raw, str) and len(raw) <= 48:
        try:
            dt = datetime.fromisoformat(raw)
            if dt.tzinfo is not None:
                return dt.astimezone(UTC)
        except (ValueError, OverflowError):
            pass
    raise ValueError("日期需包含时区，请核对授权和保留期限")


def _book(p):
    path = p / ".dispatch.json"
    if path.resolve() != path:
        raise ValueError("交付记录不支持链接")
    return studio._load(path) if path.exists() else {}


def _store(p, book):
    studio._write(p / ".dispatch.json", studio._json(book))


def _read(p, req):
    state = studio._load(p / "state.json")
    items = studio._load(p / "inventory.json")
    if (
        state["id"] != p.name
        or type(req.get("revision")) is not int
        or state["revision"] != req["revision"]
        or state["task"]
        or req.get("itemOrder") != studio._item_order(items)
    ):
        raise ValueError("工程已变化，请重新选择交付范围")
    return state, items


def _binding(p, req):
    s, items = _read(p, req)
    studio._check_media_guard(s)
    indices = studio._indices(req, len(items))
    if len(indices) > 24 or indices != req["indices"]:
        raise ValueError("每单限 1–24 张，照片不能重复")
    studio_night.guard(s, indices)
    brief = s.get("brief")
    if brief and (
        not brief.get("ready")
        or brief["revision"] != s["revision"]
        or not set(indices) <= set(brief["indices"])
        or set(indices).intersection(brief["forbidden"])
        or set(indices).intersection(brief["brief"].get("cancelled", []))
    ):
        raise ValueError("含未核准或禁发照片，请重核清单")
    files = {i: studio._source(p, s, items[i]) for i in indices}
    identity = token(
        p.name,
        req["itemOrder"],
        s["revision"],
        indices,
        [_signature(x.stat()) for x in files.values()],
    )
    return s, files, identity


def _contract(req, book, identity):
    name = req.get("order")
    if not isinstance(name, str) or not re.fullmatch(r"[\w-]{1,48}", name):
        raise ValueError("请输入 1–48 位订单代号，仅限文字、数字、横线和下划线")
    if name in book:
        raise ValueError("订单已存在，请使用新编号")
    scopes = req.get("scopes")
    if (
        not isinstance(scopes, dict)
        or set(scopes) != {"private", "public", "ads"}
        or any(
            not isinstance(x, str) or x not in ("unknown", "allow", "deny") for x in scopes.values()
        )
    ):
        raise ValueError("请分别核实私人、公开和广告授权")
    channels = req.get("channels")
    if (
        not isinstance(channels, list)
        or not channels
        or any(not isinstance(c, str) or c not in _SPECS for c in channels)
        or len(channels) != len(set(channels))
        or type(req.get("advertising")) is not bool
    ):
        raise ValueError("请选择有效且不重复的交付渠道")
    expiry = _date(req.get("expiry"))
    retention = _date(req.get("retention"))
    if min(expiry, retention) <= _now():
        raise ValueError("授权或数据保留期限已结束")
    return {
        "identity": identity,
        "grant": uuid.uuid4().hex,
        "scopes": scopes,
        "channels": channels,
        "expiry": expiry.isoformat(),
        "retention": retention.isoformat(),
        "advertising": req["advertising"],
        "revoked": False,
        "hold": False,
        "complaint": False,
        "created": _now().isoformat(),
        "events": [],
        "batch": None,
    }


def _blocking(record):
    if record["revoked"]:
        return "授权已收回"
    if min(_date(record["expiry"]), _date(record["retention"])) <= _now():
        return "授权或保留期已到期"
    for c in record["channels"]:
        key = _SPECS[c][0]
        if record["scopes"][key] != "allow":
            return "渠道授权待核或被拒绝"
    if record["advertising"] and record["scopes"]["ads"] != "allow":
        return "广告授权待核或被拒绝"
    return ""


def _summary(order, r):
    batch = r["batch"]
    remaining = math.ceil((_date(r["retention"]) - _now()).total_seconds() / 86400)
    held = r["hold"] or r["complaint"]
    return {
        **r,
        "order": order,
        "ticket": token(order, r),
        "blocked": _blocking(r),
        "remaining": remaining,
        "count": sum(len(v) for v in batch["files"].values()) if batch else 0,
        "quarantine": bool(batch and remaining <= 0 and not held and not batch.get("quarantined")),
    }


def _regions(value):
    # Previously saved single rectangles use a flat array. Never coerce an
    # empty set of boxes into an explicit "not present" decision.
    if value == "absent":
        return []
    if not isinstance(value, list) or not 1 <= len(value) <= 32:
        raise ValueError("每类请标记 1 至 32 处遮挡，或明确选择未出现")
    boxes = value if isinstance(value[0], list) else [value]
    for box in boxes:
        if (
            not isinstance(box, list)
            or len(box) != 4
            or any(type(x) not in (int, float) or not 0 <= x <= 1 for x in box)
            or box[0] >= box[2]
            or box[1] >= box[3]
        ):
            raise ValueError("请逐类确认未出现或填写有效遮挡区域")
    if len({tuple(b) for b in boxes}) != len(boxes):
        raise ValueError("同类遮挡区域重复，请检查坐标")
    return boxes


def _check_boxes(data):
    if not isinstance(data, dict) or set(data) != set(_KINDS):
        raise ValueError("请检查人像、车牌和地址")
    for value in data.values():
        _regions(value)
    return data


def _blackout(image, boxes):
    safe = image.copy()
    painter = ImageDraw.Draw(safe)
    for value in boxes.values():
        for x, y, r, b in _regions(value):
            painter.rectangle(
                (
                    int(x * image.width),
                    int(y * image.height),
                    math.ceil(r * image.width) - 1,
                    math.ceil(b * image.height) - 1,
                ),
                fill="black",
            )
    return safe


def _preview(image):
    image = image.copy()
    image.thumbnail((720, 720))
    memory = io.BytesIO()
    image.save(memory, "JPEG", quality=90)
    return base64.b64encode(memory.getvalue()).decode()


def _render(p, state, files, record, channel, i, hashes, outputs=None):
    if (
        not isinstance(channel, str)
        or channel not in record["channels"]
        or type(i) is not int
        or i not in files
    ):
        raise ValueError("照片不在授权渠道内")
    path = files[i]
    signature = _signature(path.stat())
    # Reuse a digest only within one generation, for the same unchanged original.
    if i not in hashes:
        hashes[i] = (signature, digest(path))
    if hashes[i][0] != signature:
        raise ValueError("交付期间原片发生变化")
    image = (
        next(outputs)
        if outputs is not None
        else studio_edit.render(path, state.get("edits", {}).get(str(i), {}), _SPECS[channel][1])
    )
    if _signature(path.stat()) != signature:
        raise ValueError("交付期间原片发生变化")
    if image.mode != "RGB":
        raise ValueError("当前只支持 RGB 交付")
    image.info.clear()
    return image, hashes[i][1]


def _photo(p, s, files, r, c, i, boxes, *, order, hashes, outputs=None):
    _check_boxes(boxes)
    im, original = _render(p, s, files, r, c, i, hashes, outputs)
    safe = _blackout(im, boxes)
    # Bind the reviewed pixels to this grant, even when two orders share a clock.
    fingerprint = hashlib.sha256()
    for top in range(0, safe.height, 64):
        fingerprint.update(safe.crop((0, top, safe.width, min(top + 64, safe.height))).tobytes())
    stamp = token(
        "dispatch.review.v2", order, r, c, i, boxes, original, im.size, fingerprint.hexdigest()
    )
    return im, safe, stamp


def _lane(p, files, total):
    large = total >= 8 or sum(path.stat().st_size for path in files.values()) >= 64 * 1024**2
    return studio._output_guard(p, total, large, operation="渠道交付")


def _verify_member(root, zf, row, key, channel):
    file = root / row[key]
    if file.is_symlink() or not file.is_file():
        raise ValueError
    before = file.stat()
    entry = zf.getinfo(file.name)
    if (
        entry.file_size != before.st_size
        or entry.compress_type != zipfile.ZIP_STORED
        or entry.compress_size != entry.file_size
        or entry.flag_bits & 1
        or (key + "Bytes" in row and row[key + "Bytes"] != before.st_size)
    ):
        raise ValueError
    checksum = hashlib.sha256()
    with zf.open(entry) as stream, file.open("rb") as saved:
        while chunk := saved.read(1024 * 1024):
            checksum.update(chunk)
            if stream.read(len(chunk)) != chunk:
                raise ValueError
        if checksum.hexdigest() != row[key + "Hash"] or stream.read(1):
            raise ValueError
    with Image.open(file) as image:
        if (
            image.format != "JPEG"
            or image.getexif()
            or list(image.size) != row[key + "Size"]
            or max(image.size) > (320 if key == "thumb" else _SPECS[channel][1])
        ):
            raise ValueError
        image.load()
    if _signature(file.stat()) != _signature(before):
        raise ValueError


def _verified(directory, manifest, archives=None, lane=None):
    if directory.resolve() != directory or not directory.is_dir():
        raise ValueError("交付目录不可用")
    errors = []
    allowed = set()
    issues = (OSError, EOFError, KeyError, ValueError, zipfile.BadZipFile, RuntimeError)
    for c, rows in manifest.items():
        allowed.update({c, c + ".zip"})
        root = directory / c
        archive = directory / (c + ".zip")
        names = {k for row in rows for k in (row["name"], row["thumb"])}
        expected = {
            f"{c}-{n:03}{suffix}.jpg" for n in range(1, len(rows) + 1) for suffix in ("", "-small")
        }
        try:
            if (
                c not in _SPECS
                or names != expected
                or root.is_symlink()
                or archive.is_symlink()
                or not archive.is_file()
            ):
                raise ValueError
            if {p.name for p in root.iterdir()} != names:
                raise ValueError
            before = _signature(archive.stat())
            if archives is not None and digest(archive) != archives[c]["sha256"]:
                raise ValueError
            z = zipfile.ZipFile(archive)
        except issues:
            errors.append(c)
            continue
        with z:
            if set(z.namelist()) != names or len(z.namelist()) != len(names):
                errors.append(c)
                continue
            for row in rows:
                # Keep load and queue errors distinct from file differences.
                with (lane or nullcontext)():
                    try:
                        for key in ("name", "thumb"):
                            _verify_member(root, z, row, key, c)
                    except issues:
                        errors.append(c)
                        break
        if c not in errors and _signature(archive.stat()) != before:
            errors.append(c)
    if {p.name for p in directory.iterdir()} != allowed:
        errors.append("extra")
    return errors


def _generate(p, req, book, order, r, s, files):
    checks = req.get("checks")
    channels = r["channels"]
    if not isinstance(checks, dict) or set(checks) != {f"{c}-{i}" for c in channels for i in files}:
        raise ValueError("请完成每个渠道、每张照片的隐私复核")
    if shutil.disk_usage(p).free < 512 * 1024**2 + len(checks) * 48 * 1024**2:
        raise ValueError("项目盘空间不足")
    bid = uuid.uuid4().hex
    manifest = {}
    hashes = {}
    bulky = len(checks) >= 8 or sum(path.stat().st_size for path in files.values()) >= 64 * 1024**2
    lane = studio._output_guard(p, len(files), bulky, operation="渠道交付")
    with tempfile.TemporaryDirectory(dir=p, prefix=".delivery-") as work:
        root = Path(work) / "ready"
        root.mkdir()
        ordered = sorted(channels, key=lambda c: _SPECS[c][1])
        sides = [_SPECS[c][1] for c in ordered]
        with ExitStack() as stack:
            bundles = {}
            for c in channels:
                (root / c).mkdir()
                manifest[c] = []
                bundles[c] = stack.enter_context(zipfile.ZipFile(root / (c + ".zip"), "x"))
            for n, i in enumerate(files, 1):
                outputs = studio_edit.render_channels(
                    files[i], s.get("edits", {}).get(str(i), {}), sides
                )
                # Own one large-image slot for the lifetime of this source.
                # Tear down the generator on errors before admitting another job.
                with lane(), closing(outputs):
                    for index, c in enumerate(ordered):
                        if _book(p).get(order) != r or _blocking(r):
                            raise ValueError("订单授权已变化，未生成交付副本")
                        if index and bulky and studio._analysis_pause(p):
                            raise ValueError("系统资源紧张，已取消渠道交付。请稍后重试。")
                        review = checks[f"{c}-{i}"]
                        if not isinstance(review, dict):
                            raise ValueError("缺少本张复核记录")
                        im, image, stamp = _photo(
                            p,
                            s,
                            files,
                            r,
                            c,
                            i,
                            review.get("boxes"),
                            order=order,
                            hashes=hashes,
                            outputs=outputs,
                        )
                        del im
                        if review.get("stamp") != stamp:
                            raise ValueError("订单、画幅、渠道或复核区域有变化，请重验")
                        folder = root / c
                        name = f"{c}-{n:03}.jpg"
                        thumb = f"{c}-{n:03}-small.jpg"
                        image.save(folder / name, "JPEG", quality=_SPECS[c][2], subsampling=0)
                        row = {"name": name, "thumb": thumb, "nameSize": list(image.size)}
                        image.thumbnail((320, 320))
                        image.save(folder / thumb, "JPEG", quality=85)
                        row["thumbSize"] = list(image.size)
                        for key in ("name", "thumb"):
                            file = folder / row[key]
                            row[key + "Hash"] = digest(file)
                            row[key + "Bytes"] = file.stat().st_size
                            bundles[c].write(file, file.name)
                        manifest[c].append(row)
                        del image
        archives = {
            c: {
                "bytes": (root / (c + ".zip")).stat().st_size,
                "sha256": digest(root / (c + ".zip")),
            }
            for c in channels
        }
        if _verified(root, manifest, None, _lane(p, files, len(checks))):
            raise ValueError("输出或压缩包回读失败")
        with studio._project_writer(p):
            if _binding(p, req)[2] != r["identity"] or _book(p) != book or _blocking(r):
                raise ValueError("授权或项目变化，未生成副本")
            target = p / ("dispatch-" + bid)
            if target.exists() or target.is_symlink():
                raise ValueError("输出目录冲突")
            root.rename(target)
            try:
                r["batch"] = {"id": bid, "files": manifest, "archives": archives}
                r["events"].append({"type": "generated", "time": _now().isoformat()})
                _store(p, book)
            except BaseException:
                target.rename(root)
                raise
    return {**_summary(order, r), "directory": str(target)}


def _folder(p, r):
    batch = r["batch"]
    if not batch or not re.fullmatch("[0-9a-f]{32}", batch["id"]):
        raise ValueError("尚未生成交付副本")
    prefix = ".retained-" if batch.get("quarantined") else "dispatch-"
    return p / (prefix + batch["id"])


def _impact(p, order, r):
    batch = r["batch"]
    if not batch:
        raise ValueError("尚未生成本机副本")
    root = _folder(p, r)
    if root.resolve() != root or not root.is_dir():
        raise ValueError("本机副本目录缺失或包含链接")
    signatures = []
    channels = {}
    expected = set()
    for c, rows in batch["files"].items():
        if c not in _SPECS:
            raise ValueError("交付清单异常")
        expected.update((c, c + ".zip"))
        folder = root / c
        names = {
            f"{c}-{i:03}{suffix}.jpg" for i in range(1, len(rows) + 1) for suffix in ("", "-small")
        }
        if (
            folder.is_symlink()
            or not folder.is_dir()
            or {f.name for f in folder.iterdir()} != names
        ):
            raise ValueError("目录缺失、包含链接或额外文件，请先核验")
        sizes = {"images": len(rows), "thumbs": len(rows), "archives": 1, "bytes": 0}
        for path in [root / (c + ".zip"), *(folder / name for name in sorted(names))]:
            if path.is_symlink() or not path.is_file():
                raise ValueError("副本缺失或包含链接，请先核验")
            stat = path.stat()
            signatures.append(_signature(stat))
            sizes["bytes"] += stat.st_size
        channels[c] = sizes
    if {path.name for path in root.iterdir()} != expected:
        raise ValueError("目录含缺失或额外文件，请先核验")
    return {
        "channels": channels,
        "total": {
            k: sum(x[k] for x in channels.values())
            for k in ("images", "thumbs", "archives", "bytes")
        },
        "held": [k for k in ("hold", "complaint") if r[k]],
        "eligible": _summary(order, r)["quarantine"],
        "isolated": bool(batch.get("quarantined")),
        "confirmation": token(order, r, signatures),
    }


def _report(p, r):
    from pixcull.dispatch_verify import verify

    batch = r["batch"]
    sent = sorted({c for e in r["events"] if e["type"] == "handoff" for c in e["channels"]})
    report = {
        "schema": "pixcull.dispatch.audit.v2",
        "batch": batch["id"] if batch else None,
        "channels": {c: len(rows) for c, rows in batch["files"].items()} if batch else {},
        "expected": {},
        "differences": [],
        "results": {},
        "distributed": sent,
        "revoked": r["revoked"],
        "isolated": bool(batch and batch.get("quarantined")),
        "events": [
            {k: e[k] for k in ("type", "time", "channels", "enabled") if k in e}
            for e in r["events"]
        ],
        "withdrawalDraft": (
            "请停止使用并核对已接收的下列交付版本。批次 "
            + batch["id"]
            + "，渠道 "
            + "、".join(sent)
            + "。请反馈处理结果。"
        )
        if sent and r["revoked"]
        else None,
    }
    if batch:
        for c, rows in batch["files"].items():
            report["expected"][c] = {
                "frames": [
                    {
                        label: {"sha256": row[key + "Hash"], "bytes": row.get(key + "Bytes")}
                        for label, key in (("image", "name"), ("thumb", "thumb"))
                    }
                    for row in rows
                ],
                "archive": batch.get("archives", {}).get(c),
            }
        try:
            report.update(verify(report, _folder(p, r)))
        except (ValueError, OSError, RuntimeError):
            report["differences"] = ["missing"]
    return report


def _transition(p, req, book, order, r):
    mode = req.get("mode")
    event = {"type": mode, "time": _now().isoformat()}
    if mode == "revoke" and not r["revoked"]:
        r["revoked"] = True
    elif (
        mode in ("hold", "complaint")
        and type(req.get("enabled")) is bool
        and req["enabled"] != r[mode]
    ):
        r[mode] = req["enabled"]
        event["enabled"] = r[mode]
    elif mode in ("handoff", "received", "rework") and r["batch"]:
        channels = req.get("channels")
        evidence = req.get("evidence")
        if (
            not isinstance(channels, list)
            or not channels
            or any(c not in r["channels"] for c in channels)
            or len(set(channels)) != len(channels)
            or not isinstance(evidence, str)
            or not evidence.strip()
            or len(evidence) > 160
            or not evidence.isprintable()
        ):
            raise ValueError("请指定本单渠道并填写本次凭据编号")
        if mode == "handoff" and (
            _blocking(r)
            or _verified(
                _folder(p, r),
                r["batch"]["files"],
                r["batch"].get("archives"),
                _lane(p, {}, _summary(order, r)["count"]),
            )
            or _blocking(r)
            or _book(p) != book
        ):
            raise ValueError("授权或输出异常，不能登记新交接")
        for c in channels:
            prior = next(
                (e["type"] for e in reversed(r["events"]) if c in e.get("channels", [])),
                "generated",
            )
            if (
                (mode == "handoff" and prior != "generated")
                or (mode == "received" and prior != "handoff")
                or (mode == "rework" and prior not in ("handoff", "received"))
            ):
                raise ValueError("请先核对该渠道的交接、签收和返工顺序")
        event.update(channels=channels, evidence=evidence.strip())
        if mode == "rework":
            r["complaint"] = True
    elif mode == "quarantine" and _summary(order, r)["quarantine"]:
        root = _folder(p, r)
        confirmation = req.get("impact")
        if confirmation != _impact(p, order, r)["confirmation"]:
            raise ValueError("请重新检查隔离影响再确认")
        if _verified(
            root,
            r["batch"]["files"],
            r["batch"].get("archives"),
            _lane(p, {}, _summary(order, r)["count"]),
        ):
            raise ValueError("存在变更或额外文件，未移动")
        if confirmation != _impact(p, order, r)["confirmation"] or _book(p) != book:
            raise ValueError("复核期间副本或订单已变化，未移动")
        r["batch"]["quarantined"] = True
        dest = _folder(p, r)
        if dest.exists() or dest.is_symlink():
            raise ValueError("隔离目录已存在")
        root.rename(dest)
        try:
            r["events"].append(event)
            _store(p, book)
        except BaseException:
            dest.rename(root)
            raise
        return
    else:
        raise ValueError("操作不可用，请核对保留期限、法律保留和投诉状态")
    r["events"].append(event)
    _store(p, book)


def _current(p, req):
    book = _book(p)
    order = req.get("order")
    if (
        not isinstance(order, str)
        or order not in book
        or req.get("ticket") != token(order, book[order])
    ):
        raise ValueError("交付记录已变化，请刷新再试")
    return book, order, book[order]


def handle(req):
    action = req["action"]
    p = studio._project(req["id"])
    if action == "dispatchList":
        return {"orders": [_summary(k, v) for k, v in _book(p).items()]}
    if (
        action in ("dispatchCreate", "dispatchRecord", "dispatchGenerate")
        and req.get("confirm") is not True
    ):
        raise ValueError("请确认本次操作")
    if action in ("dispatchCreate", "dispatchRecord"):
        with studio._project_writer(p):
            if action == "dispatchCreate":
                book = _book(p)
                _, _, identity = _binding(p, req)
                record = _contract(req, book, identity)
                order = req["order"]
                book[order] = record
                _store(p, book)
            else:
                book, order, record = _current(p, req)
                _transition(p, req, book, order, record)
            return _summary(order, record)
    if not _GATE.acquire(blocking=False):
        raise ValueError("另一个交付任务进行中")
    try:
        book, order, r = _current(p, req)
        if action in ("dispatchAudit", "dispatchImpact"):
            result = _report(p, r) if action == "dispatchAudit" else _impact(p, order, r)
            if _book(p).get(order) != r:
                raise ValueError("交付记录已变化，请重新核验")
            return result
        if _blocking(r) or r["batch"]:
            raise ValueError(_blocking(r) or "该单已生成，请另建订单")
        s, files, identity = _binding(p, req)
        if identity != r["identity"]:
            raise ValueError("订单范围或画幅有变化，请重新核对")
        if action in ("dispatchProof", "dispatchGuide"):
            channel, i = req.get("channel"), req.get("index")
            if type(i) is not int or i not in files:
                raise ValueError("照片不在授权渠道内")
            with _lane(p, {i: files[i]}, 1)():
                if _book(p).get(order) != r or _blocking(r):
                    raise ValueError("订单授权已变化，请重验")
                if action == "dispatchGuide":
                    image, _ = _render(p, s, files, r, channel, i, {})
                    previews = {"before": _preview(image), "size": list(image.size)}
                else:
                    image, safe, stamp = _photo(
                        p, s, files, r, channel, i, req.get("boxes"), order=order, hashes={}
                    )
                    previews = {"before": _preview(image), "after": _preview(safe), "stamp": stamp}
            if _blocking(r) or _book(p) != book or _binding(p, req)[2] != identity:
                raise ValueError("授权或原片已变化，请重验")
            return previews
        if action == "dispatchGenerate":
            return _generate(p, req, book, order, r, s, files)
        raise ValueError("无效的交付操作")
    finally:
        _GATE.release()
