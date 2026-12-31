"""Content evidence for optional duplicate, same-camera burst and lookalike groups."""

import hashlib
import math
from collections import Counter, defaultdict
from datetime import datetime

import numpy as np
from PIL import Image


def features(photo):
    import cv2
    from PIL.ExifTags import IFD

    thumb = np.asarray(photo.convert("RGB").resize((32, 32), Image.Resampling.BILINEAR))
    gray = cv2.cvtColor(thumb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    low = cv2.dct(gray)[:8, :8].flatten()[1:]
    data = {
        "bits": np.packbits(low > np.median(low)).tobytes().hex(),
        "rgb": thumb.mean(axis=(0, 1)).round().astype(int).tolist(),
    }
    try:
        exif = photo.getexif()
        extra = exif.get_ifd(IFD.Exif) if 34665 in exif else {}
        serial = str(extra.get(42033) or exif.get(42033) or "").strip()
        date = extra.get(36867) or exif.get(36867) or exif.get(306)
        if date:
            dt = datetime.strptime(str(date), "%Y:%m:%d %H:%M:%S")
            sub = str(extra.get(37521, exif.get(37521, "0")))
            fraction = float("0." + sub[:9]) if sub.isascii() and sub.isdigit() else 0
            data["at"] = (dt - datetime(1970, 1, 1)).total_seconds() + fraction
        if serial and date:
            data["camera"] = hashlib.sha256(
                (str(exif.get(272, "")) + "|" + serial).encode()
            ).hexdigest()[:16]
    except (AttributeError, ValueError, TypeError, KeyError, OSError, OverflowError):
        pass
    return data


def groups(rows, level, split):
    if type(level) is not int or level not in (1, 2, 3):
        raise ValueError("相似度档位无效")
    groups = []
    same = defaultdict(list)
    cameras = defaultdict(list)
    anchors = []
    distance = (4, 8, 13)[level - 1]
    seconds = (0.6, 1.5, 3)[level - 1]
    for i, r in enumerate(rows):
        if i in split:
            continue
        f = r.get("signature") or r.get("metrics", {}).get("signature", {})
        if f.get("digest"):
            same[f["digest"]].append(i)
        if "bits" not in f:
            continue
        b = int(f["bits"], 16)
        if f.get("camera") and "at" in f:
            cameras[f["camera"]].append((f["at"], i, b))
        for bits, rgb, members in anchors:
            if (b ^ bits).bit_count() <= distance and math.dist(rgb, f["rgb"]) <= (20, 38, 60)[
                level - 1
            ]:
                members.append(i)
                break
        else:
            anchors.append((b, f["rgb"], [i]))

    def add(kind, seq):
        if len(seq) > 1:
            seq = sorted(
                seq, key=lambda j: (rows[j]["manual"] != "keep", -(rows[j].get("score") or 0), j)
            )
            groups.append({"kind": kind, "indices": seq})

    for members in same.values():
        add("duplicate", members)
    for entries in cameras.values():
        seq = []
        last = bits = None
        for t, i, b in sorted(entries):
            if seq and (t - last > seconds or (bits ^ b).bit_count() > distance + 12):
                add("burst", seq)
                seq = []
            seq.append(i)
            last, bits = t, b
        add("burst", seq)
    for _, _, members in anchors:
        add("similar", members)
    return groups


def scan(items, source, rows):
    from pixcull.io.studio_preview import load_preview
    from pixcull.review import digest

    sizes = Counter(item["size"] for item in items)
    for i, r in enumerate(rows):
        f = dict(r.get("metrics", {}).get("signature", {}))
        path = source(i)
        if not f:
            img = load_preview(path, max_side=420)
            if img is not None:
                f = features(img)
        if sizes[items[i]["size"]] > 1:
            f["digest"] = digest(path)
        yield f
