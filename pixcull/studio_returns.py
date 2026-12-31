"""Read only the returns folder of an existing, verified stack. No editor integrations."""

import io
import json
import os
import shutil
import tempfile
import uuid
from collections import Counter
from pathlib import Path

from PIL import Image, ImageCms

from pixcull.studio_delivery import _key, _name
from pixcull.studio_field import _signature
from pixcull.studio_proof import digest, token

_FORMAT = {
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".png": "PNG",
    ".tif": "TIFF",
    ".tiff": "TIFF",
    ".psd": "PSD",
    ".psb": "PSB",
}


def _folder(root):
    folder = root / "returns"
    if folder.resolve() != folder or not folder.is_dir():
        raise ValueError("请在图层组内创建 returns 目录，不能使用链接")
    return folder


def _listing(folder):
    seen = set()
    files = {}
    for p in folder.iterdir():
        if p.name == ".DS_Store":
            continue
        if p.is_symlink() or not p.is_file() or p.resolve() != p:
            raise ValueError("回流目录仅接受单层普通文件，拒绝链接")
        key = _key(_name(p.name))
        if key in seen or len(files) >= 100:
            raise ValueError("回流文件重名或超过 100 个，请分组复核")
        files[p.name] = _signature(p.stat())
        seen.add(key)
    return files


def _info(path):
    fmt = _FORMAT.get(path.suffix.lower())
    data = {
        "name": path.name,
        "format": fmt,
        "digest": digest(path),
        "layers": None,
        "size": None,
        "profile": None,
        "readable": False,
        "compare": False,
    }
    if not fmt:
        return data
    try:
        with Image.open(path) as im:
            if im.format != fmt:
                return data
            data["size"] = list(im.size)
            data["readable"] = True
            data["compare"] = (
                fmt in ("TIFF", "PNG", "JPEG")
                and im.mode == "RGB"
                and im.getexif().get(274, 1) == 1
                and getattr(im, "n_frames", 1) == 1
            )
            if fmt in ("PNG", "JPEG"):
                data["layers"] = False
            if profile := im.info.get("icc_profile"):
                try:
                    name = ImageCms.getProfileName(
                        ImageCms.ImageCmsProfile(io.BytesIO(profile))
                    ).strip()
                    data["profile"] = name[:80] or None
                except (ImageCms.PyCMSError, ValueError, OSError):
                    pass
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        data["readable"] = data["compare"] = False
    return data


def _history(log):
    versions = []
    reference = None
    for n, rev in enumerate(log, 1):
        parent = rev.get("parent", n - 1)
        if type(parent) is not int or not 0 <= parent < n:
            raise ValueError("回流分支的基准版无效")
        before = {f["name"]: f["digest"] for f in log[parent - 1]["files"]} if parent else {}
        after = {f["name"]: f["digest"] for f in rev["files"]}
        if rev.get("picked") is not None:
            if rev["picked"] not in after:
                raise ValueError("确认稿与登记记录不符")
            reference = {"version": n, "file": rev["picked"], "digest": after[rev["picked"]]}
        versions.append(
            {
                "version": n,
                "parent": parent,
                "archive": rev.get("archive"),
                "new": sorted(after.keys() - before.keys()),
                "changed": sorted(k for k in before.keys() & after.keys() if before[k] != after[k]),
                "removed": sorted(before.keys() - after.keys()),
            }
        )
    return {"versions": versions, "lastPick": reference}


def _history_path(root, group):
    history = root.parent / (".returns-" + group + ".json")
    if history.resolve() != history or (history.exists() and not history.is_file()):
        raise ValueError("回流记录路径无效")
    return history


def _revision(history):
    return _signature(history.stat()) if history.exists() else None


def watch(root, group):
    """Metadata only. A match never authorizes a registration or repair."""
    history = _history_path(root, group)
    return token(group, _listing(_folder(root)), _revision(history))


def _check_load(large, pressured):
    if large and pressured and pressured():
        raise ValueError("系统持续繁忙，已停止大批回片检查。原件与已登记版本不变，请稍后重试")


def scan(root, doc, *, pressured=None):
    folder = _folder(root)
    listing = _listing(folder)
    history = _history_path(root, doc["group"])
    revision = _revision(history)
    large = sum((folder / name).stat().st_size for name in listing) >= 32 * 1024**2
    log = json.loads(history.read_bytes()) if history.exists() else []
    if not isinstance(log, list) or any(
        not isinstance(x, dict) or x.get("group") != doc["group"] for x in log
    ):
        raise ValueError("回流记录不属于本组")
    last = log[-1]["files"] if log else []
    files = []
    for name in sorted(listing):
        _check_load(large, pressured)
        files.append(_info(folder / name))
    if listing != _listing(folder) or revision != _revision(history):
        raise ValueError("回流文件正在变化，请等待另存完成")
    before = {f["name"]: f["digest"] for f in last}
    prior = {f["digest"] for rev in log[:-1] for f in rev["files"]}
    stems = Counter(_key(Path(f["name"]).stem) for f in files)
    copies = Counter(f["digest"] for f in files)
    expected = {tuple(layer["size"]) for layer in doc.get("layers", [])}
    changes = []
    for file in files:
        name, hashcode = file["name"], file["digest"]
        reasons = []
        if not file["readable"]:
            reasons.append("格式或内容待核")
        if hashcode in prior and before.get(name) != hashcode:
            reasons.append("曾见旧版内容")
        if any(n != name and v == hashcode for n, v in before.items()):
            reasons.append("可能另存改名")
        if stems[_key(Path(name).stem)] > 1:
            reasons.append("同名不同格式，请分开核对")
        if expected and file["size"] and tuple(file["size"]) not in expected:
            reasons.append("与源层尺寸不同，请核对裁切和批次")
        if copies[hashcode] > 1:
            reasons.append("同内容多份")
        if name in before and hashcode != before[name] and file["format"] == "JPEG":
            reasons.insert(0, "JPEG 内容变化，需复核压缩与修订")
        state = "new" if name not in before else ("same" if hashcode == before[name] else "changed")
        changes.append({**file, "state": state, "warnings": reasons})
    missing = sorted(set(before) - listing.keys())
    snapshot = {"group": doc["group"], "files": files, "reference": doc.get("reference")}
    report = {
        "files": changes,
        "missing": missing,
        "version": len(log),
        **_history(log),
        "ticket": token(snapshot, log),
        "watch": token(doc["group"], listing, revision),
        "changed": files != last,
    }
    return report, (history, log, snapshot, listing)


def register(root, work, ticket, request, *, pressured=None, before_publish=None):
    report, (history, log, snapshot, listing) = work
    if request.get("confirm") is not True or not ticket or ticket != report["ticket"]:
        raise ValueError("回流版本有变，请重新检查并确认")
    if not report["changed"] or not snapshot["files"]:
        raise ValueError("没有可登记的新版本")
    if not all(r["readable"] for r in snapshot["files"]):
        raise ValueError("存在无法核实格式的文件，请移出本组后复核")
    if listing != _listing(_folder(root)):
        raise ValueError("回流版本有变，请重新检查并确认")
    if len(log) >= 128:
        raise ValueError("已登记 128 次，请另建一组")
    from pixcull.studio import _project_writer, _write

    parent = request.get("parent", len(log))
    if type(parent) is not int or not 0 <= parent <= len(log) or (log and not parent):
        raise ValueError("请选择有效的基准版")
    picked = request.get("picked")
    if picked is not None and (not isinstance(picked, str) or picked not in listing):
        raise ValueError("请重新选择本次确认稿")
    folder = _folder(root)
    name = f"revision-{len(log) + 1:03}-{uuid.uuid4().hex[:10]}"
    archived = {**snapshot, "archive": name, "parent": parent, "picked": picked}
    # A private staging directory keeps incomplete copies out of the revision tree.
    with _project_writer(root), tempfile.TemporaryDirectory(dir=root) as tmp:

        def unchanged():
            if (
                history.resolve() != history
                or (json.loads(history.read_bytes()) if history.exists() else []) != log
                or _listing(_folder(root)) != listing
            ):
                raise ValueError("回流版本有变，请重新检查并确认")

        unchanged()
        if (
            shutil.disk_usage(root).free
            < sum((folder / k).stat().st_size for k in listing) + 512 * 1024**2
        ):
            raise ValueError("项目盘空间不足以保留本次回片，请腾出空间后重试")
        large = sum((folder / name).stat().st_size for name in listing) >= 32 * 1024**2
        for row in snapshot["files"]:
            if large and pressured and pressured():
                raise ValueError("系统持续繁忙，已撤销本次登记，保留原件和旧版")
            path = folder / row["name"]
            to = Path(tmp) / row["name"]
            with (
                os.fdopen(os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)), "rb") as src,
                to.open("xb") as dst,
            ):
                if _signature(os.fstat(src.fileno())) != listing[path.name]:
                    raise ValueError("回流内容正在更改")
                shutil.copyfileobj(src, dst, 1024 * 1024)
                dst.flush()
                os.fsync(dst.fileno())
            if digest(to) != row["digest"]:
                raise ValueError("回流副本校验不一致")
        if before_publish is not None:
            before_publish()
        unchanged()
        target = root / name
        if target.exists() or target.is_symlink():
            raise ValueError("回流分支已存在，请重试")
        Path(tmp).rename(target)
        try:
            _write(history, json.dumps([*log, archived]).encode())
        except BaseException:
            target.rename(tmp)
            raise
    complete = [*log, archived]
    return {
        **report,
        **_history(complete),
        "version": len(complete),
        "changed": False,
        "ticket": token(snapshot, complete),
        "watch": token(snapshot["group"], listing, _revision(history)),
    }


def selected(root, selection):
    if not isinstance(selection, dict) or not isinstance(selection.get("name"), str):
        raise ValueError("请重新选择回流文件")
    folder = _folder(root)
    if selection["name"] not in _listing(folder):
        raise ValueError("回流文件已移除")
    target = folder / selection["name"]
    info = _info(target)
    if not info["compare"] or info["digest"] != selection.get("digest"):
        raise ValueError("回流内容已变或无法比对，请重新检查")
    return target
