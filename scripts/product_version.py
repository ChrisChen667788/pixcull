"""Validate the checkout, wheel identity and release tag without importing the ML stack."""

from __future__ import annotations

import argparse
import ast
import email
import runpy
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ProductVersion = runpy.run_path(str(ROOT / "pixcull" / "product_version.py"))["ProductVersion"]


def current(root=ROOT):
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    result = ProductVersion.parse(project["version"])
    code = ast.parse((root / "pixcull" / "__init__.py").read_text(encoding="utf-8"))
    values = [
        ast.literal_eval(n.value)
        for n in code.body
        if isinstance(n, ast.Assign)
        and any(isinstance(x, ast.Name) and x.id == "__version__" for x in n.targets)
    ]
    if values != [result.raw]:
        raise ValueError("Package and pyproject.toml versions differ")
    return result


def check_wheel(path, version):
    with zipfile.ZipFile(path) as archive:
        files = [n for n in archive.namelist() if n.endswith(".dist-info/METADATA")]
        if len(files) != 1:
            raise ValueError("Expected a single wheel distribution")
        meta = email.message_from_bytes(archive.read(files[0]))
        if (
            meta.get("Name", "").lower() != "pixcull"
            or meta.get("Version") != version.raw
            or not path.name.startswith("pixcull-" + version.raw + "-")
        ):
            raise ValueError("Wheel metadata or file name does not match checkout")
        if archive.read("pixcull/__init__.py") != (ROOT / "pixcull" / "__init__.py").read_bytes():
            raise ValueError("Wheel code does not match checkout")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stable", action="store_true")
    parser.add_argument("--tag")
    parser.add_argument("--wheel", type=Path)
    parser.add_argument("--field", choices=["version", "channel", "mac-build"], default="version")
    args = parser.parse_args()
    try:
        version = current()
        if args.tag is not None or args.stable:
            version.require_release(args.tag)
        if args.wheel:
            check_wheel(args.wheel, version)
        print(
            {
                "version": version.raw,
                "channel": "preview" if version.channel else "stable",
                "mac-build": version.mac_build,
            }[args.field]
        )
    except (ValueError, KeyError, OSError, zipfile.BadZipFile) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
