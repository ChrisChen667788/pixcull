"""Structured local shot sheets. Identifiers are strings throughout, including leading zeroes."""

from __future__ import annotations

import csv
import io
import json
import re
import time
import unicodedata

FIELDS = {
    "portrait": ("角色", "服装", "景别", "组合", "用途"),
    "product": ("SKU", "色号", "规格", "角度", "渠道"),
    "space": ("楼层", "房间", "机位", "朝向", "时段", "用途"),
}
SUFFIX = ("状态", "张数", "说明")
STATES = {"必拍", "禁发", "备选", "暂缓", "豁免"}
PREFIX = "镜头表 "


def _identity(value):
    if (
        not isinstance(value, str)
        or not value.strip()
        or not value.isprintable()
        or len(value) > 40
    ):
        raise ValueError("人物代号不能为空或超过 40 字")
    key = unicodedata.normalize("NFKC", value.strip()).casefold()
    if key in {"-", "—", "未知"}:
        raise ValueError("请为个人任务填写可区分的人物代号")
    return key


def line(raw):
    try:
        values = json.loads(raw[len(PREFIX) :])
    except (TypeError, ValueError) as err:
        raise ValueError("镜头表行有改动，请重新导入") from err
    if (
        not isinstance(values, list)
        or not values
        or not all(
            isinstance(v, str) and len(v) <= 70 and (not v or v.isprintable()) for v in values
        )
    ):
        raise ValueError("镜头表含异常字段")
    kind = values[0]
    identified = kind == "portrait" and len(values) == len(FIELDS["portrait"]) + 5
    if kind not in FIELDS or (not identified and len(values) != len(FIELDS[kind]) + 4):
        raise ValueError("镜头表列数不匹配")
    cells = values[1:-3]
    state, n, note = values[-3:]
    if identified:
        _identity(cells[-1])
    if not all(c.strip() for c in cells) or state not in STATES:
        raise ValueError("请填写所有维度和有效状态，未知值可用 — 表示")
    if n and (not n.isascii() or not n.isdigit() or not 1 <= int(n) <= 999):
        raise ValueError("张数应为 1–999")
    if state in {"豁免", "暂缓"} and not note.strip():
        raise ValueError("豁免和暂缓需要说明")
    return {
        "raw": raw,
        "label": " · ".join(cells),
        "minimum": int(n or 1) if state == "必拍" else 0,
        "window": None,
        "forbidden": state == "禁发",
        "unclear": False,
        "kind": kind,
        "state": state,
        "fields": cells,
        **({"person": cells[-1]} if identified else {}),
        "note": note,
        "optional": state in {"备选", "暂缓", "豁免"},
    }


def preview(req):
    text = req["text"]
    kind = req["kind"]
    if (
        not isinstance(text, str)
        or len(text) > 64000
        or not isinstance(kind, str)
        or kind not in FIELDS
    ):
        raise ValueError("请检查清单类型和文件大小")
    cols = FIELDS[kind]
    stream = io.StringIO(text.removeprefix("\ufeff"), newline="")
    reader = csv.reader(
        stream, delimiter="\t" if "\t" in text.partition("\n")[0] else ",", strict=True
    )
    try:
        headers = [x.strip() for x in next(reader, [])]
        if (
            not headers
            or len(set(headers)) != len(headers)
            or any(not h or not h.isprintable() or len(h) > 70 for h in headers)
        ):
            raise ValueError("首行需要不重复的列名")
        mapping = req.get("mapping", {})
        if not isinstance(mapping, dict):
            raise ValueError("请核对字段映射")
        extra = ("人物代号",) if kind == "portrait" else ()
        targets = (*cols, *extra, *SUFFIX)
        chosen = {c: mapping.get(c, c if c in headers else "") for c in targets}
        if not mapping and (any(not chosen[c] for c in cols) or set(headers) - set(targets)):
            return {
                "headers": headers,
                "targets": targets,
                "required": len(cols),
                "mapping": chosen,
            }
        used = [h for h in chosen.values() if h]
        if (
            not all(isinstance(c, str) and c in headers for c in used)
            or len(set(used)) != len(used)
            or any(not chosen[c] for c in cols)
        ):
            raise ValueError("必填列未匹配，或同一列被重复使用")
        people = {}
        changes = req.get("replacements", [])
        if not isinstance(changes, list) or len(changes) > 80:
            raise ValueError("请检查换人清单")
        swaps = {}
        for pair in changes:
            if not isinstance(pair, list) or len(pair) != 2:
                raise ValueError("换人请指定原代号与新代号")
            before, after = map(_identity, pair)
            if before == after or before in swaps:
                raise ValueError("请勿重复换人或使用相同代号")
            swaps[before] = pair[1].strip()
        seen = {}
        result = []
        for row in reader:
            if not row or not any(v.strip() for v in row):
                continue
            number = reader.line_num
            if len(row) != len(headers):
                raise ValueError(f"第 {number} 行列数与表头不符")
            d = dict(zip(headers, row, strict=True))
            values = [d.get(chosen[c], "").strip() for c in targets if c != "人物代号" or chosen[c]]
            if chosen.get("人物代号"):
                original = values[-4]
                try:
                    person = _identity(original)
                except ValueError as err:
                    raise ValueError(f"第 {number} 行 · {err}") from err
                info = people.setdefault(person, {"id": original, "lines": [], "restricted": False})
                if info["id"] != original:
                    raise ValueError(f"第 {number} 行人物代号与前面仅大小写或全半角不同，请统一")
                info["lines"].append(number)
                info["restricted"] |= values[-3] == "禁发"
                values[-4] = swaps.get(person, original)
            values[-3] = values[-3] or "必拍"
            raw = PREFIX + json.dumps([kind, *values], ensure_ascii=False, separators=(",", ":"))
            try:
                item = line(raw)
            except ValueError as e:
                raise ValueError(f"第 {number} 行 · {e}") from e
            key = tuple(item["fields"])
            if key in seen:
                raise ValueError(
                    f"第 {number} 行和第 {seen[key]} 行为同一镜头，请合并数量或区分用途"
                )
            seen[key] = number
            result.append(item)
            if len(result) > 80 or len(raw) > 240:
                raise ValueError("每份最多 80 项，每项含字段格式最多 240 字")
    except csv.Error as err:
        raise ValueError(f"第 {reader.line_num} 行引号或分隔符有误") from err
    if not result or sum(len(r["raw"]) + 1 for r in result) > 16000:
        raise ValueError("清单为空或超出 16000 字")
    if set(swaps) - people.keys():
        raise ValueError("原人物代号不存在，请重新核对镜头表")
    used = set(people)
    for person, replacement in swaps.items():
        if people[person]["restricted"]:
            raise ValueError("原人物含禁发要求，请保留原记录并单独新建任务")
        key = _identity(replacement)
        if key in used:
            raise ValueError("换人目标代号已占用，请勿合并不同人物")
        used.add(key)
        people[person]["replacement"] = replacement
    return {"items": result, "mapping": chosen, "people": list(people.values())}


def slate(text, count, codes):
    """Contiguous, one-based operator ranges. Never extend a SKU across an unknown scan."""
    if not isinstance(text, str) or not 1 <= len(text) <= 16000:
        raise ValueError("请粘贴分段记录，每次最多 16000 个字符")
    if not isinstance(codes, list) or not all(isinstance(v, str) and len(v) <= 70 for v in codes):
        raise ValueError("请重新读取商品行")
    known = set(codes) - {"—", "", "?"}
    lines = text.strip().splitlines()
    if not 1 <= len(lines) <= 120:
        raise ValueError("一次核对 1–120 条场记")
    records = []
    errors = []
    previous = None
    for n, raw in enumerate(lines, 1):
        parts = raw.split(maxsplit=2)
        if len(parts) < 2 or any(not re.fullmatch(r"[0-9]{1,9}", s) for s in parts[:2]):
            errors.append(f"第 {n} 行缺少首尾帧或有空行")
            previous = None
            continue
        first, last = map(int, parts[:2])
        code = parts[2].strip() if len(parts) == 3 else ""
        skip = code in {"#跳过", "#换卡"}
        if not 1 <= first <= last <= count:
            errors.append(f"第 {n} 行帧号越界或颠倒")
        elif previous is not None and first != previous + 1:
            if first <= previous:
                errors.append(f"第 {n} 行重叠或倒序")
            else:
                errors.append(f"第 {n} 行前漏扫 {first - previous - 1} 帧")
        if not skip:
            if code in {"", "?", "—"}:
                errors.append(f"第 {n} 行漏扫")
            elif code not in known:
                errors.append(f"第 {n} 行货号与必拍清单不符")
            if last - first >= 60:
                errors.append(f"第 {n} 行超过 60 帧，请分段")
        elif code in known:
            errors.append(f"第 {n} 行标记与货号同名，请改用单段核对")
        previous = last
        records.append({"first": first - 1, "last": last - 1, "code": code, "skip": skip})
    if errors:
        raise ValueError(
            "已暂停整批核对。"
            + "。".join(errors[:6])
            + (f"。共 {len(errors)} 处" if len(errors) > 6 else "")
        )
    return records


def _snapshot(p, req):
    from pixcull import studio

    state = studio._load(p / "state.json")
    items = studio._load(p / "inventory.json")
    if (
        type(req.get("revision")) is not int
        or state["revision"] != req["revision"]
        or req.get("itemOrder") != studio._item_order(items)
        or state.get("task")
    ):
        raise ValueError("项目已变化或正在检测，请重新核对")
    return state, items


def check_segment(req):
    """Read only. Decode away from the project writer and double-check once complete."""
    from pixcull import studio, studio_night
    from pixcull.studio_field import _signature
    from pixcull.studio_proof import token

    p = studio._project(req["id"])
    state, items = _snapshot(p, req)
    codes = req.get("codes")
    if req["action"] == "shotSlate":
        return {"rows": slate(req.get("slate"), len(items), codes)}
    first, last = req.get("first"), req.get("last")
    if (
        type(first) is not int
        or type(last) is not int
        or not 0 <= first <= last < len(items)
        or last - first >= 60
    ):
        raise ValueError("请核对首尾帧，每次最多 60 张")
    indices = range(first, last + 1)
    if "slate" in req:
        records = slate(req["slate"], len(items), codes)
        row = req.get("slateRow")
        if (
            type(row) is not int
            or not 0 <= row < len(records)
            or records[row]
            != {"first": first, "last": last, "code": req.get("code"), "skip": False}
        ):
            raise ValueError("场记与当前拍摄段不一致，未关联任何照片")
    studio_night.guard(state, indices)
    if set((state.get("brief") or {}).get("forbidden", [])).intersection(indices):
        raise ValueError("拍摄段包含禁交照片，请先移除")
    try:
        signatures, warnings = _measure(p, req, lambda i: studio._source(p, state, items[i]))
        state, items = _snapshot(p, req)
        for i, sig in zip(indices, signatures, strict=True):
            if _signature(studio._source(p, state, items[i]).stat()) != sig:
                raise ValueError("文件发生变化，请重新检查")
    except OSError:
        raise ValueError("照片断连或读取失败，已停止核对") from None
    stamp = token(
        req["id"],
        req["revision"],
        req["itemOrder"],
        req.get("slate"),
        req.get("slateRow"),
        req["line"],
        req["code"],
        first,
        last,
        signatures,
    )
    if "stamp" in req and (stamp != req["stamp"] or req.get("confirm") is not True):
        raise ValueError("拍摄段已变化，请重新核对")
    return {"stamp": stamp, "warnings": sorted(warnings)}


def _measure(project, req, source):
    from pixcull.studio_field import RAW_EXTS, _signature, describe
    from pixcull.studio_resources import budget, rest_ms

    first, last, code = req["first"], req["last"], req.get("code")
    raw = req.get("line")
    if not isinstance(raw, str) or not raw.startswith(PREFIX):
        raise ValueError("请先选择有效商品行")
    product = line(raw)
    if product["kind"] != "product" or product["state"] != "必拍":
        raise ValueError("仅支持必拍商品行")
    if (
        not isinstance(code, str)
        or not code.strip()
        or code.strip() != product["fields"][0]
        or code.strip() == "—"
    ):
        raise ValueError("漏扫或编码与当前 SKU 不一致，未关联任何照片")
    signatures = []
    warnings = set()
    last_meta = None
    origin = None
    for i in range(first, last + 1):
        path = source(i)
        before = _signature(path.stat())
        raw_photo = path.suffix.lower() in RAW_EXTS
        if origin is not None and origin != path.parent:
            raise ValueError("跨目录或换卡，请分段核对")
        with budget.slot(project, large=raw_photo, deadline=time.monotonic() + 10):
            if raw_photo and budget.suspend_analysis(project):
                raise ValueError("设备负载较高，已在 RAW 解码前停止。请稍后重新核对边界")
            start = time.monotonic()
            meta = describe(path)
        if raw_photo and i < last:
            pause = rest_ms(
                budget.status(project)["reason"], int((time.monotonic() - start) * 1000)
            )
            if pause:
                time.sleep(pause / 1000)
        if _signature(source(i).stat()) != before:
            raise ValueError("文件发生变化，请重新检查")
        signatures.append(before)
        if not meta["camera"] or meta["local"] is None:
            warnings.add("机身或时间不全")
        if last_meta:
            if any(last_meta[k] != meta[k] for k in ("camera", "model", "zone")):
                raise ValueError("机身或时区变化，请在边界分段")
            if (
                meta["local"] is not None
                and last_meta["local"] is not None
                and not 0 <= meta["local"] - last_meta["local"] <= 300
            ):
                raise ValueError("时间倒退或相隔超过 5 分钟，请重新划分")
        last_meta, origin = meta, path.parent
    return signatures, warnings
