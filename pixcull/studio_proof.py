"""Recompute delivery evidence from disk. Never use image resemblance to approve a file."""

import hashlib
import json
from collections import defaultdict
from pathlib import Path

from pixcull.studio_delivery import _key, _name


def digest(path):
    before = path.stat()
    with path.open("rb") as f:
        value = hashlib.file_digest(f, "sha256").hexdigest()
    after = path.stat()
    if (before.st_ino, before.st_size, before.st_mtime_ns) != (
        after.st_ino,
        after.st_size,
        after.st_mtime_ns,
    ):
        raise ValueError("文件正在变更，请重新核对")
    return value


def token(*fields):
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


def local(root, name):
    path = root / _name(name)
    if path.resolve() != path or not path.is_file():
        raise ValueError("文件不存在或包含链接")
    return path


def thumbnail(request):
    from pixcull.studio_edit import jpeg

    path = local(Path(request["folder"]).expanduser().resolve(strict=True), request["name"])
    if digest(path) != request["digest"]:
        raise ValueError("文件已变化，请重新核对")
    return jpeg(path, {}, 640)


def readable(path):
    """Catch truncation as well as malformed headers before offering approval."""
    from PIL import Image

    from pixcull.io.formats import RAW_EXTS

    try:
        if path.suffix.lower() in RAW_EXTS:
            import rawpy

            with rawpy.imread(str(path)) as raw:
                return raw.sizes.width > 0 and raw.sizes.height > 0
        with Image.open(path) as im:
            im.load()
        return True
    except Exception:
        return False


def _hashes(path):
    from pixcull.io.loader import load_image_for_display

    try:
        image = load_image_for_display(path, max_side=320)
        if image is None:
            return []
        im = image.convert("L")
        w, h = im.size
        result = []
        for crop in (0, 0.08, 0.16):
            tile = im.crop((w * crop, h * crop, w * (1 - crop), h * (1 - crop))).resize((9, 8))
            values = tile.tobytes()
            result.append(sum((values[i] > values[i + 1]) << i for i in range(72) if i % 9 != 8))
        return result
    except (OSError, ValueError):
        return []


def enrich(rows, doc, folder, store, request, write):
    from functools import lru_cache

    from pixcull.studio_edit import receipt_path

    version = doc["version"]
    originals = Path(request["originals"]).expanduser().resolve(strict=True)
    if not originals.is_dir() or originals == folder:
        raise ValueError("请分别指定原片和独立成品目录")
    receipt = receipt_path(folder)
    # Only trust an internal PixCull receipt under the user's own project root.
    proof = {}
    from pixcull.studio_receipt import project_for

    project = project_for(folder, store.parent.parent)
    if project and receipt.is_file() and not receipt.is_symlink():
        data = receipt.read_bytes()
        state_file = project / "state.json"
        if state_file.is_file() and not state_file.is_symlink():
            saved = json.loads(state_file.read_bytes()).get("recentExport", {})
            for entry in saved.get("variants", []):
                if project / entry["folder"] == folder and (
                    hashlib.sha256(data).hexdigest() != entry["digest"]
                ):
                    raise ValueError("输出凭据已变更，请检查原片与成品")
        proof = json.loads(data)
    history = store / "reviews.json"
    state = json.loads(history.read_bytes()) if history.exists() else {}
    known = defaultdict(set)
    files = {}
    sources = {}
    for r in rows:
        name = r["original"]
        if name and (originals / name).is_file():
            sources[name] = digest(local(originals, name))
            known[sources[name]].add(_key(name))
        for output in r["found"]:
            files[output] = digest(local(folder, output))
    damaged = {name for name in files if not readable(folder / name)}
    by_hash = defaultdict(list)
    for output, sha in files.items():
        by_hash[sha].append(output)
    approved = state.setdefault("approved", {})
    previous = state.get("last", {})
    current = {}
    pending = {}
    cancelled = doc["cancelled"]
    features = lru_cache(maxsize=512)(_hashes)
    budget = 4096
    for row in rows:
        name = row["original"]
        found = row["found"]
        src = sources.get(name)
        sha = files[found[0]] if len(found) == 1 else None
        owners = known.get(sha, set())
        k = _key(name) if name else None
        status = row["status"]
        evidence = proof.get(name, {})
        expected = doc.get("expected_hashes", {}).get(k)
        if any(known.get(files[f], set()) & cancelled.keys() for f in found):
            status = "cancelled_present"
        elif name and not src and status in ("matched", "cancelled"):
            status = "source_missing"
        elif status == "matched":
            if owners and k not in owners:
                status = "wrong"
            elif len(owners) > 1 or len(by_hash[sha]) > 1:
                status = "ambiguous"
            elif found[0] in damaged:
                status = "unreadable"
            elif (
                expected
                and sha != expected
                or row["expected"] == evidence.get("output")
                and (evidence["source"] != src or evidence["digest"] != sha)
            ):
                status = "stale"
            elif (
                evidence.get("digest") == sha
                and evidence["source"] == src
                and row["expected"] == evidence["output"]
            ):
                status = "rendered"
            elif sha == src and name == found[0]:
                status = "identical"
            else:
                status = "review"
        identifier = name or "extra:" + found[0]
        values = (
            name,
            row["expected"],
            src,
            [(f, files[f]) for f in found],
            k in cancelled,
            expected,
        )
        fingerprint = token(*values)
        prior = previous.get(identifier, {})
        changed = bool(prior and prior["id"] != fingerprint)
        current[identifier] = {"id": fingerprint, "version": version}
        if status == "review":
            if fingerprint in approved:
                status = "reviewed"
            elif any(
                a["name"] == name and a["expected"] == row["expected"] and a["version"] == version
                for a in approved.values()
            ):
                status = "stale"
            else:
                pending[fingerprint] = row
        row.update(
            status=status,
            changed=changed,
            sourceDigest=src,
            outputDigest=sha,
            reviewId=fingerprint,
            decision="取消" if k in cancelled else ("确认" if name else "未登记"),
        )
        if src and status in ("missing", "review", "wrong", "cancelled"):
            candidates = list(by_hash.get(src, []))
            if not candidates and budget:
                signature = features(originals / name)
                ranked = []
                for f in files:
                    if not budget or not signature:
                        break
                    budget -= 1
                    distance = min(
                        ((a ^ b).bit_count() for a in signature for b in features(folder / f)),
                        default=72,
                    )
                    if distance <= 9:
                        ranked.append((distance, f))
                candidates = [f for _, f in sorted(ranked)[:3]]
                if candidates and status == "cancelled":
                    flag = token(fingerprint, [(n, files[n]) for n in candidates])
                    row["reviewId"] = flag
                    row["candidateDigests"] = {n: files[n] for n in candidates}
                    if flag not in approved:
                        row["status"] = "suspect_cancelled"
                        pending[flag] = row
            row["suggestions"] = candidates[:3]
    if "approve" in request:
        key = request["approve"]
        if key not in pending:
            raise ValueError("复核内容已变化或为硬错误，请重新核对")
        row = pending[key]
        approved[key] = {"name": row["original"], "expected": row["expected"], "version": version}
        row["status"] = "cancelled" if row["status"] == "suspect_cancelled" else "reviewed"
    state["last"] = current
    write(history, json.dumps(state, sort_keys=True).encode())
    return sum(r["status"] not in ("identical", "rendered", "reviewed", "cancelled") for r in rows)
