"""Independent, versioned delivery lists. A match is evidence for human review only."""

import hashlib
import json
import unicodedata
from collections import defaultdict
from pathlib import Path


def _key(s):
    return unicodedata.normalize("NFC", s).casefold()


def _name(s):
    if (
        not isinstance(s, str)
        or not s
        or len(s) > 1024
        or s != s.strip()
        or ":" in s
        or "\\" in s
        or any(not x or x.startswith(".") for x in s.split("/"))
        or any(ord(c) < 32 for c in s)
    ):
        raise ValueError("清单只接受相对文件名")
    return s


def _list(values):
    if not isinstance(values, list):
        raise ValueError("清单格式错误")
    found = {}
    for name in values:
        k = _key(_name(name))
        if k in found and found[k] != name:
            raise ValueError("清单名称存在大小写或规范化冲突")
        found[k] = name
    return found


def check(base, request, walk, write):
    folder = Path(request["folder"]).expanduser().resolve(strict=True)
    title = _name(request["project"])
    version = request["version"]
    if type(version) is not int or version < 1:
        raise ValueError("请输入正整数版号")
    confirmed = _list(request["confirmed"])
    cancelled = _list(request["cancelled"])
    if not confirmed and not cancelled:
        raise ValueError("缺少确认或取消清单")
    mapping = {}
    expected_hashes = {}
    for pair in request["mapping"]:
        if not isinstance(pair, list) or len(pair) not in (2, 3):
            raise ValueError("映射须为原片、成品及可选的验收摘要")
        a, b = map(_name, pair[:2])
        key = _key(a)
        if len(pair) == 3:
            import re

            if not isinstance(pair[2], str) or not re.fullmatch("[0-9A-Fa-f]{64}", pair[2]):
                raise ValueError("验收摘要应为 64 位 SHA-256")
            if expected_hashes.setdefault(key, pair[2].lower()) != pair[2].lower():
                raise ValueError("同一原片的验收摘要冲突")
        if key not in confirmed and key not in cancelled:
            raise ValueError("映射含未登记原片")
        if key in mapping and mapping[key] != b:
            raise ValueError("同一原片存在冲突映射")
        mapping[key] = b
    store = base / "delivery" / hashlib.sha256(_key(title).encode()).hexdigest()
    doc = {
        "project": title,
        "version": version,
        "confirmed": confirmed,
        "cancelled": cancelled,
        "mapping": mapping,
    }
    if expected_hashes:
        if not request.get("originals"):
            raise ValueError("摘要复验须提供原片目录")
        doc["expected_hashes"] = expected_hashes
    record = store / f"{version}.json"
    newest = max([int(f.stem) for f in store.glob("*.json") if f.stem.isdigit()], default=0)
    if newest > version:
        raise ValueError(f"旧版不可覆盖第 {newest} 版")
    if record.exists() and json.loads(record.read_bytes()) != doc:
        raise ValueError("同版内容冲突，请增加版号")
    files = defaultdict(list)
    for f in walk(folder):
        files[_key(f["name"])].append(f["name"])
    used = defaultdict(list)
    for key, name in (confirmed | cancelled).items():
        used[_key(mapping.get(key, name))].append(key)
    results = []
    for key, name in sorted((confirmed | cancelled).items()):
        dest = mapping.get(key, name)
        k = _key(dest)
        matches = files.get(k, [])
        if key in cancelled:
            status = "cancelled_present" if matches else "cancelled"
        elif not matches:
            status = "missing"
        elif len(matches) != 1 or len(used[k]) != 1:
            status = "ambiguous"
        else:
            status = "matched"
        results.append({"original": name, "expected": dest, "found": matches, "status": status})
    for k, names in files.items():
        if k not in used:
            results.append({"original": None, "expected": None, "found": names, "status": "extra"})
    content = bool(request.get("originals"))
    issues = sum(r["status"] not in ("cancelled", "matched") for r in results)
    if content:
        from pixcull.studio_proof import enrich

        store.mkdir(parents=True, exist_ok=True)
        issues = enrich(results, doc, folder, store, request, write)
    elif "approve" in request:
        raise ValueError("请先指定原片目录")
    fresh = not record.exists()
    if fresh:
        store.mkdir(parents=True, exist_ok=True)
        write(record, json.dumps(doc, ensure_ascii=False, sort_keys=True).encode())
    return {
        "project": title,
        "version": version,
        "imported": fresh,
        "rows": results,
        "issues": issues,
        "content": content,
        "ready": content and issues == 0,
    }
