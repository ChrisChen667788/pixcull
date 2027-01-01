"""Synthetic multi-body rehearsal. A read-only probe never opts in to scratch writes."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import tempfile
import time
from contextlib import ExitStack
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from pixcull import studio, studio_cards, studio_field


def storage(left, right, owner):
    # Never open images on the two user-selected volumes, or emit stable identifiers.
    a, b = (studio_cards._medium(p.resolve(strict=True), owner) for p in (left, right))
    return {
        "mountRelation": studio_cards._storage_relation(a, b),
        "identified": sum(bool(x.volume) for x in (a, b)),
        "physicalTopologyKnown": bool(a.parent and b.parent),
    }


def _generate(card, n, side):
    folder = card / "DCIM"
    folder.mkdir(parents=True)
    for index in range(n):
        exif = Image.Exif()
        exif[272] = "Studio fixture"
        exif[42033] = f"body-{side}"
        # One frame every eight seconds. Body B's local clock is an hour ahead.
        clock = datetime(2026, 12, 31, 22, 58) + timedelta(hours=side, seconds=8 * index)
        exif[36867] = clock.strftime("%Y:%m:%d %H:%M:%S")
        exif[36881] = "+09:00" if side else "+08:00"
        exif[37521] = f"{index % 1000:03d}"
        name = folder / f"IMG_{(index + 9992) % 10000:04}.jpg"
        with Image.new("RGB", (48, 32), (side * 120, index % 255, 80)) as photo:
            photo.save(name, exif=exif)
        os.utime(name, (1700000000, 1700000000))


def _scan(path, resume):
    def request(**opts):
        return studio.command({"action": "cardPreflight", "folder": str(path), "start": 0, **opts})

    step = request()
    if resume:
        request(operation="save", ticket=step["ticket"], start=step["next"])
        step = request(operation="restore")
        if step["reused"] != 16:
            raise ValueError("checkpoint mismatch")
    while "report" not in step:
        step = request(start=step["next"], ticket=step["ticket"])
    if step["report"]["pending"]:
        raise ValueError("unfinished frame")
    return step["ticket"]


def _snapshot(root):
    return {
        path: (path.stat().st_mtime_ns, hashlib.sha256(path.read_bytes()).digest())
        for path in root.rglob("*.jpg")
        # macOS creates AppleDouble companions when the other volume is exFAT.
        if not path.name.startswith("._") and not path.is_symlink()
    }


def _scratch_roots(paths, owner):
    a, b = paths
    for p in paths:
        if p.is_symlink() or not p.is_absolute() or p.resolve(strict=True) != p or not p.is_mount():
            raise ValueError("请指定两个独立挂载点")
        if shutil.disk_usage(p).free < 1024**3:
            raise ValueError("演练前请确保每个盘至少有 1 GiB 可用空间")
    left, right = (studio_cards._medium(p, owner) for p in (a, b))
    if not (
        left.parent and right.parent and left.parent != right.parent
        and studio_cards._storage_relation(left, right) == "differentCodes"
    ):
        raise ValueError("尚未证实为两块独立物理介质，未写入")
    return left, right


def rehearse(count, mounts=None, *, scratch=None):
    if not 32 <= count <= 4096:
        raise ValueError("use 32–4096 frames per camera")
    start = time.monotonic()
    if mounts and scratch:
        raise ValueError("只读查询与临时演练不能同时指定")
    with ExitStack() as stack:
        base = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        owner = base / "sandbox"
        volumes = storage(*mounts, owner) if mounts else None
        root = base / "cards"
        if scratch:
            media = _scratch_roots(scratch, owner)
            cards = []
            for mount, expected in zip(scratch, media, strict=True):
                card = Path(stack.enter_context(
                    tempfile.TemporaryDirectory(dir=mount, prefix=".pixcull-trial-")
                ))
                if (card.stat().st_dev != expected.directory[0]
                        or studio_cards._medium(mount, owner) != expected):
                    raise ValueError("演练前挂载卷已变化")
                cards.append(card)
            a, b = cards
        else:
            a, b = root / "a", root / "b"
        for side, card in enumerate((a, b)):
            _generate(card, count, side)
        shutil.copy2(a / "DCIM/IMG_9999.jpg", b / "DCIM/extra.jpg")
        original = _snapshot(a) | _snapshot(b)
        with patch.object(studio, "_base", return_value=owner):
            first, second = _scan(a, True), _scan(b, False)
            report = studio.command(
                {
                    "action": "cardPreflight",
                    "folder": str(a),
                    "ticket": first,
                    "operation": "compare",
                    "otherFolder": str(b),
                    "otherTicket": second,
                }
            )
            if (report["common"], report["onlyA"], report["onlyB"]) != (1, count - 1, count):
                raise ValueError("copy accounting mismatch")
            if len(report["conflicts"]) != count or report["identical"]:
                raise ValueError("same name collision")
            # The Studio project has one inbox. Only our generated files enter it.
            if scratch:
                if report["storage"] != "differentCodes" or _scratch_roots(scratch, owner) != media:
                    raise ValueError("双盘来源已变化")
                for card, side in ((a, "a"), (b, "b")):
                    stage = root / side / "DCIM"
                    stage.mkdir(parents=True)
                    for photo in original:
                        if card in photo.parents:
                            dest = stage / photo.name
                            shutil.copy2(photo, dest)
                            if hashlib.sha256(dest.read_bytes()).digest() != original[photo][1]:
                                raise ValueError("暂存副本摘要不符")
            before = _snapshot(root)
            if len(before) != 2 * count + 1:
                raise ValueError("演练数量异常")
            ticket = _scan(root, False)
            project = studio.create("personal", root, preflight=ticket)
            if studio.create("personal", root, preflight=ticket) != project:
                raise ValueError("re-import created a duplicate")
            rows = []
            while len(rows) < len(before):
                result = studio.command(
                    {
                        "action": "fieldScan",
                        "id": project,
                        "start": len(rows),
                        "revision": 0,
                    }
                )
                if result["next"] <= len(rows):
                    raise ValueError("stalled scan")
                rows.extend(result["records"])
            reconciled = studio_field.reconcile(rows[::-1])
            counts = sorted(len(v) for v in reconciled["cameras"].values())
            times = {}
            for row in rows:
                if not row.get("camera") or row.get("utc") is None:
                    raise ValueError("lost body or zone")
                times.setdefault(row["camera"], set()).add(row["utc"])
            if counts != [count, count + 1] or len(set.intersection(*times.values())) != count:
                raise ValueError("body or UTC mismatch")
            if len(reconciled["duplicates"]) != 1 or reconciled["unresolved"]:
                raise ValueError("transfer mismatch")
            if _snapshot(root) != before or (_snapshot(a) | _snapshot(b)) != original:
                raise ValueError("source changed")
            return {
                "source": "synthetic JPEG with EXIF",
                "liveCameras": False,
                "twoPhysicalSources": bool(scratch),
                "separateMountProbe": volumes,
                "generatedStorage": report["storage"],
                "frames": len(rows),
                "bodies": len(counts),
                "pairedUtcInstants": count,
                "simulatedSpanSeconds": 8 * (count - 1),
                "conflictingNames": count,
                "duplicateCopies": 1,
                "restoredFrames": 16,
                "reopenedSameProject": True,
                "unresolved": 0,
                "sourceUnchanged": True,
                "elapsedSeconds": round(time.monotonic() - start, 2),
            }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frames", type=int, default=2048)
    parser.add_argument(
        "--mounts", type=Path, nargs=2, help="Optional read-only volume identity probe"
    )
    parser.add_argument(
        "--scratch-mounts", type=Path, nargs=2,
        help="Use new temporary directories on two verified external disks, then remove them",
    )
    args = parser.parse_args()
    print(json.dumps(rehearse(args.frames, args.mounts, scratch=args.scratch_mounts), indent=2))
