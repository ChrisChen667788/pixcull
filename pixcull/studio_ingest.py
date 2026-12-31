"""Explicit, resumable photo-card copies. Never use a writable file handle on a source."""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import threading
import time
from collections import OrderedDict, defaultdict
from pathlib import Path

from pixcull import studio
from pixcull import studio_cards as cards
from pixcull.studio_delivery import _key, _name
from pixcull.studio_field import _signature
from pixcull.studio_proof import digest, token

_LOCK = threading.Lock()
_PLANS = OrderedDict()
_AUX = {".xmp", ".aae", ".dop", ".pp3"}


def _path(value):
    if (
        not isinstance(value, str)
        or not value.strip()
        or not Path(value).expanduser().is_absolute()
    ):
        raise ValueError("请选择已有的绝对目录")
    path = Path(value).expanduser()
    if not path.is_dir() or path.resolve() != path:
        raise ValueError("目标目录不存在或包含链接")
    return path


def _rows(check):
    # Only adjacent companions of an inventoried exposure are eligible.
    names = set()
    parents = defaultdict(set)
    entries = []
    for item, row in zip(check.items, check.rows, strict=True):
        path = check.root / item["name"]
        names.add(_key(item["name"]))
        parents[path.parent].update((_key(path.name), _key(path.stem)))
        entries.append(
            {
                "file": item["name"],
                "size": item["size"],
                "hash": row["digest"],
                "source": row["signature"],
                "sidecar": False,
            }
        )
    for parent, stems in parents.items():
        for path in sorted(parent.iterdir()):
            if path.suffix.lower() not in _AUX or _key(path.stem) not in stems:
                continue
            name = _name(path.relative_to(check.root).as_posix())
            if _key(name) in names or path.resolve() != path or not path.is_file():
                raise ValueError("伴随文件含链接或同名冲突，未复制")
            names.add(_key(name))
            before = path.stat()
            fingerprint = digest(path)
            if _signature(path.stat()) != _signature(before):
                raise ValueError("伴随文件正在更新，请稍后重试")
            entries.append(
                {
                    "file": name,
                    "size": before.st_size,
                    "hash": fingerprint,
                    "source": _signature(before),
                    "sidecar": True,
                }
            )
    return sorted(entries, key=lambda r: _key(r["file"]))


def _exposures(rows):
    """Group within a directory only. Keep the existing manifest and resume keys stable."""
    bucket = defaultdict(list)
    direct = {}
    for n, row in enumerate(rows):
        if not row["sidecar"]:
            name = row["file"]
            bucket[_key(str(Path(name).with_suffix("")))].append(n)
            direct[_key(name)] = n
    originals = {k: tuple(v) for k, v in bucket.items()}
    related = {}
    for n, row in enumerate(rows):
        if not row["sidecar"]:
            continue
        stem = _key(str(Path(row["file"]).with_suffix("")))
        exact = direct.get(stem)
        if exact is not None:
            if stem in originals:
                raise ValueError("伴随文件同时匹配文件名和另一组主文件，请先核对命名")
            group = _key(str(Path(rows[exact]["file"]).with_suffix("")))
            related[n] = (exact,)
        else:
            group = stem
            related[n] = originals[group]
        bucket[group].append(n)
    return list(bucket.values()), related


def _page(plan, start):
    groups, rows = plan["groups"], plan["rows"]
    if type(start) is not int or not 0 <= start < len(groups) or start % 8:
        raise ValueError("拍摄组页码无效，请重新预演")
    page = []
    for group in groups[start : start + 8]:
        page.append(
            [
                {
                    "file": rows[i]["file"],
                    "related": [rows[j]["file"] for j in plan["related"].get(i, ())],
                }
                for i in group
            ]
        )
    return {"total": len(groups), "start": start, "events": page}


def _check_source(check, row, full=False):
    path = check.root / row["file"]
    if (
        path.resolve() != path
        or not path.is_file()
        or _signature(path.stat()) != row["source"]
        or full
        and digest(path) != row["hash"]
    ):
        raise ValueError("来源已变化，请重新预检。已有副本将保留。")
    return path


def _safe(root, row):
    path = root / "media" / row["file"]
    if path.resolve() != path or len(os.fsencode(path)) >= 1024:
        raise ValueError("目标路径过长或含链接，未覆盖")
    return path


def _inspect_media(root, rows):
    """An otherwise valid manifest must not vouch for unrelated material."""
    media = root / "media"
    if media.is_symlink() or media.exists() and not media.is_dir():
        raise ValueError("媒体目录不是独立目录，未通过回读")
    if not media.exists():
        return
    allowed = {row["file"] for row in rows}
    parents = {str(path) for name in allowed for path in Path(name).parents}
    volume = root.stat().st_dev

    def denied(_):
        raise ValueError("副本目录无法完整读取")

    for parent, dirs, files in os.walk(media, onerror=denied):
        for name in dirs + files:
            path = Path(parent) / name
            relative = path.relative_to(media).as_posix()
            if path.is_symlink() or path.stat().st_dev != volume:
                raise ValueError("媒体目录含链接或其他卷，请检查副本")
            if path.is_dir() and relative in parents:
                continue
            if relative not in allowed or not path.is_file():
                raise ValueError("媒体目录含清单外文件或目录，已保留。请移出后重新回读。")
            if path.stat().st_nlink != 1:
                raise ValueError("副本与其他文件共用存储链接，请使用独立副本")


def _read_target(directory, entry):
    path = _safe(directory, entry)
    if not path.exists():
        return False
    if not path.is_file() or path.stat().st_size != entry["size"] or digest(path) != entry["hash"]:
        raise ValueError(f"副本不符 · {entry['file']}，已保留文件")
    return True


def _identity(path):
    s = path.stat()
    return s.st_dev, s.st_ino


def _available(target):
    base = target["base"]
    if base.resolve() != base or not base.is_dir() or _identity(base) != target["identity"]:
        raise ValueError("目标卷已离线或更换，请重新预演")
    root = target["root"]
    if root.resolve() != root or (root.exists() and not root.is_dir()):
        raise ValueError("批次目录已变化或含链接")
    if root.exists():
        receipt = root / "batch.json"
        if (
            receipt.resolve() != receipt
            or not receipt.is_file()
            or receipt.stat().st_size != len(target["receipt"])
            or receipt.read_bytes() != target["receipt"]
        ):
            raise ValueError("此目录没有匹配的入库记录，拒绝覆盖")
    return root


def _allocation_unit(base):
    try:
        info = os.statvfs(base)
        return info.f_frsize or info.f_bsize or 4096
    except (AttributeError, OSError):
        return 4096


def _target(base, folder, manifest, rows, role, groups):
    identity = _identity(base)
    root = base / folder
    receipt = studio._json(
        {
            "schema": "pixcull.card-batch.v1",
            "source": manifest,
            "count": len(rows),
            "role": role,
            "target": token(identity),
        }
    )
    target = {
        "root": root,
        "base": base,
        "identity": identity,
        "receipt": receipt,
        "role": role,
        "done": 0,
        "pending": [],
        "remaining": 0,
        "issue": "",
        "verified": False,
    }
    _available(target)
    _inspect_media(root, rows)
    largest = padding = 0
    unit = target["unit"] = _allocation_unit(base)
    for n in (i for group in reversed(groups) for i in reversed(group)):
        row = rows[n]
        if _read_target(root, row):
            target["done"] += 1
        else:
            largest = max(largest, row["size"])
            padding += -row["size"] % unit
            target["pending"].append((n, largest, padding))
            target["remaining"] += row["size"]
    return target


def _capacity(target, rows):
    if target.get("issue"):
        return {"role": target["role"], "issue": target["issue"], "ready": False, "verified": False}
    try:
        root = _available(target)
        free = shutil.disk_usage(target["base"]).free
        todo = target["pending"]
        size = target["remaining"]
        # One staging file becomes its final inode. Budget filesystem allocation
        # rounding and an explicit metadata reserve, not two full image copies.
        padding = todo[-1][2] if todo else 0
        reserve = 8 * 1024**2 + len(todo) * max(8192, target["unit"]) + padding if todo else 0
        return {
            "role": target["role"],
            "directory": str(root),
            "free": free,
            "remaining": size,
            "reserve": reserve,
            "unit": target["unit"],
            "padding": padding,
            "required": size + reserve,
            "deficit": max(0, size + reserve - free),
            "largest": todo[-1][1] if todo else 0,
            "done": target["done"],
            "ready": free >= size + reserve,
            "issue": "目标可用空间不足" if free < size + reserve else target.get("recheck", ""),
            "verified": target["verified"] and not todo and root.is_dir(),
        }
    except (ValueError, OSError) as exc:
        return {
            "role": target["role"],
            "issue": str(exc) if isinstance(exc, ValueError) else "目标卷不可读取",
            "ready": False,
            "verified": False,
        }


def _view(plan):
    rows = plan["rows"]
    status = [_capacity(t, rows) for t in plan["targets"]]
    devices = {t["identity"][0] for t in plan["targets"] if "identity" in t}
    return {
        "batch": plan["batch"],
        "origin": plan["origin"],
        "stamp": plan["stamp"],
        "targets": status,
        "count": len(rows),
        "bytes": plan["bytes"],
        "companions": plan["companions"],
        "separate": len(devices) == 2,
        "dual": len(devices) == 2 and all(t["verified"] for t in status),
    }


def _plan(req, check):
    roll, camera = req.get("roll"), req.get("camera")
    if not all(
        isinstance(s, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,28}", s) for s in (roll, camera)
    ):
        raise ValueError("卡号与机位请使用 1–28 位英数、连字符或下划线")
    cards.verify(req["ticket"], check.root, studio._inventory(studio._walk(check.root)))
    rows = _rows(check)
    groups, related = _exposures(rows)
    manifest = token("roll-v1", check.medium.volume, check.medium.directory, rows, roll, camera)
    folder = f"PixCull-{roll}-{camera}-{manifest[:16]}"
    targets = []
    valid = []
    for role in ("main", "backup"):
        if role == "backup" and not req.get(role):
            continue
        try:
            base = _path(req.get(role))
            if (
                base == check.root
                or base in check.root.parents
                or check.root in base.parents
                or check.medium.volume
                and base.stat().st_dev == check.root.stat().st_dev
            ):
                raise ValueError("源卡与目标目录不能重叠或同属一张存储卡")
            if any(
                base == other or base in other.parents or other in base.parents for other in valid
            ):
                raise ValueError("主存与备份目录不能相同或嵌套")
            valid.append(base)
            target = _target(base, folder, manifest, rows, role, groups)
        except (OSError, ValueError) as exc:
            target = {
                "role": role,
                "issue": str(exc) if isinstance(exc, ValueError) else "目录不可读",
            }
        targets.append(target)
    key = token(req["ticket"], manifest, [(t.get("identity"), str(t.get("base"))) for t in targets])
    plan = {
        "check": check,
        "rows": rows,
        "targets": targets,
        "stamp": key,
        "batch": folder,
        "inputs": {k: req.get(k, "") for k in ("main", "backup", "roll", "camera")},
        "origin": {
            **check.medium.public(),
            "label": check.root.parts[2]
            if check.root.parts[1:2] == ("Volumes",) and len(check.root.parts) > 2
            else check.root.name,
            "roll": roll,
            "camera": camera,
        },
        "groups": groups,
        "related": related,
        "bytes": sum(r["size"] for r in rows),
        "companions": sum(r["sidecar"] for r in rows),
    }
    _PLANS[key] = plan
    while len(_PLANS) > 4:
        _PLANS.popitem(last=False)
    return _view(plan) | {"page": _page(plan, 0)}


def _flush(folder):
    fd = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _prepare(target):
    root = _available(target)
    if not root.exists():
        with tempfile.TemporaryDirectory(
            dir=target["base"], prefix=".pixcull-ingest-"
        ) as temporary:
            stage = Path(temporary) / "new"
            stage.mkdir(mode=0o700)
            with (stage / "batch.json").open("xb") as stream:
                stream.write(target["receipt"])
                stream.flush()
                os.fsync(stream.fileno())
            _flush(stage)
            if _available(target).exists():
                raise ValueError("目标目录已存在，请重新预演")
            stage.rename(root)
            _flush(root.parent)
    return _available(target)


def _copy(check, target, row):
    source = _check_source(check, row)
    root = _prepare(target)
    dst = _safe(root, row)
    dst.parent.mkdir(parents=True, exist_ok=True)
    if _read_target(root, row):
        return
    with tempfile.NamedTemporaryFile(dir=root, prefix=".pixcull-part-") as work:
        with source.open("rb") as stream:
            shutil.copyfileobj(stream, work, length=1024**2)
        work.flush()
        os.fsync(work.fileno())
        if digest(Path(work.name)) != row["hash"]:
            raise ValueError("暂存内容与来源不一致，请重新预检")
        _check_source(check, row)
        cards._guard(check)
        _available(target)
        _safe(root, row)
        os.link(work.name, dst)
        _flush(dst.parent)
    if not _read_target(root, row):
        raise ValueError("目标文件尚未写入")


def _verify(check, target, rows):
    target["verified"] = False
    cards._guard(check, probe=True)
    root = _available(target)
    if not root.exists():
        raise ValueError("未找到入库目录")
    if studio._inventory(studio._walk(check.root)) != check.items or _rows(check) != rows:
        raise ValueError("源卡内容已变化，请重新预检")
    seen = []
    for row in rows:
        _check_source(check, row, full=True)
        if not _read_target(root, row):
            raise ValueError("副本缺失 · " + row["file"])
        seen.append(_signature(_safe(root, row).stat()))
    _available(target)
    for row, signature in zip(rows, seen, strict=True):
        _check_source(check, row)
        if signature != _signature(_safe(root, row).stat()):
            raise ValueError("复核期间目标已更改")
    _inspect_media(root, rows)
    proof = studio._json(
        {"batch": token(target["receipt"].hex()), "files": [(r["file"], r["hash"]) for r in rows]}
    )
    path = root / "verified.json"
    if (
        path.is_symlink()
        or path.exists()
        and (not path.is_file() or path.stat().st_size != len(proof) or path.read_bytes() != proof)
    ):
        raise ValueError("目标凭据冲突，未覆盖")
    if not path.exists():
        with tempfile.NamedTemporaryFile(dir=root) as f:
            f.write(proof)
            f.flush()
            os.fsync(f.fileno())
            os.link(f.name, path)
            _flush(root)
    target.pop("recheck", None)
    target["proof"] = proof
    target["signatures"] = seen
    target["verified"] = True


def _current(target, rows):
    try:
        directory = _available(target)
        proof = directory / "verified.json"
        _inspect_media(directory, rows)
        return (
            not proof.is_symlink()
            and proof.is_file()
            and proof.stat().st_size == len(target["proof"])
            and proof.read_bytes() == target["proof"]
            and all(
                _signature(_safe(directory, r).stat()) == s
                for r, s in zip(rows, target["signatures"], strict=True)
            )
        )
    except (ValueError, OSError):
        return False


def _queue(plan, req):
    """Remember only the user's ordering. A stored item never authorizes a write."""
    owner = plan["check"].owner
    writing = req.get("operation", "list") != "list"
    if writing:
        if req.get("confirm") is not True:
            raise ValueError("请刷新后重新确认任务顺序")
        owner.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Independent local servers share the queue, even when copying different cards.
    with studio._project_writer(owner, enabled=writing):
        return _queue_snapshot(plan, req, owner / "ingest-queue.json")


def _queue_snapshot(plan, req, path):
    if path.is_symlink() or path.resolve() != path:
        raise ValueError("任务列路径不安全")
    entries = []
    if path.exists():
        if not path.is_file() or path.stat().st_size > 65536:
            raise ValueError("任务列不可读，已保留")
        entries = studio._load(path)
        if (
            not isinstance(entries, list)
            or len(entries) > 80
            or any(
                not isinstance(row, dict)
                or set(row) != {"key", "batch", "role", "paused"}
                or not isinstance(row["batch"], str)
                or not re.fullmatch(r"PixCull-[a-zA-Z0-9_-]{1,80}", row["batch"])
                or not isinstance(row["key"], str)
                or not re.fullmatch("[0-9a-f]{64}", row["key"])
                or row["role"] not in ("main", "backup")
                or type(row["paused"]) is not bool
                for row in entries
            )
            or len({r["key"] for r in entries}) != len(entries)
        ):
            raise ValueError("任务列格式不符，未覆盖")
    current = {
        token(plan["batch"], t["role"], t["identity"]): t["role"]
        for t in plan["targets"]
        if "identity" in t
    }
    action = req.get("operation", "list")
    if action != "list":
        if req.get("version") != token(entries) or req.get("confirm") is not True:
            raise ValueError("请刷新后重新确认任务顺序")
        key = req.get("key")
        entry = next((r for r in entries if r["key"] == key), None)
        if action == "append":
            keys = key if isinstance(key, list) else [key]
            if (
                not 1 <= len(keys) <= len(current)
                or any(not isinstance(k, str) or k not in current for k in keys)
                or len(set(keys)) != len(keys)
                or any(r["key"] in keys for r in entries)
                or len(entries) + len(keys) > 80
            ):
                raise ValueError("任务重复、计划不匹配或已达 80 项")
            entries.extend(
                {"key": k, "batch": plan["batch"], "role": current[k], "paused": False}
                for k in keys
            )
        elif not entry:
            raise ValueError("任务已不存在")
        elif action == "first":
            entries.remove(entry)
            entries.insert(0, entry)
        elif action in ("pause", "resume"):
            entry["paused"] = action == "pause"
        elif action == "remove":
            entries.remove(entry)
        else:
            raise ValueError("未知的入库排序操作")
        cards._guard(plan["check"])
        studio._write(path, studio._json(entries))
    # Verification belongs to the current live plan. Reopening requires a fresh readback.
    verified = {target["role"] for target in plan["targets"] if target.get("verified")}
    first = next(
        (r["key"] for r in entries if not r["paused"] and current.get(r["key"]) not in verified),
        None,
    )
    return {"entries": entries, "current": current, "version": token(entries), "next": first}


def _queue_pause(plan, role):
    queue = _queue(plan, {})
    for row in queue["entries"]:
        if queue["current"].get(row["key"]) == role:
            if row["paused"]:
                return "queue"
            if queue["next"] != row["key"]:
                return "priority"
    return None


def handle(req):
    if not _LOCK.acquire(blocking=False):
        raise ValueError("入库正在进行，请稍后再试")
    try:
        root = Path(req["folder"]).expanduser().resolve(strict=True)
        check = cards._find(req.get("ticket"), root)
        if req["action"] == "ingestPlan":
            return _plan(req, check)
        stamp = req.get("stamp")
        plan = _PLANS.get(stamp) if isinstance(stamp, str) else None
        if not plan or plan["check"] is not check:
            raise ValueError("复制计划过期，请重新预演")
        if any(k in req and req[k] != value for k, value in plan["inputs"].items()):
            raise ValueError("卡号、机位或目标已变化，请重新预演")
        cards._guard(check)
        rows = plan["rows"]
        if req["action"] == "ingestGroups":
            return _page(plan, req.get("start"))
        delay = 0
        if req["action"] == "ingestQueue":
            return _queue(plan, req)
        if req["action"] != "ingestStatus":
            target = next((t for t in plan["targets"] if t["role"] == req.get("role")), None)
            if not target or not _capacity(target, rows)["ready"]:
                raise ValueError("目标不可用或可用容量不足")
            if req.get("confirm") is not True:
                raise ValueError("请明确确认入库目标")
            if not target["verified"] and (reason := _queue_pause(plan, target["role"])):
                return _view(plan) | {"pausedBy": reason}
            if req["action"] == "ingestVerify":
                _verify(check, target, rows)
            else:
                if type(req.get("done")) is not int or req["done"] != target["done"]:
                    raise ValueError("复制进度已变化，请重新预演")
                if target["pending"]:
                    n = target["pending"][-1][0]
                    bulky = len(rows) >= 64 or plan["bytes"] >= 256 * 1024**2
                    if bulky and studio.budget.suspend_analysis(check.owner):
                        return _view(plan) | {"pausedBy": "pressure"}
                    started = time.monotonic()
                    _copy(check, target, rows[n])
                    if bulky and len(target["pending"]) > 1:
                        elapsed = int((time.monotonic() - started) * 1000)
                        delay = studio.rest_ms(studio.budget.status(check.owner)["reason"], elapsed)
                    target["pending"].pop()
                    target["remaining"] -= rows[n]["size"]
                    target["done"] += 1
        completed = all(not t.get("pending") for t in plan["targets"])
        for t in plan["targets"]:
            if (
                t.get("verified")
                and (req["action"] != "ingestStep" or completed)
                and not _current(t, rows)
            ):
                t["verified"] = False
                t["recheck"] = "副本或凭据变化，请逐文件重新回读。"
        return _view(plan) | {"restMs": delay}
    finally:
        _LOCK.release()
