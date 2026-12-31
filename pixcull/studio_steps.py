"""Short, closed, local compound commands. No model fallthrough or exports."""

import re
import secrets
import unicodedata

from pixcull import studio_edit, studio_night
from pixcull.studio_proof import token

_CJK = "零一二三四五六七八九"
_WORDS = [
    "first",
    "second",
    "third",
    "fourth",
    "fifth",
    "sixth",
    "seventh",
    "eighth",
    "ninth",
    "tenth",
]
_NUMBER = r"(?:[1-9][0-9]{0,4}|[一二三四五六七八九]?十[一二三四五六七八九]?|[一二三四五六七八九])"
_ORDINAL = re.compile(
    rf"第\s*({_NUMBER})\s*张|({_NUMBER})\s*枚目|\bphoto\s*([1-9][0-9]{{0,4}})\b|"
    rf"\b(?:the\s+)?({'|'.join(_WORDS)}|[1-9][0-9]{{0,4}}(?:st|nd|rd|th))\s+photo\b"
)
_DELTA = r"([0-9](?:\.[0-9]{1,2})?|1/2|[12]/3|半)"
_EXPOSURE = re.compile(
    rf"(?:把|将)?@(调亮|调暗){_DELTA}(?:档|ev)|"
    rf"(brighten|darken)@(?:by)?{_DELTA}(?:ev|stops?)|"
    rf"@を{_DELTA}(?:段|ev)(明るく|暗く)(?:して)?"
)


def _position(word):
    if word.isdecimal():
        return int(word)
    if word in _WORDS:
        return _WORDS.index(word) + 1
    if word[0].isdecimal():
        n = int(word[:-2])
        suffix = "th" if 11 <= n % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
        if not word.endswith(suffix):
            raise ValueError("英文序号和后缀不匹配")
        return n
    if "十" in word:
        tens, ones = word.split("十")
        return 10 * _CJK.index(tens or "一") + _CJK.index(ones or "零")
    return _CJK.index(word)


def _parse(phrase, order, current):
    if not isinstance(phrase, str) or not 0 < len(phrase) <= 360:
        raise ValueError("请输入简短指令")
    value = unicodedata.normalize("NFKC", phrase).strip().lower().rstrip("。.!！")
    value = value.replace("⁄", "/").replace("’", "'")
    connector = r"(?:然后|再把|次に|その後|\bthen\b)"
    clauses = re.split(rf"\s*(?:(?:;|\n)\s*(?:{connector})?|[,、]?\s*{connector})\s*", value)
    if not 2 <= len(clauses) <= 8:
        raise ValueError("请用分号分隔 2–8 步")
    result = []
    previous = None
    destinations = set()
    protected = set()
    for part in clauses:
        if re.fullmatch(r"不要导出|不导出|do not export|don't export|書き出さない", part):
            result.append({"field": "guard", "label": "不导出 · 不产生文件"})
            continue
        target = _ORDINAL.search(part)
        if target:
            n = _position(next(x for x in target.groups() if x))
            if not 1 <= n <= len(order):
                raise ValueError("序号超出当前显示范围")
            i = order[n - 1]
        else:
            target = re.search(
                r"这一张|这张|当前照片|当前|\bthis photo\b|この写真|它|该张|\bit\b|その写真|それ",
                part,
            )
            if not target:
                raise ValueError("每一步需明确照片和操作，不支持的否定句不会执行")
            if target[0] in ("它", "该张", "it", "その写真", "それ"):
                if previous is None:
                    raise ValueError("代词没有前一步的照片，请改用明确序号")
                i, n = previous
            else:
                i, n = current, order.index(current) + 1
        if "@" in part or re.search(r"[0-9.]\s+[0-9.]", part):
            raise ValueError("请核对照片序号和曝光数值")
        action = (part[: target.start()] + "@" + part[target.end() :]).replace(" ", "")
        previous = i, n
        if action in (
            "不要修改@",
            "不修改@",
            "leave@unchanged",
            "donotchange@",
            "don'tchange@",
            "@を変更しない",
        ):
            protected.add(i)
            result.append({"field": "guard", "i": i, "position": n, "label": "保持原样 · 不修改"})
            continue
        if action in ("保留@", "将@保留", "把@保留", "keep@", "@を残す", "@を残して"):
            field, amount, label = "manual", "keep", "标为保留"
        elif action in ("@待定", "将@待定", "待定@", "maybe@", "@を保留"):
            field, amount, label = "manual", "maybe", "标为待定"
        else:
            exposure = _EXPOSURE.fullmatch(action)
            if not exposure:
                raise ValueError("未能完整理解所有步骤。请核对否定词、照片序号与曝光单位。")
            a, b, c, d, e, f = exposure.groups()
            number = b or d or e
            if number == "半":
                number = "1/2"
            numerator, _, denominator = number.partition("/")
            amount = float(numerator) / int(denominator or 1)
            if (a or c or f) in ("调暗", "darken", "暗く"):
                amount = -amount
            if not 0 < abs(amount) <= 3:
                raise ValueError("曝光调整需大于零且不超过 3 档")
            field, label = "exposure", f"曝光 {amount:+.3g} EV"
        if (field, i) in destinations:
            raise ValueError("同一照片的同一项被重复指定，请逐步操作")
        destinations.add((field, i))
        result.append({"i": i, "position": n, "field": field, "value": amount, "label": label})
    if not destinations:
        raise ValueError("没有可预览的操作")
    if any(i in protected for _, i in destinations):
        raise ValueError("同一张照片同时要求保持原样和修改，请核对指令")
    return result


def _get(s, key, field):
    if field == "manual":
        return s["manual"].get(key)
    return s.get("edits", {}).get(key, {}).get("exposure")


def _apply(s, steps, side):
    # One shallow copy per affected table, even for an eight-step large-gallery edit.
    changes = {}
    for step in steps:
        field = step["field"]
        key = str(step["i"])
        value = step[side]
        table = "manual" if field == "manual" else "edits"
        if table not in changes:
            changes[table] = dict(s.get(table, {}))
        entries = changes[table]
        if field == "exposure":
            recipe = dict(entries.get(key, {}))
            if value is None:
                recipe.pop("exposure", None)
            else:
                recipe["exposure"] = value
            studio_edit.validate(recipe)
            value = recipe or None
        if value is None:
            entries.pop(key, None)
        else:
            entries[key] = value
    s.update(changes)


def _owner(req):
    nonce = req.get("owner")
    if not isinstance(nonce, str) or not re.fullmatch("[a-f0-9]{32}", nonce):
        raise ValueError("请使用发起这组操作的工作台窗口")
    return token(nonce)


def mark_changes(s, before, request):
    """Stamp only the first conflicting write. Compact manual undo removes its own stamps."""
    action = request["action"]
    if action in ("stepsApply", "stepsUndo"):
        before["_stepOwner"] = _owner(request)
        return
    rows = s.get("stepLog")
    if not rows:
        return
    revision = s["revision"] + 1
    direct = action == "manual"
    touched = set(request["indices"]) if direct else set()
    updated = None
    for pos, row in enumerate(rows):
        if row.get("undone") or row.get("blocked"):
            continue
        for change in row["changes"]:
            i, field = change["i"], change["field"]
            key = str(i)
            if not (field == "manual" and i in touched) and _get(s, key, field) == _get(
                before, key, field
            ):
                continue
            if updated is None:
                updated = list(rows)
            updated[pos] = row | {
                "blocked": {
                    "i": i,
                    "field": field,
                    "revision": revision,
                    "origin": "manual" if direct else "edit",
                }
            }
            break
    if updated is not None:
        s["stepLog"] = updated
        if direct:
            before["_stepRevision"] = revision


def restore_changes(s, frame, request):
    owner = frame.pop("_stepOwner", None)
    if owner and owner != _owner(request):
        raise ValueError("这组操作来自另一窗口，请在原窗口撤销")
    revision = frame.pop("_stepRevision", None)
    if revision:
        s["stepLog"] = [
            {k: v for k, v in row.items() if k != "blocked"}
            if row.get("blocked", {}).get("revision") == revision
            else row
            for row in s.get("stepLog", [])
        ]


def _history(s, receipts, owner):
    # Traverse newest first, including other windows, without returning their records.
    later = {}
    for row in reversed(receipts):
        if row.get("undone"):
            if row["owner"] == owner:
                yield {k: v for k, v in row.items() if k != "owner"}
            continue
        blocked = row.get("blocked")
        for change in row["changes"]:
            i, field = change["i"], change["field"]
            if (i, field) in later:
                blocked = blocked or later[i, field]
            elif _get(s, str(i), field) != change["after"]:
                blocked = blocked or {"i": i, "field": field, "origin": "edit"}
            elif studio_night.is_dark(s, i):
                blocked = blocked or {"i": i, "field": field, "origin": "dark"}
            later.setdefault(
                (i, field),
                {"i": i, "field": field, "revision": row["revision"], "origin": row["origin"]},
            )
        if row["owner"] == owner:
            entry = {k: v for k, v in row.items() if k != "owner"}
            if blocked:
                entry["blocked"] = blocked
            yield entry


def handle(s, items, req, source):
    from pixcull import studio

    owner = _owner(req)
    action = req["action"]
    receipts = list(s.get("stepLog", []))
    if action == "stepsHistory":
        return {"entries": list(_history(s, receipts, owner))}
    if req.get("itemOrder") != studio._item_order(items):
        raise ValueError("项目清单已变化")
    if action == "stepsUndo":
        prior = next(
            (r for r in _history(s, receipts, owner) if r["id"] == req.get("receipt")), None
        )
        if not prior or prior.get("undone") or req.get("confirm") is not True:
            raise ValueError("请核对本窗口可撤销的记录")
        if prior.get("blocked"):
            raise ValueError("同一字段已有后续修改或受保护，未撤销任何步骤")
        for step in prior["changes"]:
            source(step["i"])
        _apply(s, prior["changes"], "before")
        s["stepLog"] = [
            r | {"undone": s["revision"] + 1} if r["id"] == prior["id"] else r for r in receipts
        ]
        return None
    order = studio._indices({"indices": req.get("visible")}, len(items))
    current = req.get("active")
    if order != req["visible"] or type(current) is not int or current not in order:
        raise ValueError("指代范围已变，请重新选取")
    origin = req.get("origin")
    if origin not in ("keyboard", "localVoice"):
        raise ValueError("操作来源不明确")
    steps = _parse(req.get("prompt"), order, current)
    for row in steps:
        field = row["field"]
        if field == "guard":
            continue
        i = row["i"]
        source(i)
        row["before"] = _get(s, str(i), field)
        studio_night.guard(s, [i])
        if field == "exposure":
            row["after"] = round((row["before"] or 0) + row["value"], 2)
            if abs(row["after"]) > 3:
                raise ValueError("叠加后超过三档，请降低调整幅度")
        else:
            row["after"] = row["value"]
    stamp = token(s["id"], s["revision"], req["itemOrder"], order, current, origin, owner, steps)
    if action == "stepsPreview":
        return {"steps": steps, "stamp": stamp}
    ids = req.get("accept")
    if (
        req.get("stamp") != stamp
        or req.get("confirm") is not True
        or not isinstance(ids, list)
        or not ids
        or any(
            type(k) is not int or not 0 <= k < len(steps) or steps[k]["field"] == "guard"
            for k in ids
        )
        or len(set(ids)) != len(ids)
    ):
        raise ValueError("请逐项勾选并核对最新预览")
    selected = [steps[k] for k in sorted(ids) if steps[k]["before"] != steps[k]["after"]]
    if not selected:
        raise ValueError("选中步骤没有变化")
    _apply(s, selected, "after")
    s["stepLog"] = (
        receipts
        + [
            {
                "owner": owner,
                "origin": origin,
                "revision": s["revision"] + 1,
                "id": secrets.token_hex(12),
                "changes": selected,
            }
        ]
    )[-32:]
    return None
