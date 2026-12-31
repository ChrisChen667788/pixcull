"""Offline PixCull delivery verifier. Can run as a standalone Python 3.10+ file.

Run with AUDIT.json DIRECTORY or AUDIT.json FILE.zip --channel social.
Checks local bytes against the supplied report. Does not verify the issuer's
identity or authorization. Does not extract, rewrite or transmit any file.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import zipfile
from pathlib import Path

CHANNELS = ("client", "social", "print")
_LIMIT = 256 * 1024**2


def _valid_item(value, maximum):
    return (
        isinstance(value, dict)
        and set(value) == {"sha256", "bytes"}
        and isinstance(value["sha256"], str)
        and re.fullmatch("[0-9a-f]{64}", value["sha256"])
        and (
            value["bytes"] is None
            or (type(value["bytes"]) is int and 0 < value["bytes"] <= maximum)
        )
    )


def _expected(report):
    if not isinstance(report, dict) or report.get("schema") != "pixcull.dispatch.audit.v2":
        raise ValueError("需要 v2 交付核验报告")
    manifest, counts = report.get("expected"), report.get("channels")
    if (
        not isinstance(manifest, dict)
        or not manifest
        or not isinstance(counts, dict)
        or counts.keys() != manifest.keys()
        or not isinstance(report.get("batch"), str)
        or not re.fullmatch("[0-9a-f]{32}", report["batch"])
    ):
        raise ValueError("报告没有可核验的已生成批次")
    result = {}
    for channel, entry in manifest.items():
        if (
            channel not in CHANNELS
            or not isinstance(entry, dict)
            or set(entry) != {"frames", "archive"}
            or type(counts[channel]) is not int
            or not 1 <= counts[channel] <= 24
            or not isinstance(entry["frames"], list)
            or len(entry["frames"]) != counts[channel]
            or (entry["archive"] is not None and not _valid_item(entry["archive"], 48 * _LIMIT))
        ):
            raise ValueError("渠道或报告计数无效")
        files = {}
        for ordinal, row in enumerate(entry["frames"], 1):
            if not isinstance(row, dict) or set(row) != {"image", "thumb"}:
                raise ValueError("成品和预览必须成对")
            for kind, suffix in (("image", ""), ("thumb", "-small")):
                if not _valid_item(row[kind], _LIMIT):
                    raise ValueError("文件核对数据无效")
                # Generate names locally. Never accept paths from the report.
                files[f"{channel}-{ordinal:03}{suffix}.jpg"] = (ordinal, kind, row[kind])
        result[channel] = files
    return result


def _match(stream, expected, size):
    if expected["bytes"] not in (None, size):
        return False
    digest = hashlib.sha256()
    remaining = size
    while remaining:
        buf = stream.read(min(remaining, 1024 * 1024))
        if not buf:
            return False
        remaining -= len(buf)
        digest.update(buf)
    return not stream.read(1) and digest.hexdigest() == expected["sha256"]


def _file_matches(path, expected, maximum):
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > maximum:
            return False
        before = path.stat()
        with path.open("rb") as stream:
            matched = _match(stream, expected, before.st_size)
        after = path.stat()
        return matched and (after.st_ino, after.st_ctime_ns) == (before.st_ino, before.st_ctime_ns)
    except OSError:
        return False


def _archive_matches(path, files, expected, counts, errors):
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 48 * _LIMIT:
            raise ValueError
        if expected is not None and not _file_matches(path, expected, 48 * _LIMIT):
            errors.append("zip.bytes")
        with zipfile.ZipFile(path) as zf:
            members = zf.namelist()
            if len(members) != len(files) or set(members) != files.keys():
                errors.append("zip.inventory")
            for name, (i, kind, item) in files.items():
                if name not in members:
                    errors.append(f"zip.{i}.{kind}.missing")
                    continue
                meta = zf.getinfo(name)
                if (
                    meta.compress_type != zipfile.ZIP_STORED
                    or meta.flag_bits & 1
                    or meta.file_size > _LIMIT
                    or meta.compress_size != meta.file_size
                ):
                    errors.append(f"zip.{i}.{kind}.format")
                    continue
                try:
                    with zf.open(meta) as f:
                        valid = _match(f, item, meta.file_size)
                except (OSError, ValueError, EOFError, RuntimeError, zipfile.BadZipFile):
                    valid = False
                if valid:
                    counts["zipMembers"] += 1
                else:
                    errors.append(f"zip.{i}.{kind}.changed")
    except (OSError, ValueError, EOFError, RuntimeError, zipfile.BadZipFile):
        errors.append("zip.unreadable")


def verify(report, target, channel=None):
    """Return fresh results. Never rely on a previous inspection stored in the report."""
    expected = _expected(report)
    root = Path(target).absolute()
    if channel is not None and channel not in expected:
        raise ValueError("此报告不含所选渠道")
    if root.resolve() != root or not (root.is_file() if channel else root.is_dir()):
        raise ValueError("请选择完整目录或指定渠道的 ZIP，不能使用链接")
    errors, results = [], {}
    if channel is None and {p.name for p in root.iterdir()} != {
        key + suffix for key in expected for suffix in ("", ".zip")
    }:
        errors.append("inventory")
    for c, files in expected.items():
        if channel and c != channel:
            continue
        issues = []
        counts = {"expectedPairs": len(files) // 2, "zipMembers": 0}
        if not channel:
            folder = root / c
            counts.update(image=0, thumb=0)
            if folder.is_symlink() or not folder.is_dir():
                issues.append("folder.unavailable")
            else:
                if {p.name for p in folder.iterdir()} != files.keys():
                    issues.append("folder.inventory")
                for name, (i, kind, item) in files.items():
                    path = folder / name
                    if _file_matches(path, item, _LIMIT):
                        counts[kind] += 1
                    else:
                        issues.append(f"folder.{i}.{kind}.changedOrMissing")
        _archive_matches(
            root if channel else root / (c + ".zip"),
            files,
            report["expected"][c]["archive"],
            counts,
            issues,
        )
        if issues:
            errors.append(c)
        results[c] = {"matches": counts, "issues": issues}
    return {"scope": channel or "folder", "results": results, "differences": errors}


def main(argv=None):
    parser = argparse.ArgumentParser(description="按脱敏报告离线复算交付文件，无需打开摄影项目")
    parser.add_argument("report", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--channel", choices=CHANNELS, help="仅检查单个 ZIP 时指定渠道")
    args = parser.parse_args(argv)
    try:
        if not args.report.is_file() or args.report.stat().st_size > 2 * 1024**2:
            raise ValueError
        result = verify(json.loads(args.report.read_bytes()), args.target, args.channel)
    except (OSError, ValueError, RecursionError, RuntimeError):
        print("无法核验，请核对报告格式、目录与渠道。")
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(bool(result["differences"]))


if __name__ == "__main__":
    raise SystemExit(main())
