"""Bounded, read-only card checks before project creation. No images in the cache."""

from __future__ import annotations

import hashlib
import plistlib
import re
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from collections import Counter, OrderedDict, defaultdict
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from xml.parsers.expat import ExpatError

from pixcull import studio
from pixcull import studio_field as camera


@dataclass(frozen=True)
class _Medium:
    directory: tuple[int, int]
    kind: str
    volume: str | None = None
    # Live mount topology only. Never persist a reusable disk identifier.
    parent: str | None = field(default=None, repr=False)

    def public(self):
        # A short code is a visual cue only. Comparisons use the full value.
        return {"kind": self.kind, "code": self.volume[:8].upper() if self.volume else None}


def _physical_parent(data):
    """Use only a directly attached physical partition, never an APFS virtual container."""
    parent = data.get("ParentWholeDisk")
    device = data.get("DeviceIdentifier")
    if (
        data.get("VirtualOrPhysical") == "Physical"
        and isinstance(parent, str)
        and re.fullmatch(r"disk[0-9]{1,5}", parent)
        and isinstance(device, str)
        and re.fullmatch(parent + r"s[0-9]{1,5}", device)
    ):
        return parent
    return None


def _verified_parent(data):
    """A USB partition may omit the physical flag. Check its whole disk independently."""
    known = _physical_parent(data)
    if known or "VirtualOrPhysical" in data or data.get("BusProtocol") != "USB":
        return known
    if data.get("Internal") is not False or data.get("APFSContainerReference"):
        return None
    parent = data.get("ParentWholeDisk")
    member = data.get("DeviceIdentifier")
    if not (isinstance(parent, str) and re.fullmatch(r"disk[0-9]{1,5}", parent)
            and isinstance(member, str) and re.fullmatch(parent + r"s[0-9]{1,5}", member)):
        return None
    try:
        response = subprocess.run(
            ["/usr/sbin/diskutil", "info", "-plist", parent],
            check=True, capture_output=True, timeout=2, stdin=subprocess.DEVNULL,
        )
        disk = plistlib.loads(response.stdout)
    except (OSError, ValueError, TypeError, OverflowError, ExpatError,
            plistlib.InvalidFileException, subprocess.SubprocessError):
        return None
    if (
        isinstance(disk, dict)
        and disk.get("DeviceIdentifier") == disk.get("ParentWholeDisk") == parent
        and disk.get("BusProtocol") == "USB" and disk.get("Internal") is False
        and disk.get("VirtualOrPhysical") == "Physical"
    ):
        return parent
    return None


def _volume_info(mount, owner, topology=False):
    """Read only the selected mounted volume. Never use the reader serial as a card ID."""
    try:
        # A waking volume can miss the first deadline. Only a timeout
        # warrants a second probe. Never retry a mismatched mount or UUID.
        for attempt in range(2):
            try:
                result = subprocess.run(
                    ["/usr/sbin/diskutil", "info", "-plist", str(mount)],
                    capture_output=True,
                    check=True,
                    timeout=2,
                    stdin=subprocess.DEVNULL,
                )
                break
            except subprocess.TimeoutExpired:
                if attempt:
                    return None
        data = plistlib.loads(result.stdout)
        if not isinstance(data, dict) or data.get("MountPoint") != str(mount):
            return None
        value = data.get("VolumeUUID")
        if not isinstance(value, str) or not uuid.UUID(value).int:
            return None
        kind = "sd" if data.get("BusProtocol") in ("Secure Digital", "SD") else "volume"
        code = hashlib.sha256(studio._json([str(owner), str(uuid.UUID(value))])).hexdigest()
        if topology:
            return kind, code, _verified_parent(data)
        return kind, code
    except (
        OSError,
        ValueError,
        TypeError,
        OverflowError,
        ExpatError,
        plistlib.InvalidFileException,
        subprocess.SubprocessError,
    ):
        return None


def _medium(root, owner):
    before = root.stat()
    directory = (before.st_dev, before.st_ino)
    if sys.platform == "darwin" and len(root.parts) >= 3 and root.parts[1] == "Volumes":
        mount = Path(*root.parts[:3])
        if mount.is_mount() and mount.stat().st_dev == before.st_dev:
            found = _volume_info(mount, owner, True)
            after = root.stat()
            if (after.st_dev, after.st_ino) != directory:
                raise ValueError("核查期间存储卷或来源目录已变化，请重新预检")
            if found:
                return _Medium(directory, *found)
        return _Medium(directory, "unknown")
    return _Medium(directory, "directory")


def _guard(check, *, probe=False):
    if check.owner != studio._base():
        raise ValueError("本地配置已切换，请重新预检")
    st = check.root.stat()
    if (st.st_dev, st.st_ino) != check.medium.directory or (
        probe and _medium(check.root, check.owner) != check.medium
    ):
        raise ValueError("存储卷或来源目录已变化，不能沿用旧进度，请重新预检")


def _manifest(check):
    # Local folder pauses from the previous format remain readable. A mounted
    # volume must prove the same identity again before any digest can be reused.
    if check.medium.kind == "unknown":
        raise ValueError("无法确认存储卷身份，请保留当前窗口继续，或重新预检")
    items = check.items
    if check.medium.volume:
        items = [check.medium.volume, items]
    return hashlib.sha256(studio._json(items)).digest()


def check_project(root, state):
    if state.get("cardVolume") and state["cardVolume"] != _medium(root, studio._base()).volume:
        raise ValueError("存储卷与项目不符，请接回原盘或另建项目")


def stamp_inventory(root, items):
    return [
        item
        | {"sourceStamp": camera._signature(studio._source(None, {"root": str(root)}, item).stat())}
        for item in items
    ]


@dataclass
class _Check:
    owner: Path
    root: Path
    items: list
    medium: _Medium
    rows: list = field(default_factory=list)
    updated: float = field(default_factory=time.monotonic)
    lock: threading.Lock = field(default_factory=threading.Lock)
    saved_id: str | None = None
    cached: bytes = b""


_checks: OrderedDict[str, _Check] = OrderedDict()
_lock = threading.Lock()


def _find(key, root):
    with _lock:
        if (
            isinstance(key, str)
            and (check := _checks.get(key))
            and check.owner == studio._base()
            and check.root == root
            and time.monotonic() - check.updated < 1200
        ):
            check.updated = time.monotonic()
            _checks.move_to_end(key)
            return check
    raise ValueError("预检已过期或目录已切换，请重新预检")


def _check_item(check, item):
    return studio._source(None, {"root": str(check.root)}, item)


def verify(key, root, items):
    """A previous project or a changed card must not inherit a successful check."""
    check = _find(key, root)
    with check.lock:
        if len(check.rows) != len(check.items) or check.items != items:
            raise ValueError("项目清单与预检不符，请重新预检或另建项目")
        for row, item in zip(check.rows, items, strict=True):
            if row["state"] != "ready":
                raise ValueError("仍有原片待核，请待传输完成后重新预检")
            try:
                if camera._signature(_check_item(check, item).stat()) == row["signature"]:
                    continue
            except (OSError, ValueError):
                pass
            raise ValueError("预检后原片已变化，请重新预检")
        _guard(check, probe=True)
        return check.medium.volume, [
            item | {"sourceStamp": row["signature"]}
            for row, item in zip(check.rows, items, strict=True)
        ]


def _local_variants(summary, rows):
    # Keep original basename groups for older clients. Explain uncertainty
    # separately, including collisions omitted by the original card report.
    by_id = {row["i"]: row for row in rows}
    matches, issues = [], []
    for group in summary["variants"] + summary["variantConflicts"]:
        ids = group["raw"] + group["jpeg"]
        reason = "ambiguous" if len(ids) != 2 else camera.pair_reason(*(by_id[i] for i in ids))
        if reason:
            issues.append({"ids": ids, "reason": reason})
        else:
            matches.append(ids)
    return {"capturePairs": matches, "pairIssues": issues}


def _report(rows):
    summary = camera.reconcile(rows)
    cards = defaultdict(list)
    groups = defaultdict(list)
    content_groups = {}
    for row in rows:
        card = row.get("card")
        if card:
            cards[card].append(row)
        if row["state"] == "ready":
            content_groups.setdefault(row["digest"], len(content_groups) + 1)
    for name, members in cards.items():
        # Multiplicity matters: two cards with unequal copy counts are not identical.
        if all(r["state"] == "ready" for r in members):
            signature = tuple(sorted(Counter(r["digest"] for r in members).items()))
            groups[signature].append(name)
    return {
        "cards": {name: len(members) for name, members in cards.items()},
        "twins": [names for names in groups.values() if len(names) > 1],
        "conflicts": [
            sorted(i for copies in group for i in copies) for group in summary["nameGroups"]
        ],
        "copies": summary["duplicates"],
        "pairs": [v["raw"] + v["jpeg"] for v in summary["variants"]],
        **_local_variants(summary, rows),
        "unassigned": [r["i"] for r in rows if not r.get("card") or not r.get("camera")],
        "pending": list(summary["unresolved"]),
        "files": [
            {
                **{
                    k: row.get(k)
                    for k in (
                        "name", "sequence", "camera", "zone", "clock", "state", "clockSource",
                        "fraction", "clockIssue",
                    )
                },
                "contentGroup": content_groups.get(row.get("digest"))
                if row["state"] == "ready"
                else None,
            }
            for row in rows
        ],
    }


_LIFETIME = 24 * 60 * 60
_MAX_BYTES = 8 * 1024 * 1024
_MISSING = "此目录没有可恢复的本地进度，请重新预检"


def _key(root):
    return hashlib.sha256(str(root).encode()).hexdigest()


@contextmanager
def _store(owner, root, create=False):
    # This database never belongs in a photo folder. Use a transaction across
    # Studio processes so that late completion cannot remove a newer pause.
    db = owner / ".card-pauses.sqlite3"
    if (
        owner != studio._base()
        or owner.is_relative_to(root)
        or db.resolve() != db
        or db.is_symlink()
    ):
        raise ValueError("请使用独立于原片目录的本地配置，重新预检")
    if not create and not db.exists():
        raise ValueError(_MISSING)
    try:
        owner.mkdir(parents=True, exist_ok=True, mode=0o700)
        if create and not db.exists():
            db.touch(mode=0o600, exist_ok=True)
        with closing(sqlite3.connect(db, timeout=1)) as con, con:
            con.execute("PRAGMA secure_delete=ON")
            con.execute("BEGIN IMMEDIATE")
            con.execute(
                "CREATE TABLE IF NOT EXISTS pauses (folder TEXT PRIMARY KEY, token TEXT, "
                "saved INTEGER, inventory TEXT, payload BLOB, checksum TEXT)"
            )
            yield con
    except (sqlite3.Error, OSError):
        raise ValueError("本地进度读写失败，请检查磁盘空间和配置目录权限") from None


def _save_pause(check, req):
    with check.lock:
        if (
            type(req.get("start")) is not int
            or req["start"] != len(check.rows)
            or not 0 < len(check.rows) < len(check.items)
        ):
            raise ValueError("仅可保存当前已暂停的未完成预检")
        if len(check.rows) * 64 < len(check.cached):
            raise ValueError("仍在重核已保存进度，请继续至原暂停位置后再保存")
        if any(row["state"] != "ready" for row in check.rows):
            raise ValueError("已有待核文件，请待传输完成后重新预检")
        if len(check.rows) * 64 > _MAX_BYTES:
            raise ValueError("本次预检过大，请分目录处理")
        # Only file signatures and digests, in strict inventory order. Re-read
        # all camera data and names on resume, never serialize them here.
        block = b"".join(bytes.fromhex(r["signature"] + r["digest"]) for r in check.rows)
        _guard(check, probe=True)
        manifest = _manifest(check)
        token, now = uuid.uuid4().hex, int(time.time())
        key = _key(check.root)
        with _store(check.owner, check.root, create=True) as con:
            con.execute("DELETE FROM pauses WHERE saved <= ?", (now - _LIFETIME,))
            old = con.execute("SELECT token FROM pauses WHERE folder=?", (key,)).fetchone()
            if old and old[0] != check.saved_id:
                raise ValueError("此目录已有本地进度，请先恢复或删除旧进度")
            if not old and con.execute("SELECT COUNT(*) FROM pauses").fetchone()[0] >= 4:
                raise ValueError("已保存四个目录，请先删除不再使用的进度")
            con.execute(
                "INSERT OR REPLACE INTO pauses VALUES(?,?,?,?,?,?)",
                (
                    key,
                    token,
                    now,
                    manifest.hex(),
                    block,
                    hashlib.sha256(manifest + block).hexdigest(),
                ),
            )
        check.saved_id = token
        return {"saved": len(check.rows), "total": len(check.items)}


def _restore(check):
    with _store(check.owner, check.root) as con:
        entry = con.execute(
            "SELECT token, saved, inventory, payload, checksum FROM pauses "
            "WHERE folder=? AND length(payload) BETWEEN 64 AND ?",
            (_key(check.root), _MAX_BYTES),
        ).fetchone()
    if entry is None:
        raise ValueError(_MISSING)
    token, saved, inventory, block, checksum = entry
    if type(saved) is not int or not 0 <= time.time() - saved < _LIFETIME:
        raise ValueError("本地进度已过期，请重新预检")
    manifest = _manifest(check)
    if inventory != manifest.hex():
        raise ValueError("存储卷或原片清单已变化，请重新预检")
    if (
        not isinstance(block, bytes)
        or len(block) % 64
        or len(block) >= len(check.items) * 64
        or not isinstance(token, str)
        or hashlib.sha256(manifest + block).hexdigest() != checksum
    ):
        raise ValueError("本地进度损坏，请删除后重新预检")
    check.saved_id, check.cached = token, block


def _forget(owner, root, token=None):
    with _store(owner, root) as con:
        cursor = con.execute(
            "DELETE FROM pauses WHERE folder=? AND (? IS NULL OR token=?)",
            (_key(root), token, token),
        )
        return {"deleted": bool(cursor.rowcount)}


def _read(check, i, item):
    def source():
        return _check_item(check, item)

    if i * 64 >= len(check.cached):
        return camera.read(i, item, source, time.time())
    block = check.cached[i * 64 : (i + 1) * 64]
    signature = block[:32].hex()
    try:
        if camera._signature(source().stat()) == signature:
            row = camera.read(i, item, source, time.time(), previous=signature)
            if row["state"] == "unchanged":
                metadata = camera.describe(source())
                if camera._signature(source().stat()) == signature:
                    return row | metadata | {"state": "ready", "digest": block[32:].hex()}
    except (OSError, ValueError, RuntimeError):
        pass
    raise ValueError("已核查的原片已变化或不可读，请重新预检")


def _storage_relation(a, b):
    """Report evidence about the two mounts without revealing either volume code."""
    if a.directory[0] == b.directory[0]:
        return "sameFilesystem"
    if a.parent and a.parent == b.parent:
        return "samePhysicalDevice"
    if not a.volume or not b.volume:
        return "unknown"
    return "sameCode" if a.volume == b.volume else "differentCodes"


def _across_sources(files, records):
    """Expose split RAW/JPEG candidates, never count different encodings as backups."""
    groups = defaultdict(lambda: {"raw": [], "jpeg": []})
    for i, row in enumerate(records):
        path = Path(row["name"])
        if row.get("raw"):
            kind = "raw"
        elif path.suffix.lower() in (".jpg", ".jpeg"):
            kind = "jpeg"
        else:
            continue
        groups[studio.review.key(path.stem)][kind].append(i)
    pairs, ambiguous, issues = [], [], []
    for group in groups.values():
        raw, jpeg = group["raw"], group["jpeg"]
        both = raw + jpeg
        if not raw or not jpeg or len({files[i]["side"] for i in both}) < 2:
            continue
        # Fully mirrored variants are accounted for by the content inventory.
        if Counter(files[i]["group"] for i in both if files[i]["side"] == "A") == Counter(
            files[i]["group"] for i in both if files[i]["side"] == "B"
        ):
            continue
        # Split reused frame numbers by camera and exact capture instant.
        # Don't compare every RAW with every JPEG in a long run of rollovers.
        buckets = defaultdict(list)
        for i in both:
            row = records[i]
            if camera.pair_reason(row, row):
                continue
            buckets[(row["camera"], camera.capture_stamp(row))].append(i)
        matched = set()
        for ids in buckets.values():
            # The same stem can span multiple counter rollovers. Mirrored
            # copies of one capture are already reconciled by content. They
            # must not pollute a later split exposure's uncertainty report.
            if len(ids) >= 2 and Counter(
                (files[i]["group"], bool(records[i].get("raw")))
                for i in ids if files[i]["side"] == "A"
            ) == Counter(
                (files[i]["group"], bool(records[i].get("raw")))
                for i in ids if files[i]["side"] == "B"
            ):
                matched.update(ids)
                continue
            if len(ids) != 2:
                continue
            i, j = ids
            if (
                files[i]["side"] == files[j]["side"]
                or bool(records[i].get("raw")) == bool(records[j].get("raw"))
                or files[i]["group"] == files[j]["group"]
            ):
                continue
            pairs.append(ids)
            matched.update(ids)
        remaining = [i for i in both if i not in matched]
        if remaining:
            reason = "ambiguous"
            if len(remaining) == 2 and bool(records[remaining[0]].get("raw")) != bool(
                records[remaining[1]].get("raw")
            ):
                reason = camera.pair_reason(*(records[i] for i in remaining)) or "ambiguous"
            ambiguous.append(remaining)
            issues.append({"ids": remaining, "reason": reason})
    return {"crossPairs": pairs, "crossUncertain": ambiguous, "crossIssues": issues}


def _match_copies(files, ids, *, review=None):
    """Pair within one digest only. Prefer equal paths, then equal leaf names.

    The remaining pairings are for accounting, not a claim of provenance.
    Preserve inventory order throughout, including for repeated basenames.
    """
    left, right = ([i for i in ids if files[i]["side"] == side] for side in ("A", "B"))
    if not left or not right:
        return left, right, []
    for leaf in (False, True):
        def key(i, leaf=leaf):
            name = files[i]["name"]
            return studio.review.key(Path(name).name if leaf else name)

        available = defaultdict(list)
        for i in reversed(right):
            available[key(i)].append(i)
        if review is not None:
            for name, count in Counter(map(key, left)).items():
                if name in available and count != len(available[name]):
                    review["ambiguous"] = True
        matched, rest = set(), []
        for i in left:
            candidates = available.get(key(i))
            if candidates:
                matched.add(candidates.pop())
            else:
                rest.append(i)
        left, right = rest, [i for i in right if i not in matched]
        if not left or not right:
            return left, right, []
    if review is not None and max(len(left), len(right)) > 1:
        review["ambiguous"] = True
    count = min(len(left), len(right))
    return left[count:], right[count:], [[a, b] for a, b in zip(left, right, strict=False)]


def _copy_review(files, ids):
    # A byte match cannot prove that changing a suffix actually converted
    # a RAW. Inspect both sides, including all extra copies of the same file.
    aliases = {".jpeg": ".jpg", ".tiff": ".tif"}
    formats = set()
    left = 0
    for i in ids:
        suffix = Path(files[i]["name"]).suffix.casefold()
        formats.add(aliases.get(suffix, suffix))
        left += files[i]["side"] == "A"
    return {
        "ids": ids, "A": left, "B": len(ids) - left,
        "ambiguous": False, "formats": len(formats) > 1,
    }


def _by_camera(files, unmatched):
    """Count unmatched copies, not just unique group IDs. Never infer a missing body."""
    totals = {}
    for row in files:
        body = row["camera"]
        counts = totals.setdefault(body, {"camera": body, "A": 0, "B": 0, "onlyA": 0, "onlyB": 0})
        counts[row["side"]] += 1
    for side, indices in unmatched.items():
        for i in indices:
            totals[files[i]["camera"]]["only" + side] += 1
    return sorted(totals.values(), key=lambda row: -(row["onlyA"] + row["onlyB"]))


def _compare(root, key, req):
    """Join two current read-only inventories, never their basename alone."""
    other = req.get("otherFolder")
    if not isinstance(other, str) or not Path(other).expanduser().is_absolute():
        raise ValueError("请填写第二个来源的绝对目录")
    peer = Path(other).expanduser().resolve(strict=True)
    if root.is_relative_to(peer) or peer.is_relative_to(root) or root.samefile(peer):
        raise ValueError("请选择两个互不包含的来源目录")
    sources = [_find(key, root), _find(req.get("otherTicket"), peer)]
    files = []
    by_name, by_digest = defaultdict(list), defaultdict(list)
    inventory = []

    def verify_source(label, check):
        try:
            verify(
                key if label == "A" else req["otherTicket"],
                check.root,
                studio._inventory(studio._walk(check.root)),
            )
        except OSError:
            raise ValueError(f"来源 {label} 已离线或无法读取，请重新预检") from None
        except ValueError as error:
            raise ValueError(f"来源 {label} · {error}") from None

    # Completed tickets are immutable. Acquire at most one card lock at a time,
    # including when another window has chosen the opposite comparison order.
    sides = (("A", sources[0]), ("B", sources[1]))
    for label, check in sides:
        verify_source(label, check)
        inventory.append(Counter(row["digest"] for row in check.rows))
        for row in check.rows:
            i = len(files)
            name = Path(row["name"]).name
            by_name[studio.review.key(name)].append(i)
            by_digest[row["digest"]].append(i)
            files.append(
                {
                    "side": label,
                    **{
                        k: row.get(k)
                        for k in (
                            "name", "camera", "sequence", "clock", "zone", "clockSource",
                            "fraction", "clockIssue",
                        )
                    },
                }
            )

    def both(ids):
        return files[ids[0]]["side"] != files[ids[-1]]["side"]

    copies, conflicts, renamed, reviews = [], [], [], []
    unmatched = {"A": [], "B": []}
    for ordinal, ids in enumerate(by_digest.values(), 1):
        for i in ids:
            files[i]["group"] = ordinal
        review = None
        if both(ids):
            copies.append(ids)
            review = _copy_review(files, ids)
        extra_a, extra_b, changes = _match_copies(files, ids, review=review)
        unmatched["A"].extend(extra_a)
        unmatched["B"].extend(extra_b)
        if review and (review["ambiguous"] or review["formats"]):
            reviews.append(review)
        else:
            renamed.extend(changes)
    for ids in by_name.values():
        if both(ids) and len({files[i]["group"] for i in ids}) > 1:
            conflicts.append(ids)
    # A file can arrive or be replaced while the peer is being checked. The
    # mount and directory identities alone do not detect either change.
    for label, check in sides:
        verify_source(label, check)
    left, right = inventory
    common = sum((left & right).values())
    return {
        "files": files,
        "copies": copies,
        "renamed": renamed,
        "copyReview": reviews,
        "conflicts": conflicts,
        "common": common,
        "unmatched": unmatched,
        "onlyA": sum(left.values()) - common,
        "onlyB": sum(right.values()) - common,
        "identical": left == right,
        "storage": _storage_relation(sources[0].medium, sources[1].medium),
        "byCamera": _by_camera(files, unmatched),
        **_across_sources(files, [row for _, check in sides for row in check.rows]),
        "unassigned": [i for i, row in enumerate(files) if not row["camera"]],
    }


def preflight(req):
    folder = req.get("folder")
    if not isinstance(folder, str) or not Path(folder).expanduser().is_absolute():
        raise ValueError("请输入绝对目录")
    operation = req.get("operation", "scan")
    if operation not in ("scan", "save", "restore", "forget", "compare"):
        raise ValueError("预检操作无效")
    root = Path(folder).expanduser().resolve(strict=operation != "forget")
    key = req.get("ticket")
    if operation == "compare":
        return _compare(root, key, req)
    if operation == "forget":
        return _forget(studio._base(), root)
    if operation == "save":
        return _save_pause(_find(key, root), req)
    if operation == "restore" and key is not None:
        raise ValueError("请先清除当前预检，再恢复本地进度")
    if key is None:
        if "anchorTicket" in req:
            anchor = req.get("anchor")
            if not isinstance(anchor, str) or not Path(anchor).expanduser().is_absolute():
                raise ValueError("请先预检来源 A")
            base = Path(anchor).expanduser().resolve(strict=True)
            first = _find(req["anchorTicket"], base)
            if len(first.rows) != len(first.items):
                raise ValueError("请先完成来源 A 的预检")
            if root.is_relative_to(base) or base.is_relative_to(root) or root.samefile(base):
                raise ValueError("请选择两个互不包含的来源目录")
        owner = studio._base()
        medium = _medium(root, owner)
        items = studio._inventory(studio._walk(root))
        check = _Check(owner, root, items, medium)
        if operation == "restore":
            _restore(check)
        key = uuid.uuid4().hex
        with _lock:
            _checks[key] = check
            while len(_checks) > 4:
                _checks.popitem(last=False)
    else:
        check = _find(key, root)

    with check.lock:
        start = len(check.rows)
        if type(req.get("start")) is not int or req["start"] != start:
            raise ValueError("预检进度已变化，请重新预检")
        _guard(check)
        stop = min(start + 16, len(check.items))
        batch = [_read(check, i, item) for i, item in enumerate(check.items[start:stop], start)]
        _guard(check)
        check.rows.extend(batch)
        result = {
            "ticket": key,
            "next": stop,
            "total": len(check.items),
            "medium": check.medium.public(),
        }
        if check.cached:
            result["savedCount"] = len(check.cached) // 64
            result["reused"] = min(stop, result["savedCount"])
        if stop == len(check.items):
            # Reconcile again after a pause, including added/removed paths and
            # replacements with the same size and modification time.
            if studio._inventory(studio._walk(root)) != check.items:
                raise ValueError("预检期间目录已变化，请重新预检")
            for row, item in zip(check.rows, check.items, strict=True):
                if (
                    row["state"] == "ready"
                    and camera._signature(_check_item(check, item).stat()) != row["signature"]
                ):
                    raise ValueError("预检期间原片已变化，请重新预检")
            _guard(check, probe=True)
            result["report"] = _report(check.rows)
            if check.saved_id and not result["report"]["pending"]:
                try:
                    _forget(check.owner, root, check.saved_id)
                except ValueError:
                    result["cleanupPending"] = True
        return result
