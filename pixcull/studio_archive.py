"""Read-only archive recovery with local records or independent transfer references."""

import hashlib
import importlib.util
import json
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from pathlib import Path

from pixcull import studio, studio_edit, studio_stack
from pixcull.studio_field import _signature
from pixcull.studio_proof import digest, token

_GATE = threading.Lock()
_SCHEMA = "pixcull.archive.1"
_RESERVE = 512 * 1024**2
_MONTH = 30 * 86400


def _registry():
    base = studio._base() / ".vault"
    base.mkdir(exist_ok=True, parents=True, mode=0o700)
    if base.resolve() != base:
        raise ValueError("本机归档索引不能使用链接")
    return base


def _store(record):
    studio._write(_registry() / (record["key"] + ".json"), studio._json(record))


def _target(req, *forbidden):
    raw = req.get("destination")
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("请填写已有的本机目标目录")
    parent = Path(raw.strip()).expanduser()
    if not parent.is_absolute() or parent.resolve() != parent or not parent.is_dir():
        raise ValueError("目标目录不存在或含有链接")
    if any(parent.is_relative_to(x) for x in (studio._base(), *forbidden)):
        raise ValueError("请选择原片、工程和已有归档之外的目录")
    return parent


def _plain(path):
    if path.resolve() != path or not path.is_file():
        raise ValueError("有文件缺失或指向链接，请重新核对")
    return path


def _focus(p, sources):
    branches = {}
    files = {}
    for proof in sorted(p.glob(".focus-*.receipt")):
        key = proof.name[7:-8]
        if not re.fullmatch("[0-9a-f]{64}", key):
            raise ValueError("图层凭据无效")
        group = p / ("focus-" + key)
        desc = _plain(group / "composition.json")
        order = [r["i"] for r in studio._load(desc)["layers"]]
        studio_stack._verify(group, sources, order, key, _plain(proof))
        names = [proof, desc, *(group / "layers").iterdir()]
        log = p / (".returns-" + key + ".json")
        if log.exists() or log.is_symlink():
            names.append(_plain(log))
            for version in studio._load(log):
                archive = version.get("archive", "")
                if not re.fullmatch(r"revision-\d{3}-[a-f0-9]{10}", archive):
                    raise ValueError("有历史回片未保存独立副本，请先补齐")
                for row in version["files"]:
                    name = row["name"]
                    if (
                        Path(name).name != name
                        or digest(_plain(group / archive / name)) != row["digest"]
                    ):
                        raise ValueError("外修版本校验失败")
                    names.append(group / archive / name)
        branches.setdefault(token(order), []).append(key)
        files.update((x.relative_to(p).as_posix(), _plain(x)) for x in names)
    return branches, files


def _snapshot(req):
    from PIL import __version__ as pillow_version

    p = studio._project(req["id"])
    with studio._LOCK:
        s = studio._load(p / "state.json")
        if (
            s["id"] != p.name
            or type(req.get("revision")) is not int
            or s["revision"] != req["revision"]
            or s["task"]
            or s.get("draft")
        ):
            raise ValueError("请结束分析、处理草稿并重新打开项目")
        studio._check_media_guard(s)
        items = studio._load(p / "inventory.json")
        stamps = {}
        sources = {i: studio._delivery_source(p, s, items, i, stamps) for i in range(len(items))}
    title = s["title"]
    rights = req.get("rights")
    if not isinstance(rights, str) or not 0 < len(rights.strip()) <= 256:
        raise ValueError("请记录授权范围或填写「未授权」")
    folders = {Path(s["root"])} if s["root"] else set()
    folders.update(Path(link["folder"]) for link in s.get("sourceLinks", {}).values())
    target = _target(req, *folders)
    for recipe in s.get("edits", {}).values():
        studio_edit.validate(recipe)
    branches, files = _focus(p, sources)
    portable = studio._snapshot(s)
    portable.pop("stepLog", None)  # Tab-scoped undo receipts never follow a project.
    portable.update({k: s[k] for k in ("mode", "title", "total", "revision", "prompt", "charged")})
    portable.update(
        root=None, task=None, history=[], archiveGroups=branches, archiveRights=rights.strip()
    )
    inventory = studio._inventory(items)
    files.update({"input/" + item["name"]: sources[i] for i, item in enumerate(items)})
    raw = any(path.suffix.lower() in studio_edit.RAW_EXTS for path in sources.values())
    files.update(
        {
            "state.json": studio._json(portable),
            "inventory.json": studio._json(inventory),
            "dependencies.json": studio._json(
                {"pillow": pillow_version, "raw": raw, "recipes": len(portable["edits"])}
            ),
            "rights.json": studio._json(
                {"scope": rights.strip(), "brief": s.get("brief"), "activeGrants": False}
            ),
        }
    )
    for name in ("review-devices.json",):
        path = p / name
        if path.exists() or path.is_symlink():
            registry = studio._load(_plain(path))
            files["evidence/" + name] = studio._json(registry)
    for n, variant in enumerate(s.get("recentExport", {}).get("variants", [])):
        folder = p / variant["folder"]
        if not folder.is_relative_to(p) or ".." in folder.parts:
            raise ValueError("成品凭据目录有变")
        proof = _plain(studio_edit.receipt_path(folder))
        if digest(proof) != variant["digest"]:
            raise ValueError("成品凭据已变更")
        files[f"evidence/render-{n}.json"] = proof
    for i in range(len(items)):
        m = p / "measurements" / f"{i}.json"
        if m.exists():
            files[f"measurements/{i}.json"] = _plain(m)
    fingerprint = _stamp(files)

    def unchanged():
        if (
            s != studio._load(p / "state.json")
            or items != studio._load(p / "inventory.json")
            or _stamp(files) != fingerprint
            or set(p.glob(".focus-*.receipt"))
            != {p / (".focus-" + key + ".receipt") for group in branches.values() for key in group}
            or any(
                (p / (".returns-" + key + ".json")).exists()
                != (".returns-" + key + ".json" in files)
                for group in branches.values()
                for key in group
            )
        ):
            raise ValueError("归档期间项目有变化，未登记，请重试")

    return title, target, files, unchanged


def _stamp(files):
    return {k: _signature(_plain(v).stat()) for k, v in files.items() if isinstance(v, Path)}


def _copy(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    fingerprint = hashlib.sha256()
    with target.open("xb") as dest:
        if isinstance(source, bytes):
            dest.write(source)
            fingerprint.update(source)
        else:
            with os.fdopen(
                os.open(_plain(source), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)), "rb"
            ) as f:
                while chunk := f.read(1024**2):
                    dest.write(chunk)
                    fingerprint.update(chunk)
        dest.flush()
        os.fsync(dest.fileno())
    actual = digest(target)
    if actual != fingerprint.hexdigest():
        raise ValueError("写入校验失败，未登记副本")
    return actual


def _space(parent, size):
    if shutil.disk_usage(parent).free < size + _RESERVE:
        raise ValueError("目标盘空间不足，需另留 512 MiB")


def _save_archive(title, parent, files, unchanged, previous=None):
    size = sum(len(v) if isinstance(v, bytes) else v.stat().st_size for v in files.values())
    _space(parent, size)
    key = uuid.uuid4().hex
    root = parent / ("PixCull-" + key)
    with tempfile.TemporaryDirectory(dir=parent, prefix=".pixcull-") as folder:
        temp = Path(folder)
        hashes = {k: _copy(source, temp / k) for k, source in files.items()}
        if previous and hashes != previous["files"]:
            raise ValueError("迁移期间来源发生变化")
        content = token(_SCHEMA, hashes)
        doc = {"schema": _SCHEMA, "files": hashes}
        _copy(studio._json(doc), temp / "manifest.json")
        unchanged()
        if root.exists() or root.is_symlink():
            raise ValueError("归档目录已存在")
        temp.rename(root)
    now = int(time.time())
    record = {
        "key": key,
        "title": title,
        "path": str(root),
        "size": size,
        "count": len(files),
        "content": content,
        "created": now,
        "full": now,
        "checked": now,
        "status": "verified",
        "from": previous["key"] if previous else None,
        "history": [],
        "cursor": 0,
    }
    _store(record)
    return _public(record)


def _public(record):
    return {**record, "due": time.time() >= record["checked"] + _MONTH}


def _manifest(record):
    root = Path(record["path"])
    file = _plain(root / "manifest.json")
    if file.stat().st_size > 64 * 1024**2:
        raise ValueError("清单过大")
    doc = studio._load(file)
    if (
        not isinstance(doc, dict)
        or doc.get("schema") != _SCHEMA
        or token(_SCHEMA, doc.get("files")) != record["content"]
    ):
        raise ValueError("与本机登记清单不符")
    files = doc["files"]
    required = {"inventory.json", "dependencies.json", "state.json", "rights.json"}
    if not isinstance(files, dict) or not required.issubset(files):
        raise ValueError("归档清单缺少必要文件")
    for name, checksum in files.items():
        if (
            not isinstance(name, str)
            or "\\" in name
            or ":" in name
            or "\0" in name
            or any(part in ("", ".", "..") for part in name.split("/"))
            or not isinstance(checksum, str)
            or not re.fullmatch(r"[0-9a-f]{64}", checksum)
        ):
            raise ValueError("归档文件名或摘要不合规")
    return doc


def _pinned_json(root, doc, name):
    file = _plain(root / name)
    if file.stat().st_size > 64 * 1024**2:
        raise ValueError("归档说明文件过大")
    raw = file.read_bytes()
    if hashlib.sha256(raw).hexdigest() != doc["files"][name]:
        raise ValueError("归档说明文件有变，请重新核对")
    return json.loads(raw)


def _check_layout(root, doc):
    state = _pinned_json(root, doc, "state.json")
    items = _pinned_json(root, doc, "inventory.json")
    if not isinstance(state, dict) or not isinstance(items, list):
        raise ValueError("缺少有效的还原信息")
    rights = _pinned_json(root, doc, "rights.json")
    if (
        not isinstance(rights, dict)
        or rights.get("activeGrants") is not False
        or not isinstance(rights.get("scope"), str)
        or not rights["scope"].strip()
        or rights["scope"] != state.get("archiveRights")
        or rights.get("brief") != state.get("brief")
    ):
        raise ValueError("授权范围与归档记录不一致")
    base_keys = {
        "mode",
        "title",
        "total",
        "revision",
        "prompt",
        "charged",
        "root",
        "task",
        "history",
        "archiveGroups",
        "archiveRights",
    }
    if (
        set(state) - set(studio._snapshot({})) - base_keys
        or base_keys - set(state)
        or not isinstance(state.get("title"), str)
        or type(state.get("revision")) is not int
        or state["revision"] < 0
    ):
        raise ValueError("归档项目结构不完整或含有未识别的字段")
    if (
        state.get("root") is not None
        or state.get("sourceLinks")
        or state.get("history")
        or state.get("task")
        or state.get("id")
        or state.get("total") != len(items)
        or studio._inventory(items) != items
    ):
        raise ValueError("归档必须是独立项目，不能含有外部来源或活动任务")
    if {"input/" + item["name"] for item in items} != {
        n for n in doc["files"] if n.startswith("input/")
    }:
        raise ValueError("归档与原片清单不符")
    if not isinstance(state.get("archiveGroups"), dict):
        raise ValueError("缺少外修分支清单")
    branches = set()
    for group in state["archiveGroups"].values():
        if not isinstance(group, list):
            raise ValueError("外修分组无效")
        for key in group:
            if (
                not isinstance(key, str)
                or not re.fullmatch(r"[0-9a-f]{64}", key)
                or key in branches
                or ".focus-" + key + ".receipt" not in doc["files"]
                or "focus-" + key + "/composition.json" not in doc["files"]
            ):
                raise ValueError("外修分支清单异常")
            branches.add(key)
    for name in doc["files"]:
        if name in {
            "state.json",
            "rights.json",
            "inventory.json",
            "dependencies.json",
        } or name.startswith("input/"):
            continue
        if re.fullmatch(
            r"evidence/(?:review-devices|render-\d+)\.json|measurements/\d+\.json", name
        ):
            continue
        match = re.fullmatch(
            r"(?:\.focus-([0-9a-f]{64})\.receipt|\.returns-([0-9a-f]{64})\.json|focus-([0-9a-f]{64})/(?:composition\.json|(?:layers|revision-\d{3}-[a-f0-9]{10})/[^/]+))",
            name,
        )
        if not match or not any(k in branches for k in match.groups()):
            raise ValueError("归档含有清单以外的工程文件")
    for recipe in state["edits"].values():
        studio_edit.validate(recipe)
    return state, items


def _register(req):
    """Require a separately retained reference, never derive it from the incoming disk."""
    value = req.get("reference")
    if not isinstance(value, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", value.strip()):
        raise ValueError("请填写从原工作台单独保存的 64 位校验码")
    root = _target(req)
    record = {"path": str(root), "content": value.strip().lower()}
    doc = _manifest(record)
    state, _ = _check_layout(root, doc)
    size = sum(_plain(root / name).stat().st_size for name in doc["files"])
    with studio._project_writer(_registry()):
        for entry in _registry().glob("*.json"):
            old = studio._load(_plain(entry))
            if old["path"] == str(root):
                if old["content"] != record["content"]:
                    raise ValueError("此目录已登记其他内容，请先核对介质")
                record = old
                break
        else:
            record.update(
                key=uuid.uuid4().hex,
                created=int(time.time()),
                count=len(doc["files"]),
                size=size,
                title=state["title"],
                history=[],
                cursor=0,
                external=True,
                status="unverified",
            )
        if not _verify(record, False, registering=True):
            raise ValueError("完整校验失败，未登记新副本")
    return _public(record)


def _recheck_restored(project, record, doc):
    with studio._project_writer(project):
        state = studio._load(_plain(project / "state.json"))
        if state.get("restored") != record["content"]:
            raise ValueError("已有同名工程，未覆盖")
        items = studio._load(_plain(project / "inventory.json"))
        if (
            state.get("sourceLinks")
            or state.get("root")
            or studio._inventory(items) != _pinned_json(Path(record["path"]), doc, "inventory.json")
        ):
            raise ValueError("已有还原项目的来源或清单已改变，保留现状")
        for item in items:
            source = studio._source(project, state, item)
            if digest(source) != doc["files"]["input/" + item["name"]]:
                raise ValueError("已有还原项目的原片内容有变，未覆盖")


def _verify(record, spot, *, registering=False):
    root = Path(record["path"])
    checked, issues = 0, []
    doc = None
    try:
        doc = _manifest(record)
        hashes = doc["files"]
        keys = sorted(hashes)
        if spot:
            n = min(len(keys), max(4, (len(keys) + 9) // 10))
            start = record["cursor"]
            keys = (keys[start:] + keys[:start])[:n]
            record["cursor"] = (start + n) % len(hashes)
        for name in keys:
            try:
                if digest(_plain(root / name)) != hashes[name]:
                    issues.append(name)
            except (OSError, ValueError):
                issues.append(name)
            checked += 1
    except (OSError, ValueError):
        issues.append("manifest.json")
    now = int(time.time())
    if issues:
        record["status"] = "isolated"
    elif not spot:
        record.update(status="verified", full=now)
    if doc and not issues and not spot:
        from PIL import __version__ as pillow_version

        dep = _pinned_json(root, doc, "dependencies.json")
        if (
            not isinstance(dep, dict)
            or type(dep.get("raw")) is not bool
            or not isinstance(dep.get("pillow"), str)
        ):
            raise ValueError("依赖清单格式不完整")
        record["dependencies"] = []
        if dep["raw"] and importlib.util.find_spec("rawpy") is None:
            record["dependencies"].append("未安装 rawpy，RAW 配方需补齐解码器")
        if dep["pillow"] != pillow_version:
            record["dependencies"].append("Pillow 版本不同，请复核渲染效果")
    record["checked"] = now
    record["history"] = (
        record["history"]
        + [
            {
                "time": now,
                "spot": spot,
                "checked": checked,
                "failed": len(issues),
                "issues": issues[:20],
            }
        ]
    )[-24:]
    if not registering or "full" in record:
        _store(record)
    if issues or record["status"] == "isolated":
        return None
    return doc


def _restore(record, doc):
    src = Path(record["path"])
    base = studio._base()
    key = token("restore", record["content"])[:32]
    project = base / key
    with studio._project_writer(_registry()):
        if project.exists() or project.is_symlink():
            if project.resolve() != project or not project.is_dir():
                raise ValueError("已有同名工程，未覆盖")
            _recheck_restored(project, record, doc)
            return {"id": key, "reused": True}
        _space(base, record["size"])
        with tempfile.TemporaryDirectory(dir=base, prefix=".restore-") as folder:
            target = Path(folder) / key
            for name, value in doc["files"].items():
                if _copy(src / name, target / name) != value:
                    raise ValueError("还原期间内容改变")
            state, items = _check_layout(target, doc)
            state.pop("stepLog", None)
            (target / "measurements").mkdir(exist_ok=True)
            for group in state["archiveGroups"].values():
                for branch in group:
                    (target / ("focus-" + branch) / "returns").mkdir()
            for item in items:
                item["sourceStamp"] = _signature(studio._source(target, state, item).stat())
            studio._write(target / "inventory.json", studio._json(items))
            studio._save(
                target,
                {
                    **state,
                    "id": key,
                    "title": state["title"] + " · 还原",
                    "restored": record["content"],
                },
            )
            target.rename(project)
    return {"id": key, "reused": False}


def handle(req):
    action = req["action"]
    if action == "archiveList":
        rows = []
        for path in _registry().glob("*.json"):
            rows.append(_public(studio._load(_plain(path))))
        return {"copies": sorted(rows, key=lambda x: x["created"], reverse=True)}
    if not _GATE.acquire(blocking=False):
        raise ValueError("正在处理另一份归档，请稍后重试")
    try:
        if req.get("confirm") is not True:
            raise ValueError("请先确认归档操作")
        if action == "archiveRegister":
            try:
                return _register(req)
            except (
                TypeError,
                KeyError,
                AttributeError,
                RecursionError,
                OSError,
                json.JSONDecodeError,
            ):
                raise ValueError("无法读取独立归档，请核对目录、权限与清单") from None
        if action == "archiveSave":
            return _save_archive(*_snapshot(req))
        key = req.get("key")
        if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{32}", key):
            raise ValueError("请选择本机登记的归档")
        record = studio._load(_plain(_registry() / (key + ".json")))
        doc = _verify(record, action == "archiveSpot")
        if action in ("archiveCheck", "archiveSpot") or not doc:
            return _public(record)
        root = Path(record["path"])
        if action == "archiveMove":
            return _save_archive(
                record["title"],
                _target(req, root),
                {name: root / name for name in doc["files"]},
                lambda: None,
                doc | {"key": key},
            )
        if action == "archiveRestore":
            return {**_restore(record, doc), "dependencies": record["dependencies"]}
        raise ValueError("未知归档操作")
    finally:
        _GATE.release()
