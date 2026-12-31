"""Compare local PixCull wheels and produce a private release-review checklist."""

from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import io
import json
import stat
import sys
import tomllib
import unicodedata
import zipfile
from collections import Counter
from dataclasses import asdict
from email.parser import BytesParser
from pathlib import Path

if __package__:
    from . import release_plan
else:
    # Direct use under python -I excludes the sibling roadmap reader.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        import release_plan
    finally:
        sys.path.pop(0)

ROOT = Path(__file__).resolve().parents[1]
_FAMILIES = {
    "现场摄影师": (5, 10, 11),
    "人像与合影": (6,),
    "风光与商品": (7,),
    "微距与建筑": (8,),
    "外修、剪辑与客户": (9,),
}


def inspect_wheel(path):
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        metadata = [n for n in names if n.endswith(".dist-info/METADATA")]
        if len(names) != len(set(names)) or len(metadata) != 1:
            raise ValueError("安装包含重复文件或元数据缺失")
        info = BytesParser().parsebytes(archive.read(metadata[0]))
        if info.get("Name") != "pixcull" or not info.get("Version"):
            raise ValueError("请选择带版本号的 PixCull wheel")
        assets = {}
        other = {}
        metadata_dir = metadata[0].split("/")[0]
        if metadata_dir not in ("pixcull.dist-info", f"pixcull-{info['Version']}.dist-info"):
            raise ValueError("安装包版本目录不符")
        record_path = metadata[0].removesuffix("METADATA") + "RECORD"
        records = {}
        if record_path in names:
            reader = csv.reader(io.StringIO(archive.read(record_path).decode("utf-8")), strict=True)
            for row in reader:
                if len(row) != 3 or row[0] in records:
                    raise ValueError("安装包 RECORD 清单格式或重复项异常")
                records[row[0]] = row[1:]
        mismatched = set()
        seen = set()
        for entry in archive.infolist():
            name = entry.filename
            key = unicodedata.normalize("NFC", name.removesuffix("/")).casefold()
            if (
                key in seen
                or name.split("/")[0] not in ("pixcull", metadata_dir)
                or any(part in ("", ".", "..") for part in name.removesuffix("/").split("/"))
                or "\\" in name
                or stat.S_ISLNK(entry.external_attr >> 16)
            ):
                raise ValueError("安装包目录无效或存在同名文件")
            seen.add(key)
            if entry.is_dir() or name == record_path:
                continue
            with archive.open(entry) as stream:
                digest = hashlib.file_digest(stream, "sha256")
            target = assets if name.startswith("pixcull/") else other
            target[name] = digest.hexdigest()
            if record_path in names:
                encoded = base64.urlsafe_b64encode(digest.digest()).decode().rstrip("=")
                if records.get(name) != ["sha256=" + encoded, str(entry.file_size)]:
                    mismatched.add(name)
        mismatched.update(set(records) - set(names))
        if records.get(record_path) != ["", ""]:
            mismatched.add(record_path)
        if "pixcull/studio.py" not in assets:
            raise ValueError("安装包缺少工作台")
    with path.open("rb") as stream:
        fingerprint = hashlib.file_digest(stream, "sha256").hexdigest()
    return {
        "version": info["Version"],
        "sha256": fingerprint,
        "assets": assets,
        "metadata": other,
        "archiveRecord": {
            "present": record_path in names,
            "mismatched": sorted(mismatched),
            "checked": len(assets) + len(other) if record_path in names else 0,
        },
        "packageRecord": {
            "present": record_path in names,
            "mismatched": sorted(n for n in mismatched if n.startswith("pixcull/")),
            "checked": len(assets) if record_path in names else 0,
        },
    }


def verify_tree(bundle, site_root):
    """Compare installed bytes against the wheel, without importing the target package."""
    root = site_root.resolve(strict=True)
    missing, changed = [], []
    expected = bundle["assets"] | bundle["metadata"]
    for key, digest in sorted(expected.items()):
        path = root / key
        if not path.is_file() or path.resolve() != path:
            missing.append(key)
            continue
        with path.open("rb") as file:
            if hashlib.file_digest(file, "sha256").hexdigest() != digest:
                changed.append(key)
    # Installers rewrite RECORD and add direct_url.json. Do not read or
    # disclose their local paths. Only count unexpected application files.
    extra = 0
    package = root / "pixcull"
    if package.is_dir() and not package.is_symlink():
        for path in package.rglob("*"):
            if not path.is_symlink() and (
                path.is_dir() or (path.suffix == ".pyc" and path.parent.name == "__pycache__")
            ):
                continue
            if path.relative_to(root).as_posix() not in expected:
                extra += 1
    return {
        "matches": not (missing or changed or extra),
        "checked": len(expected) - len(missing),
        "missing": missing,
        "changed": changed,
        "extra": extra,
    }


def verify_installed(bundle):
    import site
    import sysconfig
    from importlib import metadata

    root = Path(sysconfig.get_path("purelib")).resolve()
    prefix = Path(sys.prefix).resolve()
    distributions = list(metadata.distributions())
    foreign = sum(Path(d.locate_file("")).resolve() != root for d in distributions)
    versions = [d.version for d in distributions if d.name.lower() == "pixcull"]
    isolated = bool(
        sys.flags.isolated
        and not site.ENABLE_USER_SITE
        and sys.prefix != sys.base_prefix
        and root.is_relative_to(prefix)
        and not foreign
        and (prefix / "pyvenv.cfg").is_file()
        and "include-system-site-packages = false"
        in (prefix / "pyvenv.cfg").read_text().lower().splitlines()
    )
    tree = verify_tree(bundle, root)
    record = bundle["archiveRecord"]
    matches = tree["matches"] and versions == [bundle["version"]]
    return {
        "isolated": isolated,
        "distributions": len(distributions),
        "foreign": foreign,
        "python": sys.version.split()[0],
        "candidateSha256": bundle["sha256"],
        "files": tree,
        "verified": bool(matches and isolated and record["present"] and not record["mismatched"]),
    }


def compare(previous, current, *, root=ROOT):
    old, new = previous["assets"], current["assets"]
    expected = tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
    if current["version"] != expected:
        raise ValueError("候选 wheel 与开发包版本不符")
    source_paths = {p.relative_to(root).as_posix() for p in (root / "pixcull").glob("studio*.py")}
    source_paths.update(
        p.relative_to(root).as_posix()
        for p in (root / "pixcull/report/templates").glob("studio*")
        if p.suffix in {".html", ".js", ".css"}
    )
    for rel in (
        "report/serve_app.py",
        "report/studio_http.py",
        "report/templates/interface.js",
        "report/templates/interface.css",
    ):
        if (root / "pixcull" / rel).is_file():
            source_paths.add("pixcull/" + rel)
    # Also catch helpers outside studio*.py and modules omitted from the wheel.
    checks = source_paths | set(new)
    checks.update(p.relative_to(root).as_posix() for p in (root / "pixcull").rglob("*.py"))
    mismatch = []
    for key in sorted(checks):
        path = root / key
        if key not in new or not path.is_file() or path.resolve() != root.resolve() / key:
            mismatch.append(key)
            continue
        with path.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != new[key]:
                mismatch.append(key)
    weights = sorted(
        p
        for p in set(old) | set(new)
        if p.endswith((".joblib", ".tflite", ".task", ".onnx", ".safetensors"))
    )
    return {
        "previous": {k: previous[k] for k in ("version", "sha256")},
        "candidate": {k: current[k] for k in ("version", "sha256")},
        "added": sorted(set(new) - set(old)),
        "removed": sorted(set(old) - set(new)),
        "changed": sorted(p for p in set(new) & set(old) if old[p] != new[p]),
        "studioFiles": len(source_paths),
        "studioMismatch": [n for n in mismatch if n in source_paths],
        "sourceFiles": len(checks),
        "sourceMismatch": mismatch,
        "modelCount": len(weights),
        "modelChanges": [p for p in weights if old.get(p) != new.get(p)],
        "modelInventory": [
            {"asset": name, "sha256": new[name], "redistribution": "unverified"}
            for name in weights
            if name in new
        ],
        "archiveRecord": current["archiveRecord"],
        "packageRecord": current.get("packageRecord", {"present": False}),
    }


def matrix(rows, delta):
    if len(rows) != 100 or len({row.index for row in rows}) != 100:
        raise ValueError("请使用固定百项目标")
    audience = {}
    for title, generations in _FAMILIES.items():
        targets = [r for r in rows if int(r.version.split(".")[0]) in generations]
        audience[title] = {
            "counts": dict(Counter(r.status for r in targets)),
            "remaining": [r.version for r in targets if r.status != "已验收"],
        }
    pending = [r.version for r in rows if r.status != "已验收"]
    record = delta.get("archiveRecord", {})
    incomplete = not record.get("present") or record.get("mismatched")
    return {
        "packages": delta,
        "audiences": audience,
        "remaining": pending,
        "checklist": [asdict(r) for r in rows],
        "support": "未冻结"
        if pending or incomplete or delta["sourceMismatch"]
        else "待人工兼容评审",
        "release": "须独立授权",
        "modelLicenses": "需单独核查",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("previous", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument(
        "--verify-installed",
        action="store_true",
        help="在目标虚拟环境用 python -I 运行，核对安装文件与候选包",
    )
    args = parser.parse_args()
    try:
        rows = release_plan.development_batch(release_plan.targets())
        current = inspect_wheel(args.candidate)
        delta = compare(inspect_wheel(args.previous), current)
        result = matrix(rows, delta)
        record = delta["archiveRecord"]
        failed = delta["sourceMismatch"] or not record["present"] or record["mismatched"]
        if args.verify_installed:
            result["installed"] = verify_installed(current)
            if not result["installed"]["verified"]:
                failed = True
                result["support"] = "未冻结"
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return int(bool(failed))
    except (OSError, ValueError, csv.Error, zipfile.BadZipFile) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
