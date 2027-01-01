"""Offline camera reconciliation. Unknown times, absent bodies and unverified transfers stay unknown."""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path

from PIL import Image
from PIL.ExifTags import IFD

from pixcull.io.formats import RAW_EXTS
from pixcull.io.studio_preview import load_preview
from pixcull.review import key as review_key
from pixcull.studio_proof import digest, token


def _number(x):
    try:
        val = float(x)
        return val if math.isfinite(val) else None
    except (TypeError, ValueError, ZeroDivisionError, OverflowError):
        return None


def _clock(tag, *, capture_only=False):
    serial = str(tag(42033) or tag(50735) or "").strip()
    if (
        not serial.isprintable()
        or serial.casefold() in {"unknown", "n/a", "none", "-", "未知"}
        or not serial.strip("0 ")
    ):
        serial = ""
    model = str(tag(272) or "").strip()
    camera = hashlib.sha256((model + "|" + serial).encode()).hexdigest()[:16] if serial else None
    local = zone = at = None
    precision = 1000
    original = tag(36867)
    raw = str(original or (None if capture_only else tag(306)) or "")
    detail = {}
    try:
        when = datetime.strptime(raw, "%Y:%m:%d %H:%M:%S")
        local = when.replace(tzinfo=UTC).timestamp()
        # DateTime and DateTimeOriginal each have their own fractional and
        # offset tags. Never borrow one component from a later edit.
        part = tag(37521 if original else 37520)
        fraction = str(part).strip() if part is not None else ""
        offset = str(tag(36881 if original else 36880) or "").strip()
        if re.fullmatch(r"[+-](?:0\d|1[0-4]):[0-5]\d", offset) and not (
            offset[1:3] == "14" and offset[4:] != "00"
        ):
            zone = offset
            minutes = (int(offset[1:3]) * 60 + int(offset[4:])) * (1 if offset[0] == "+" else -1)
            at = local - 60 * minutes
        elif offset:
            detail["clockIssue"] = "invalidZone"
        if re.fullmatch(r"[0-9]{1,9}", fraction):
            # Keep the decimal digits and integral second before float
            # rounding. Adjacent exposures may alias at Unix epoch scale.
            detail["fraction"] = fraction
            detail["clockSecond"] = int(at if at is not None else local)
            delta = float("0." + fraction)
            local += delta
            if at is not None:
                at += delta
            precision = max(1, 10 ** (3 - len(fraction)))
        elif fraction:
            detail.setdefault("clockIssue", "invalidFraction")
    except (ValueError, OverflowError, OSError):
        pass
    return {
        "camera": camera,
        "model": model[:96],
        "clock": raw[:20],
        "local": local,
        "zone": zone,
        "utc": at,
        "precisionMs": precision,
        **detail,
    }


def _capture_tags(exif, extra):
    def tag(key):
        return extra.get(key, exif.get(key))

    return _trusted_readings(_clock(tag, capture_only=True))


def canon_tags(path):
    """Read Canon container metadata only, stopping before preview and media data."""
    from pixcull.io.studio_preview import _box

    with path.open("rb") as stream:
        data = stream.read(256 * 1024)
    if data[4:12] != b"ftypcrx ":
        raise ValueError("不是可识别的 CR3 容器")
    for marker in (b"PRVW", b"mdat"):
        data = data.partition(marker)[0]
    primary, extra = Image.Exif(), Image.Exif()
    primary.load(_box(data, b"CMT1"))
    if b"CMT2" in data:
        extra.load(_box(data, b"CMT2"))
    return primary, extra


def capture_info(path):
    """Read original clock/body metadata without decoding a RAW or using a preview."""
    if path.suffix.lower() == ".cr3":
        return _capture_tags(*canon_tags(path))
    if path.suffix.lower() in RAW_EXTS:
        with path.open("rb") as stream:
            if stream.read(4) not in (b"II*\x00", b"MM\x00*"):
                return {}
            stream.seek(0)
            exif = Image.Exif()
            exif.load_from_fp(stream)
            return _capture_tags(exif, exif.get_ifd(IFD.Exif) if 34665 in exif else {})
    with Image.open(path) as image:
        exif = image.getexif()
        return _capture_tags(exif, exif.get_ifd(IFD.Exif) if 34665 in exif else {})


def _trusted_readings(clock):
    """Keep EXIF text for inspection, but expose only usable numeric capture times."""
    if capture_issue(clock):
        clock.update(local=None, utc=None, precisionMs=1000)
        clock.pop("clockSecond", None)
        clock.pop("fraction", None)
    return clock


def describe(path):
    photo = load_preview(path, 600) if path.suffix.lower() in RAW_EXTS else Image.open(path)
    if photo is None:
        raise ValueError("无可用预览")
    with photo as image:
        exif = image.getexif()
        extra = exif.get_ifd(IFD.Exif) if 34665 in exif else {}

        def tag(key):
            return extra.get(key, exif.get(key))

        width, height = image.size
        if tag(274) in (5, 6, 7, 8):
            width, height = height, width
        if path.suffix.lower() not in RAW_EXTS:
            # Reading EXIF may have advanced the PNG stream before verify().
            with Image.open(path) as check:
                check.verify()
        clock = _clock(tag)
        # A derivative's edit time is for display only, never a capture reference.
        clock_source = "capture" if tag(36867) else "file" if tag(306) else "unknown"
        if path.suffix.lower() in RAW_EXTS and image.info.get("pixcull_preview") != "embedded":
            # The LibRaw render need not carry camera metadata. Prefer the RAW header.
            try:
                original = capture_info(path)
            except (OSError, ValueError, TypeError, SyntaxError, IndexError, OverflowError):
                original = {}
            if original:
                clock = original
                clock_source = "capture" if original["clock"] else "unknown"
            else:
                clock_source = "unknown"
                clock["camera"] = None
        return {
            **_trusted_readings(clock | {"clockSource": clock_source}),
            "ev": _number(tag(37380)),
            "focal": _number(tag(37386)),
            "seconds": _number(tag(33434)),
            "iso": _number(tag(34855)),
            "focus": _number(tag(37382)),
            "width": width,
            "height": height,
            "raw": path.suffix.lower() in RAW_EXTS,
        }


def _signature(stat):
    # A retry may reuse an observation only for an unchanged file on the same
    # volume. The signature is local to this scan, not a content digest.
    values = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    return hashlib.sha256(repr(values).encode()).hexdigest()


def _cr3_complete(path, length):
    """Check bounded top-level CR3 extents, independent of the embedded JPEG.

    Offsets and media bytes can still be corrupt. An open-ended box cannot
    establish transfer completion without the source manifest.
    """
    offset = 0
    has_media = False
    with path.open("rb") as stream:
        for _ in range(4096):
            if offset == length:
                return has_media
            stream.seek(offset)
            header = stream.read(8)
            if len(header) < 8:
                return False
            size = int.from_bytes(header[:4], "big")
            kind = header[4:]
            head = 8
            if size == 1:
                extended = stream.read(8)
                if len(extended) != 8:
                    return False
                size = int.from_bytes(extended, "big")
                head = 16
            if size < head or offset + size > length:
                return False
            if not offset and (kind != b"ftyp" or size < head + 4 or stream.read(4) != b"crx "):
                return False
            if kind == b"mdat":
                if size == head:
                    return False
                has_media = True
            offset += size
    return False


def _scan_has_end(stream):
    """Pillow leaves a JPEG stream at the first scan, after APP/EXIF thumbnails."""
    start = stream.tell()
    try:
        stream.seek(-2, 2)
        if stream.read(2) == b"\xff\xd9":
            return True
        # Cameras can append a trailer. Don't count the EXIF thumbnail's EOI.
        stream.seek(start)
        last = b""
        while chunk := stream.read(65536):
            if b"\xff\xd9" in last + chunk:
                return True
            last = chunk[-1:]
        return False
    finally:
        stream.seek(start)


def read(index, item, source, now, previous=None):
    name = item["name"]
    serial = re.search(r"(\d+)$", Path(name).stem)
    row = {
        "i": index,
        "name": name,
        "sequence": serial.group(1) if serial else None,
        "card": name.split("/")[0] if "/" in name else None,
    }
    try:
        path = source()
        st = path.stat()
    except (OSError, ValueError):
        return row | {"state": "offline"}
    if not st.st_size or now - st.st_mtime < 1:
        return row | {"state": "pending"}
    signature = _signature(st)
    if signature == previous:
        return row | {"state": "unchanged", "signature": signature}
    try:
        if path.suffix.lower() == ".cr3" and not _cr3_complete(path, st.st_size):
            if signature != _signature(path.stat()):
                return row | {"state": "pending"}
            return row | {"state": "unverified"}
        metadata = describe(path)
        if path.suffix.lower() in {".jpg", ".jpeg"}:
            # Pillow's JPEG verify() only checks headers. Even an old file with
            # complete EXIF can still be missing the remainder of its scan data.
            with Image.open(path) as check:
                if check.format != "JPEG" or not _scan_has_end(check.fp):
                    raise ValueError("JPEG 尚未完整写入")
                check.draft("RGB", (512, 512))
                check.load()
        fingerprint = digest(path)
    except (FileNotFoundError, PermissionError):
        return row | {"state": "offline"}
    except (
        OSError,
        TypeError,
        ValueError,
        AttributeError,
        RuntimeError,
        Image.DecompressionBombError,
    ):
        try:
            if signature != _signature(path.stat()):
                return row | {"state": "pending"}
        except OSError:
            return row | {"state": "offline"}
        return row | {"state": "unreadable"}
    try:
        if signature != _signature(source().stat()):
            return row | {"state": "pending"}
    except (OSError, ValueError):
        return row | {"state": "offline"}
    return row | metadata | {"digest": fingerprint, "signature": signature, "state": "ready"}


def scan(request, p, state, items, source):
    start = request.get("start", 0)
    if type(start) is not int or not 0 <= start < len(items):
        raise ValueError("素材批次超出项目")
    now = time.time()
    count = request.get("count", 16)
    if type(count) is not int or not 1 <= count <= 16:
        raise ValueError("原片核查每批须为 1 到 16 张")
    stop = min(len(items), start + count)
    previous = request.get("previous", [None] * (stop - start))
    if (
        not isinstance(previous, list)
        or len(previous) != stop - start
        or any(
            value is not None
            and (not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value))
            for value in previous
        )
    ):
        raise ValueError("重试批次与上次扫描不符，请重新扫描")
    return {
        "next": stop,
        "total": len(items),
        "records": [
            read(i, items[i], lambda i=i: source(p, state, items[i]), now, previous[i - start])
            for i in range(start, stop)
        ],
    }


def capture_issue(row):
    """A file edit date is display metadata, never a synchronization point."""
    if row.get("clockSource") == "file":
        return "fileTime"
    if row.get("clockSource", "capture") != "capture":
        return "unknownTime"
    issue = row.get("clockIssue")
    if issue:
        return issue if issue in ("invalidZone", "invalidFraction") else "unknownTime"
    if row.get("utc") is None and row.get("local") is None:
        return "unknownTime"
    return None


def capture_stamp(row):
    domain = "utc" if row.get("utc") is not None else "local"
    fraction = row.get("fraction")
    # Different zero padding represents the same time. Missing precision
    # does not prove that a frame was captured exactly on the second.
    return (
        domain,
        row.get("clockSecond", row.get(domain)),
        fraction.rstrip("0") if fraction else None,
    )


def pair_reason(left, right):
    """Only original capture clocks in the same time domain support a match."""
    if not left.get("camera") or not right.get("camera"):
        return "unknownBody"
    if left["camera"] != right["camera"]:
        return "body"
    for row in (left, right):
        if issue := capture_issue(row):
            return issue
    if (left.get("utc") is None) != (right.get("utc") is None):
        return "zone"
    domain = "utc" if left.get("utc") is not None else "local"
    if left.get(domain) is None or right.get(domain) is None:
        return "unknownTime"
    if capture_stamp(left) != capture_stamp(right):
        if bool(left.get("fraction")) != bool(right.get("fraction")):
            return "precision"
        return "time"
    return None


def reconcile(records, expected=None):
    """Newer observation wins. Two renditions with the same stem remain distinct."""
    latest = {}
    for r in records:
        i = r["i"]
        if i not in latest or r.get("version", 0) > latest[i].get("version", 0):
            latest[i] = r
        elif r.get("version", 0) == latest[i].get("version", 0) and r != latest[i]:
            latest[i] = {"i": i, "version": r.get("version", 0), "state": "conflict"}
    contents = defaultdict(list)
    names = defaultdict(dict)
    variants = defaultdict(dict)
    cameras = defaultdict(list)
    unresolved = {}
    unknown = []
    for i, r in sorted(latest.items()):
        if r["state"] != "ready":
            unresolved[i] = r["state"]
            continue
        contents[r["digest"]].append(i)
        name = Path(r["name"])
        names[review_key(name.name)].setdefault(r["digest"], []).append(i)
        kind = (
            "raw" if r.get("raw") else "jpeg" if name.suffix.lower() in (".jpg", ".jpeg") else None
        )
        if kind:
            key = (name.parent, review_key(name.stem))
            variants[key].setdefault(kind, []).append(i)
        if r.get("camera"):
            cameras[r["camera"]].append(i)
        else:
            unknown.append(i)
    # A stem identifies candidates within one folder, never a cross-body
    # exposure. Keep conflicts inspectable without merging image identities.
    pairs, collisions = [], []
    for group in variants.values():
        if len(group) != 2:
            continue
        raw_ids, jpeg_ids = group["raw"], group["jpeg"]
        left, right = latest[raw_ids[0]], latest[jpeg_ids[0]]
        bodies = left.get("camera"), right.get("camera")
        both_utc = all(r.get("utc") is not None for r in (left, right))
        clock = "utc" if both_utc else "local"
        stamps = [r.get(clock) for r in (left, right)]
        if len(raw_ids) != 1 or len(jpeg_ids) != 1:
            reason = "ambiguous"
        elif all(bodies) and bodies[0] != bodies[1]:
            reason = "body"
        elif (
            "clockSource" in left
            or "clockSource" in right
            or left.get("clockIssue")
            or right.get("clockIssue")
        ) and (issue := capture_issue(left) or capture_issue(right)):
            reason = issue
        elif (left.get("utc") is None) != (right.get("utc") is None):
            reason = "zone"
        elif any("clockSource" in row or "fraction" in row for row in (left, right)):
            # Compare original decimal EXIF digits. Even adjacent exposures can
            # have identical float timestamps. Never pair an unidentified body.
            reason = pair_reason(left, right)
            if reason is None:
                pairs.append(group)
                continue
            if reason == "time":
                reason = clock
        elif all(
            type(t) in (float, int) and -62135596800 <= t <= 253402300799 for t in stamps
        ) and math.floor(stamps[0]) != math.floor(stamps[1]):
            # Legacy replay rows have only whole-second display evidence.
            reason = clock
        else:
            pairs.append(group)
            continue
        collisions.append({**group, "reason": reason})
    conflicts = sorted(k for k, versions in names.items() if len(versions) > 1)
    return {
        "observed": len(latest),
        "duplicates": [v for v in contents.values() if len(v) > 1],
        "nameConflicts": conflicts,
        # Group by the byte digest, return only project ordinals. The display
        # spelling, source folder and identity of each original stay unchanged.
        "nameGroups": [list(names[key].values()) for key in conflicts],
        "variants": pairs,
        "variantConflicts": collisions,
        "cameras": dict(cameras),
        "unknown": unknown,
        "unresolved": unresolved,
        "missing": sorted(set(expected or []) - set(cameras)),
    }


def calibrate(pairs):
    """Estimate an affine clock mapping from corresponding instants, validate any extra pairs."""
    if not 2 <= len(pairs) <= 64 or not all(
        len(p) == 2 and all(type(x) in (int, float) and math.isfinite(x) for x in p) for p in pairs
    ):
        raise ValueError("请提供至少两对有效时间锚点")
    src, ref = zip(*sorted(pairs), strict=True)
    if (
        any(b <= a for v in (src, ref) for a, b in zip(v, v[1:], strict=False))
        or src[-1] - src[0] < 10
    ):
        raise ValueError("锚点乱序、重叠或间隔过短")
    x = sum(src) / len(src)
    y = sum(ref) / len(ref)
    scale = sum((a - x) * (b - y) for a, b in zip(src, ref, strict=True)) / sum(
        (a - x) ** 2 for a in src
    )
    residual = max(abs((a - x) * scale + y - b) for a, b in zip(src, ref, strict=True))
    if abs(scale - 1) > 0.005 or residual > 1 or abs(y - x) > 26 * 3600:
        raise ValueError("机位时钟存在跳变或锚点不匹配，请分段校准")
    return {
        "anchor": x,
        "offset": y - x,
        "scale": scale,
        "ppm": (scale - 1) * 1e6,
        "error": residual,
    }


def align_captures(ids, field):
    """Bound short clock steps even when a long session masks them in the fit."""
    points = [(a.get(field), b.get(field)) for a, b in ids]
    mapping = calibrate(points)

    def resolution(row):
        ms = row.get("precisionMs", 1000)
        return ms / 1000 if type(ms) is int and ms in (1, 10, 100, 1000) else 1

    # At either endpoint the two quantized readings can be off by a tick.
    # A one-second EXIF timestamp cannot prove a sub-second jump.
    ordered = sorted(ids, key=lambda pair: pair[0][field])
    for (a, b), (c, d) in zip(ordered, ordered[1:], strict=False):
        delta = c[field] - a[field]
        change = d[field] - b[field] - delta
        tolerance = max(resolution(a), resolution(c)) + max(resolution(b), resolution(d))
        if abs(change) > delta * 0.005 + tolerance + 1e-6:
            raise ValueError("相邻锚点之间存在时钟跳变，请核对配对或分段校准")
    return mapping, ordered[0][0][field], ordered[-1][0][field]


def corrected(stamp, mapping):
    if stamp is None or not mapping:
        return stamp
    return mapping["anchor"] + mapping["offset"] + (stamp - mapping["anchor"]) * mapping["scale"]


def coverage(
    required,
    confirmed,
    candidates,
    *,
    pending,
    inspected,
    waiver="",
    closed=False,
    snooze=0,
    now=0,
    until=None,
):
    if not isinstance(waiver, str) or any(
        type(v) not in (int, float) or not 0 <= v <= 253402300799
        for v in ([snooze, until] if until is not None else [snooze])
    ):
        raise ValueError("请检查豁免说明或补拍提醒时间")
    expired = until is not None and now >= until
    accepted = set(confirmed)
    choices = list(dict.fromkeys(i for i in candidates if i not in accepted))
    if waiver.strip():
        state = "waived"
    elif len(accepted) >= required:
        state = "met"
    elif pending:
        state = "waiting"
    elif choices:
        state = "review"
    elif not inspected:
        state = "unknown"
    else:
        state = "gap"
    return {
        "state": state,
        "evidence": choices[:3],
        "remaining": max(0, required - len(accepted)),
        "expired": expired,
        "alert": state == "gap" and not closed and snooze <= now and not expired,
    }


def subtitles(text, *, include_index=False):
    """SRT timings use seconds, never a nominal frame rate or assumed camera timezone."""
    if not isinstance(text, str) or len(text) > 500000:
        raise ValueError("字幕文本过大")

    def seconds(token):
        hh, mm, ss, ms = map(int, re.split(r"[:,.]", token))
        if hh > 99 or mm > 59 or ss > 59:
            raise ValueError("字幕时间码无效")
        return hh * 3600 + mm * 60 + ss + ms / 1000

    out = []
    clean = text.lstrip("\ufeff").replace("\r\n","\n").replace("\r","\n").strip("\n")
    for block in re.split(r"\n[ \t]*\n+", clean):
        lines = block.split("\n")
        lines[0] = lines[0].strip()
        if len(lines) < 3 or not lines[0].isdigit():
            raise ValueError("需要带序号与时间码的 SRT 字幕")
        tokens = re.split(r"\s*-->\s*", lines[1])
        if len(tokens) != 2 or not all(
            re.fullmatch(r"[0-9]{2}:[0-9]{2}:[0-9]{2}[,.][0-9]{3}", x) for x in tokens
        ):
            raise ValueError("字幕时间码无法读取")
        start, end = map(seconds, tokens)
        if start >= end:
            raise ValueError("字幕结束时间必须晚于起始时间")
        out.append({"start": start, "end": end, "text": "\n".join(lines[2:])})
        if include_index:
            if not re.fullmatch(r"[0-9]{1,12}", lines[0]):
                raise ValueError("字幕序号最多 12 位数字")
            out[-1]["sourceIndex"] = int(lines[0])
    return out


def _video_time(value):
    if type(value) not in (int, float) or not 0 <= value < 360000:
        raise ValueError("视频位置须在 0 到 100 小时之间")
    return value


def _video_index(cues, frames, start, rate=1.0):
    """Keep one ordered index even if thousands of subtitles overlap a long burst."""
    from bisect import bisect_left

    if type(start) not in (int, float) or not math.isfinite(start):
        raise ValueError("请先校准视频起点")
    timeline = sorted((r["at"], r["i"]) for r in frames if r.get("at") is not None)
    # Subtract the epoch before scaling. Round microseconds to absorb floating
    # point cancellation at exact subtitle boundaries, not to whole frames.
    times = [round((at - start) / rate, 6) for at, _ in timeline]
    order = [i for _, i in timeline]
    matches = []
    for cue in cues:
        lo = bisect_left(times, cue["start"])
        hi = bisect_left(times, cue["end"])
        matches.append(
            cue | {"first": lo, "count": hi - lo, "photos": order[lo : min(lo + 12, hi)]}
        )
    return matches, order


def match_subtitles(cues, frames, start):
    return _video_index(cues, frames, start)[0]


_RATES = {
    "23.976": (24000, 1001),
    "29.97": (30000, 1001),
    "59.94": (60000, 1001),
    **{str(f): (f, 1) for f in (24, 25, 30, 48, 50, 60, 100, 120)},
}


def _frame_table(req, fps):
    """A contiguous run of observed presentation times and its exclusive end in µs."""
    raw = req.get("frameTable", "")
    if not isinstance(raw, str) or len(raw) > 500000:
        raise ValueError("逐帧时间表最多 50 万字符")
    if not raw.strip():
        return 0, []
    if fps != "vfr":
        raise ValueError("逐帧时间表仅用于可变帧率")
    lines = raw.strip().splitlines()
    if not 2 <= len(lines) <= 20001:
        raise ValueError("请提供连续的 1 至 20000 帧及结束边界")
    stamps = []
    first = 0
    for i, line in enumerate(lines):
        pair = re.fullmatch(r"\s*([0-9]{1,9}|end)[\s,，]+([0-9]{1,12})\s*", line)
        if not pair or (pair[1] == "end") != (i == len(lines) - 1):
            raise ValueError(f"第 {i+1} 行请填帧号与微秒，最后一行请填 end 与结束微秒")
        if not i:
            first = int(pair[1])
        elif pair[1] != "end" and int(pair[1]) != first + i:
            raise ValueError(f"时间表第 {i+1} 行帧号不连续，请核对缺帧")
        at = int(pair[2])
        if at > 360000000000 or (stamps and at <= stamps[-1]):
            raise ValueError(f"时间表第 {i+1} 行须按显示时间递增，且不超过 100 小时")
        stamps.append(at)
    return first, stamps


def _trim_edits(req, count):
    rows = req.get("cueEdits", [])
    if not isinstance(rows, list) or len(rows) > count:
        raise ValueError("请核对镜头表的条目数量")
    edits = {}
    for row in rows:
        if not isinstance(row, list) or len(row) != 3 or any(type(v) is not int for v in row):
            raise ValueError("片段序号、入点与出点应为整数毫秒")
        i, start, end = row
        if not 0 <= i < count or i in edits or not 0 <= start < end < 360000000:
            raise ValueError("请核对片段序号，出点须晚于入点，且在 100 小时以内")
        edits[i] = (start, end)
    return edits


def _cue_grid(req, cues):
    from bisect import bisect_left
    # Integer milliseconds on the supplied media timeline. Never assume a
    # constant frame rate or that subtitle zero is the first camera timestamp.
    offset = req.get("audioOffsetMs", 0)
    fps = req.get("fps", "")
    if type(offset) is not int or abs(offset) > 3600000:
        raise ValueError("音频偏移须为一小时以内的整数毫秒")
    if not isinstance(fps, str) or (fps not in ("", "vfr") and fps not in _RATES):
        raise ValueError("请选择帧率或使用可变帧率时间线")
    rate = _RATES.get(fps)
    first, stamps = _frame_table(req, fps)
    edits = _trim_edits(req, len(cues))
    previous = 0
    for i, cue in enumerate(cues):
        manual = cue.get("source") == "clip"
        cue["source"] = "clip" if manual else "srt"
        cue["originalMs"] = [round(cue[k] * 1000) for k in ("start", "end")]
        cue["edited"] = i in edits
        cue["frameSource"] = "cfr" if rate else "time"
        for j, field in enumerate(("start", "end")):
            value = cue[field] * 1000
            if abs(value - round(value)) > 1e-5:
                raise ValueError("时间点最多保留三位小数")
            stamp = round(value) + (0 if manual else offset)
            if not 0 <= stamp < 360000000:
                raise ValueError("偏移后字幕超出 0 到 100 小时范围，未截断")
            if i in edits:
                stamp = edits[i][j]  # Edited points are already on the media timeline.
            cue[field] = stamp / 1000
            if rate:
                numerator, denominator = rate
                divisor = 1000 * denominator
                # A frame belongs iff its presentation instant falls in [start,end).
                cue[field + "Frame"] = (stamp * numerator + divisor - 1) // divisor
        if stamps:
            begin, finish = (round(cue[k] * 1000000) for k in ("start", "end"))
            if stamps[0] <= begin and finish <= stamps[-1]:
                cue["frameSource"] = "pts"
                cue["startFrame"] = first + bisect_left(stamps, begin)
                cue["endFrame"] = first + bisect_left(stamps, finish)
            else:
                cue["frameSource"] = "outside"
        cue["gapMs"] = cue["overlapMs"] = 0
    for n, cue in enumerate(
        sorted((c for c in cues if c["source"] == "srt"), key=lambda c: c["start"])
    ):
        start, end = round(cue["start"] * 1000), round(cue["end"] * 1000)
        if n:
            cue["gapMs"] = max(0, start - previous)
            cue["overlapMs"] = max(0, min(end, previous) - start)
        previous = max(previous, end)
    return {
        "fps": fps, "rate": list(rate) if rate else None, "audioOffsetMs": offset,
        "frameCount": max(0, len(stamps) - 1),
    }


def _video_matches(req, timeline, records, ref_camera):
    srt = req.get("srt", "")
    if not isinstance(srt, str):
        raise ValueError("请提供 SRT 字幕文本")
    cues = subtitles(srt, include_index=True) if srt.strip() else []
    clip = req.get("clip")
    if clip is not None:
        if not isinstance(clip, list) or len(clip) != 2:
            raise ValueError("请同时填写片段起止位置")
        begin, end = map(_video_time, clip)
        if begin >= end:
            raise ValueError("片段结束时间必须晚于起始时间")
        cues.insert(0, {"start": begin, "end": end, "text": "手选片段", "source":"clip"})
    if not cues:
        if any(req.get(k) for k in ("cueEdits", "frameTable", "videoAnchors")):
            raise ValueError("请先添加手选片段或字幕")
        return [], None
    grid = _cue_grid(req,cues)
    ref = req.get("videoStart")
    if type(ref) is not int or not 0 <= ref < len(timeline) or timeline[ref]["at"] is None:
        raise ValueError("请选择有拍摄时间的照片作为视频零点或同步点")
    basis = timeline[ref]["basis"]

    def clock_group(point):
        if point["adjusted"]:
            return ref_camera
        return records[point["i"]].get("camera")

    # Local clocks are comparable only on the known body or after alignment.
    clock = clock_group(timeline[ref])
    comparable = [
        r
        for r in timeline
        if r["at"] is not None
        and r["basis"] == basis
        and (basis == "utc" or r["i"] == ref or (clock and clock_group(r) == clock))
    ]
    position = _video_time(req.get("videoAt", 0))
    stamp = timeline[ref]["at"]
    other = req.get("videoEnd")
    extra = req.get("videoAnchors", [])
    if not isinstance(extra, list) or len(extra) > 30:
        raise ValueError("最多追加 30 对视频同步点")
    anchors = [(stamp, position)]
    rates = []
    if extra or other is not None or req.get("videoUntil") is not None:
        valid = {r["i"] for r in comparable}
        for pair in [[other, req.get("videoUntil")], *extra]:
            if not isinstance(pair, list) or len(pair) != 2:
                raise ValueError("每个同步点请提供原片序号和视频位置")
            i, until = pair
            if type(i) is not int or i == ref or i not in valid:
                raise ValueError("视频同步点应来自同一时间线上的另一张原片")
            until = _video_time(until)
            last, at = anchors[-1]
            span = until - at
            if span < 10:
                raise ValueError("视频同步点需按先后顺序，间隔至少 10 秒")
            instant = timeline[i]["at"]
            slope = (instant - last) / span
            if abs(slope - 1) > 0.005:
                raise ValueError("视频与机身时钟差异过大，请核对同步点或分段校准")
            rates.append(slope)
            anchors.append((instant, until))
    rate = rates[0] if rates else 1.0
    start = stamp - position * rate
    if len(rates) > 1:
        from bisect import bisect_right

        instants = [r[0] for r in anchors]

        def aligned_time(instant):
            j = max(0, min(len(rates) - 1, bisect_right(instants, instant) - 1))
            return anchors[j][1] + (instant - instants[j]) / rates[j]

        # Work on a separate view. The field report keeps its original clock.
        comparable = [dict(r, at=aligned_time(r["at"])) for r in comparable]
        matches, order = _video_index(cues, comparable, 0)
    else:
        matches, order = _video_index(cues, comparable, start, rate)
    for cue in matches:
        cue["extrapolated"] = bool(rates) and (
            cue["start"] < position or cue["end"] > anchors[-1][1]
        )
    return matches, {
        **grid,
        "basis": basis,
        "origin": start,
        "ppm": (rate - 1) * 1e6 if len(rates) == 1 else None,
        "segmentsPpm": [(r - 1) * 1e6 for r in rates],
        "order": order,
        "skipped": len(timeline) - len(order),
    }


def review_field(req, items):
    """A read-only simulation of the current local transfer. It grants no delivery credit."""
    records = req.get("records")
    if (
        not isinstance(records, list)
        or len(records) != len(items)
        or any(
            not isinstance(r, dict)
            or type(r.get("i")) is not int
            or r["i"] != i
            or r.get("name") != items[i]["name"]
            or r.get("state") not in ("ready", "pending", "unreadable", "offline", "unverified")
            or (
                r["state"] == "ready"
                and (
                    not isinstance(r.get("digest"), str)
                    or not r["digest"]
                    or (r.get("camera") is not None and not isinstance(r["camera"], str))
                )
            )
            for i, r in enumerate(records)
        )
    ):
        raise ValueError("素材批次不完整或已改变，请重新扫描")
    report = reconcile(records)
    mapping = None
    camera = None
    ref_camera = field = None
    pairs = req.get("pairs", [])
    if not isinstance(pairs, list) or len(pairs) > 64:
        raise ValueError("请提供 2 到 64 对机位锚点")
    if pairs:
        ids = []
        for pair in pairs:
            if (
                not isinstance(pair, list)
                or len(pair) != 2
                or any(type(i) is not int or i not in range(len(records)) for i in pair)
            ):
                raise ValueError("机位锚点编号超出范围")
            if any(records[i]["state"] != "ready" for i in pair):
                raise ValueError("锚点照片尚未就绪，请重试传输后再校准")
            if any(capture_issue(records[i]) for i in pair):
                raise ValueError("机位锚点缺少可信拍摄时间，请改选原片")
            ids.append(tuple(records[i] for i in pair))
        devices = {(a.get("camera"), b.get("camera")) for a, b in ids}
        camera, ref_camera = next(iter(devices))
        if len(devices) != 1 or not camera or not ref_camera or camera == ref_camera:
            raise ValueError("请在同一对已知机身之间选择两组对应照片")
        if any((a.get("utc") is None) != (b.get("utc") is None) for a, b in ids):
            raise ValueError("两台机位的时区信息不完整，请先核对拍摄时钟")
        if len({a.get("utc") is None for a, b in ids}) > 1:
            raise ValueError("不要混用本地时钟和 UTC 锚点")
        field = "local" if ids[0][0].get("utc") is None else "utc"
        mapping, first, last = align_captures(ids, field)
    timeline = []
    for row in records:
        ready = row["state"] == "ready"
        issue = capture_issue(row) if ready else None
        if not ready or issue:
            point = {"i": row["i"], "basis": "unknown", "at": None, "adjusted": False}
            if issue:
                point["issue"] = issue
            timeline.append(point)
            continue
        stamp = row.get("utc")
        basis = "utc"
        if stamp is None:
            stamp = row.get("local")
            basis = "local"
        if stamp is not None and (
            type(stamp) not in (int, float)
            or not math.isfinite(stamp)
            or not -62135596800 <= stamp <= 253402300799
        ):
            raise ValueError("拍摄时钟无效")
        # A wall-clock offset is not a UTC correction (or vice versa).
        adjusted = stamp is not None and basis == field and row.get("camera") == camera
        timeline.append(
            {
                "i": row["i"],
                "basis": basis,
                "at": corrected(stamp, mapping if adjusted else None),
                "adjusted": adjusted,
                **({"extrapolated": True} if adjusted and not first <= stamp <= last else {}),
            }
        )
    cues, video = _video_matches(req, timeline, records, ref_camera)
    return {
        "summary": report,
        "clock": mapping,
        "camera": camera,
        "clockBasis": field,
        "referenceCamera": ref_camera,
        "timeline": timeline,
        "cues": cues,
        "video": video,
    }


def _field_sources(request, rows, brief):
    """Only inventory names, observed wall clocks and opt-in manual links."""
    linked = {}
    include = request.get("includeLinks", False)
    if type(include) is not bool or (include and not brief):
        raise ValueError("请先确认拍摄清单的关联范围")
    if include:
        for item in brief["items"]:
            if item["forbidden"] or item.get("optional"):
                continue
            # Repeated labels with different instructions must not share links.
            raw = item["raw"].strip()
            if raw in linked:
                linked[raw] = []
                continue
            linked[raw] = [
                i
                for i in item["indices"]
                if type(i) is int and 0 <= i < len(rows)
            ]
    clocks = request.get("captureTimes", [None] * len(rows))
    if (
        not isinstance(clocks, list)
        or len(clocks) != len(rows)
        or any(
            t is not None and (type(t) not in (int, float) or not -62135596800 <= t <= 253402300799)
            for t in clocks
        )
    ):
        raise ValueError("拍摄时间与当前项目不符，请重新扫描")
    sources = [
        {"name": row["name"], "signature": {"at": t}} for row, t in zip(rows, clocks, strict=True)
    ]
    return sources, linked


def _missing_bodies(roster, known):
    """A different body cannot take the place of an expected camera."""
    if "required" not in roster and "observed" not in roster:
        return False
    required, observed = roster.get("required"), roster.get("observed")
    for group in (required, observed):
        if (
            not isinstance(group, list)
            or any(not isinstance(i, str) or not re.fullmatch("[0-9a-f]{16}", i) for i in group)
            or len(set(group)) != len(group)
        ):
            raise ValueError("机身清单无效，请重新扫描")
    if len(observed) != known or not required:
        raise ValueError("机身数量与清单不符，请重新扫描")
    return not set(required).issubset(observed)


def milestones(request, rows, *, brief=None):
    from pixcull.studio_brief import banned, parse, recall

    sources, linked = _field_sources(request, rows, brief)
    checks = []
    excluded = 0
    evidence = request.get("feedback", {})
    roster = request.get("roster", {})
    if not isinstance(roster, dict) or not isinstance(evidence, dict):
        raise ValueError("请检查机位和阶段记录")
    expected = roster.get("expected")
    known = roster.get("known", 0)
    if (
        (expected is not None and (type(expected) is not int or not 1 <= expected <= 999))
        or type(known) is not int
        or not 0 <= known <= len(rows)
    ):
        raise ValueError("机身数无效，请重新扫描")
    missing_bodies = _missing_bodies(roster, known)
    incomplete = (
        missing_bodies
        or roster.get("blocked", False) is not False
        or (expected is not None and known < expected)
    )
    now = time.time()
    unavailable = request.get("unavailable", [])
    if not isinstance(unavailable, list) or any(
        type(i) is not int or not 0 <= i < len(rows) for i in unavailable
    ):
        raise ValueError("待核原片超出项目范围，请重新扫描")
    unavailable = set(unavailable)
    # Groups come from the byte digest in the current transfer review. Names,
    # sequence numbers and adjacent frames are not evidence of a duplicate.
    duplicates = request.get("duplicates", [])
    if not isinstance(duplicates, list):
        raise ValueError("请重新核对重复内容组")
    identity = {}
    for group in duplicates:
        if not isinstance(group, list) or len(group) < 2:
            raise ValueError("请重新核对重复内容组")
        for i in group:
            if type(i) is not int or not 0 <= i < len(rows) or i in identity:
                raise ValueError("请重新核对重复内容组")
            identity[i] = group[0]
    # Disabling positive hints must never re-enable a prohibited photo. Apply
    # the restriction to all observed copies, even when the restricted index
    # is not the first member of a group. Never infer copies from filenames.
    restricted = set()
    if brief:
        restricted = banned(brief) | set(brief.get("cancelled", []))
        blocked_groups = {identity[i] for i in restricted if i in identity}
        restricted.update(i for i, key in identity.items() if key in blocked_groups)
    rules = parse(request["text"])
    occurrences = Counter(rule["raw"].strip() for rule in rules)
    for index, rule in enumerate(rules):
        if rule["unclear"]:
            raise ValueError(f"请先拆开第 {rule['sourceLine']} 行有歧义的要求")
        if rule["forbidden"] or rule.get("optional"):
            excluded += 1
            continue
        info = evidence.get(str(index), {})
        if not isinstance(info, dict):
            raise ValueError("请检查阶段记录")
        reasons = {}
        raw = rule["raw"].strip()
        if occurrences[raw] == 1:
            for i in linked.get(raw, []):
                reasons[i] = ["link"]
        for hit in recall(sources, rule):
            cues = reasons.setdefault(hit["i"], [])
            if hit["text"]:
                cues.append("name")
            if hit["time"]:
                cues.append("time")
        candidates = list(reasons)
        confirmed = info.get("confirmed", [])
        dismissed = info.get("dismissed", [])
        if (
            not isinstance(confirmed, list)
            or not isinstance(dismissed, list)
            or any(type(i) is not int or not 0 <= i < len(rows) for i in [*confirmed, *dismissed])
        ):
            raise ValueError("反馈照片超出范围")
        if set(confirmed) & set(dismissed):
            raise ValueError("同一张照片不能同时确认和排除")
        # Keep feedback reversible across a disconnection. An unavailable
        # photo can be neither a candidate nor proof that a stage was covered.
        held = sorted((set(confirmed) & unavailable) - restricted)
        held_dismissed = sorted(set(dismissed) & unavailable)
        represented = {identity.get(i, i) for i in dismissed if i not in unavailable}
        accepted, options, repeated = [], [], []
        for indices, dest in ((confirmed, accepted), (candidates, options)):
            for i in indices:
                if i in restricted or i in unavailable or i in dismissed:
                    continue
                key = identity.get(i, i)
                if key in represented:
                    if i not in accepted:
                        repeated.append(i)
                else:
                    represented.add(key)
                    dest.append(i)
        state = coverage(
            rule["minimum"],
            accepted,
            options,
            pending=incomplete or bool(unavailable) or request.get("transferred") is not True,
            inspected=info.get("inspected") is True,
            waiver=info.get("waiver", ""),
            closed=info.get("closed") is True,
            snooze=info.get("snooze", 0),
            until=info.get("until"),
            now=now,
        )
        # A known missing body or file takes priority even when enough
        # photographs are already confirmed on a different card.
        if (incomplete or unavailable) and state["state"] == "met":
            state["state"] = "waiting"
        checks.append(
            {
                "index": index,
                "label": rule["label"],
                "held": held,
                "heldDismissals": held_dismissed,
                "transferPending": request.get("transferred") is not True or bool(incomplete or unavailable),
                "withheld": len(set(confirmed) & restricted),
                "counted": accepted,
                "reasons": [reasons[i] for i in state["evidence"]],
                "repeated": len(set(repeated)),
                **state,
            }
        )
    return {"stages": checks, "excluded": excluded, "restricted": sorted(restricted)}


def _read_handoff(raw):
    """Treat the peer snapshot as untrusted data, never as a list of actions."""

    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError
        return obj

    def fingerprint(value):
        return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value)

    try:
        if not isinstance(raw, str) or len(raw) > 65536:
            raise ValueError
        doc = json.loads(raw, object_pairs_hook=unique)
        if (
            not isinstance(doc, dict)
            or set(doc) != {"schema", "project", "batch", "conditions", "stages"}
            or doc["schema"] != "pixcull.field.v1"
            or not all(fingerprint(doc[k]) for k in ("project", "batch", "conditions"))
            or not isinstance(doc["stages"], dict)
            or not 1 <= len(doc["stages"]) <= 80
        ):
            raise ValueError
        for key, entry in doc["stages"].items():
            if (
                not fingerprint(key)
                or not isinstance(entry, dict)
                or set(entry) != {"state", "evidence", "reminder", "cue", "count"}
                or type(entry["count"]) is not int
                or not 0 <= entry["count"] <= 1_000_000
                or entry["cue"] not in ("silent", "active", "muted", "deferred", "expired")
                or entry["state"] not in ("waiting", "unknown", "review", "gap", "waived", "met")
                or not fingerprint(entry["evidence"])
                or not fingerprint(entry["reminder"])
            ):
                raise ValueError
    except (ValueError, RecursionError):
        raise ValueError("交接摘要无效，请选择由现场核查导出的摘要") from None
    return doc


def handoff(request, items, stages, source):
    """Compare two snapshots from the same project revision. No feedback is applied."""
    from pixcull.studio_brief import parse

    packet = request["handoff"]
    if not isinstance(packet, dict) or set(packet) not in ({"files"}, {"files", "peer"}):
        raise ValueError("请重新生成交接摘要")
    peer = _read_handoff(packet["peer"]) if "peer" in packet else None
    project = token("field", request["id"], request["revision"])
    if peer and peer["project"] != project:
        raise ValueError("项目或版本不一致，请用同一版项目核对")
    rules = [r["raw"].strip() for r in parse(request["text"])]
    if not stages or len(set(rules)) != len(rules):
        raise ValueError("请区分重名阶段，并保留至少一项必拍要求")
    files = packet["files"]
    if not isinstance(files, list) or len(files) != len(items) or request.get("unavailable"):
        raise ValueError("还有原片待核，请先完成扫描")
    fingerprints = []
    for i, pair in enumerate(files):
        if (
            not isinstance(pair, list)
            or len(pair) != 2
            or not all(isinstance(x, str) and re.fullmatch("[a-f0-9]{64}", x) for x in pair)
        ):
            raise ValueError("原片记录不完整，请重新扫描")
        try:
            if _signature(source(i).stat()) != pair[1]:
                raise ValueError
        except (OSError, ValueError):
            raise ValueError("原片离线或状态已变，请重新扫描后再交接") from None
        fingerprints.append(pair[0])
    batch = token(project, fingerprints)
    if peer and peer["batch"] != batch:
        raise ValueError("两边的原片批次不同，请核对传输后重新扫描")
    doc = {
        "schema": "pixcull.field.v1",
        "project": project,
        "batch": batch,
        "conditions": token(
            batch,
            request.get("roster"),
            request.get("includeLinks", False),
            request.get("transferred") is True,
            sorted(rules),
        ),
        "stages": {},
    }
    differences = []
    for stage in stages:
        index = stage["index"]
        key = token(project, rules[index])
        info = request.get("feedback", {}).get(str(index), {})
        cue = "silent"
        if stage["state"] == "gap":
            if stage["expired"]:
                cue = "expired"
            elif info.get("closed") is True:
                cue = "muted"
            else:
                cue = "active" if stage["alert"] else "deferred"
        item = {
            "state": stage["state"],
            "cue": cue,
            "count": len(stage["counted"]),
            "evidence": token(
                key,
                sorted(stage["counted"]),
                sorted(info.get("dismissed", [])),
                stage["evidence"],
                stage["reasons"],
                info.get("inspected") is True,
                info.get("waiver", ""),
            ),
            "reminder": token(
                key,
                info.get("closed") is True,
                info.get("snooze", 0),
                info.get("until"),
                stage["alert"],
                stage["expired"],
            ),
        }
        doc["stages"][key] = item
        if peer:
            other = peer["stages"].get(key)
            if not other:
                raise ValueError("拍摄阶段不同，请核对清单，未合并任何记录")
            if other != item:
                differences.append(
                    {
                        "index": index,
                        "peer": other["state"],
                        "local": stage["state"],
                        "localCue": item["cue"],
                        "peerCue": other["cue"],
                        "localCount": item["count"],
                        "peerCount": other["count"],
                        "fields": [
                            field
                            for field, keys in (
                                ("state", ("state",)),
                                ("evidence", ("evidence", "count")),
                                ("reminder", ("reminder", "cue")),
                            )
                            if any(item[k] != other[k] for k in keys)
                        ],
                    }
                )
    if not peer:
        return {"snapshot": doc}
    if set(doc["stages"]) != set(peer["stages"]):
        raise ValueError("拍摄阶段不同，请核对清单，未合并任何记录")
    return {
        "conditionsChanged": doc["conditions"] != peer["conditions"],
        "differences": differences,
    }


def wild_loupe(frame, request, pressured):
    """Read three matching, unscaled samples in the current display geometry."""
    import base64
    import io

    from PIL import Image

    from pixcull.io.formats import RAW_EXTS
    from pixcull.io.loader import load_image_for_display

    i, path, recipe = frame
    points = request.get("points")
    preview = request.get("preview")
    if (
        not isinstance(points, list)
        or len(points) != 5
        or not all(
            isinstance(pt, list)
            and len(pt) == 2
            and all(type(v) in (int, float) and 0 <= v <= 1 for v in pt)
            for pt in points
        )
        or not isinstance(preview, list)
        or len(preview) != 2
        or not all(type(v) is int and 0 < v <= 4096 for v in preview)
    ):
        raise ValueError("请在同一帧内标出主体两端、眼部、翼尖与背景")
    raw = path.suffix.lower() in RAW_EXTS
    if pressured():
        costly = raw or bool(recipe)
        if not costly:
            with Image.open(path) as header:
                costly = header.width * header.height > 12_000_000
        if costly:
            raise ValueError("当前资源紧张，请稍后手动重试原尺寸对照")
    if recipe:
        from pixcull.studio_edit import render

        image = render(path, recipe, 65535)
    else:
        image = load_image_for_display(path, max_side=65535)
    if image is None:
        raise ValueError("无法读取原尺寸画面，可保留预览取点")
    with image:
        w, h = image.size
        scale = min(1, 4096 / max(w, h))
        if max(w, h) >= 65535 or abs(w * scale - preview[0]) > 1 or abs(h * scale - preview[1]) > 1:
            raise ValueError("原尺寸画面与预览比例不符，请核对方向、裁切或 RAW 内嵌预览")

        def coord(pt):
            return (min(w - 1, math.floor(pt[0] * w)), min(h - 1, math.floor(pt[1] * h)))

        a, b, *centers = map(coord, points)
        span = math.floor(math.dist(a, b))
        distinct = all(math.dist(c, d) >= 8 for k, c in enumerate(centers) for d in centers[:k])
        crops = []
        # Copy into clean buffers to strip input metadata. Transparent margins
        # locate the edge without shifting the sampled centre or stretching pixels.
        for x, y in centers:
            box = (max(0, x - 48), max(0, y - 48), min(w, x + 48), min(h, y + 48))
            with (
                image.crop(box) as patch,
                Image.new("RGBA", (96, 96)) as tile,
                io.BytesIO() as stream,
            ):
                tile.paste(patch, (box[0] - x + 48, box[1] - y + 48))
                tile.save(stream, format="PNG", compress_level=1)
                crops.append(
                    {
                        "x": x,
                        "y": y,
                        "edge": patch.size != (96, 96),
                        "data": base64.b64encode(stream.getvalue()).decode("ascii"),
                    }
                )
    return {
        "index": i,
        "size": [w, h],
        "span": span,
        "distinct": distinct,
        "crops": crops,
        "basis": "当前配方" if recipe else "RAW 显影" if raw else "原图",
    }
