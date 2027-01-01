"""Build an isolated local review pair without bundled weights. Never publish it."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from pathlib import Path

from scripts.studio_readiness import ROOT, inspect_wheel, is_weight


def stage(root, target):
    """Use only explicit project includes and never copy an original model tree."""
    project = tomllib.loads((root / "pyproject.toml").read_text())
    for name in ("LICENSE", "pyproject.toml", project["project"]["readme"]):
        if Path(name).name != name or (root / name).resolve() != root / name:
            raise ValueError("项目元数据来源异常")
        shutil.copyfile(root / name, target / name)
    expected = {}
    for pattern in project["tool"]["hatch"]["build"]["include"]:
        if not pattern.startswith("pixcull/") or ".." in pattern.split("/"):
            raise ValueError("构建清单超出项目范围")
        for p in root.glob(pattern):
            name = p.relative_to(root).as_posix()
            if is_weight(name) or name.startswith("pixcull/models/"):
                continue
            if (
                not p.is_file()
                or p.resolve() != p
                or p.suffix.lower()
                not in {
                    ".py",
                    ".json",
                    ".yaml",
                    ".j2",
                    ".css",
                    ".js",
                    ".html",
                    ".txt",
                    ".tsv",
                    ".jpg",
                    ".woff2",
                    ".svg",
                    ".png",
                }
            ):
                raise ValueError("出现未经核对的包文件")
            dest = target / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, dest)
            expected[name] = hashlib.sha256(dest.read_bytes()).hexdigest()
    return expected


def verify_pair(wheel, sdist, expected):
    if not expected or any(is_weight(name) for name in expected):
        raise ValueError("无权重构建清单异常")
    receipt = inspect_wheel(wheel)
    record = receipt["archiveRecord"]
    if not record["present"] or record["mismatched"] or receipt["assets"] != expected:
        raise ValueError("wheel 内容或 RECORD 与清单不符")
    source = {}
    allowed = set(expected) | {"PKG-INFO", "README-PYPI.md", "LICENSE", "pyproject.toml"}
    with tarfile.open(sdist, "r:gz") as archive:
        for entry in archive:
            prefix, _, name = entry.name.partition("/")
            if (
                prefix != "pixcull-" + receipt["version"]
                or not entry.isfile()
                or name in source
                or name not in allowed
            ):
                raise ValueError("源码包有额外内容或路径异常")
            with archive.extractfile(entry) as stream:
                source[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    if any(source.get(k) != digest for k, digest in expected.items()):
        raise ValueError("源码包与无权重清单不符")
    return {
        "profile": "no-bundled-weights",
        "wheel": receipt["sha256"],
        "sdist": hashlib.sha256(sdist.read_bytes()).hexdigest(),
        "packageFiles": len(expected),
        "bundledModels": 0,
        "release": False,
    }


def build(destination):
    if destination.exists() or destination.is_symlink():
        raise ValueError("请使用新的输出目录")
    with tempfile.TemporaryDirectory(dir=destination.parent) as private:
        root = Path(private).resolve()
        src, out = root / "src", root / "out"
        src.mkdir()
        expected = stage(ROOT, src)
        subprocess.run(
            [sys.executable, "-I", "-m", "build", "--no-isolation", "--outdir", str(out)],
            cwd=src,
            env={**os.environ, "PIP_NO_INDEX": "1", "UV_OFFLINE": "1"},
            check=True,
        )
        (wheel,) = out.glob("*.whl")
        (sdist,) = out.glob("*.tar.gz")
        proof = verify_pair(wheel, sdist, expected)
        (out / "profile.json").write_text(json.dumps(proof, indent=2) + "\n")
        destination.mkdir()
        for p in (wheel, sdist, out / "profile.json"):
            p.rename(destination / p.name)
        return proof


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    print(json.dumps(build(parser.parse_args().destination), indent=2))
