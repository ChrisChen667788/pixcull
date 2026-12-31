"""Check lighting and menu series without editing candidates or inferring delivery."""

from __future__ import annotations

from collections import defaultdict

LIGHTS = ("brightLeft", "brightRight", "darkLeft", "darkRight")
PLATES = ("base", "garnish", "served", "cut")


def _label(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 64 or not value.isprintable():
        raise ValueError("请填写菜名和菜单版本，每项不超过 64 字")
    return value.strip()


def review(request, indices):
    rows = request.get("assignments")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 24:
        raise ValueError("请选择 1–24 张分配过用途的候选")
    groups = defaultdict(lambda: defaultdict(list))
    seen = set()
    for entry in rows:
        if not isinstance(entry, dict):
            raise ValueError("序列标记无效")
        frame, role = entry.get("frame"), entry.get("role")
        if type(frame) is not int or frame not in indices or frame in seen:
            raise ValueError("同一帧不能重复计入不同光位、阶段或版本")
        seen.add(frame)
        if role in LIGHTS:
            key = ("light", "", "")
        elif role in PLATES:
            key = ("food", _label(entry.get("dish")), _label(entry.get("menu")))
        else:
            raise ValueError("请选择光位或摆盘阶段")
        groups[key][role].append(frame)
    if set(indices) != seen:
        raise ValueError("候选与序列分配不一致，请重新核对")
    result = []
    for (kind, dish, menu), picks in groups.items():
        roles = LIGHTS if kind == "light" else PLATES
        slots = []
        for role in roles:
            frames = picks.get(role, [])
            slots.append(
                {"role": role, "first": frames[0] if frames else None, "alternates": frames[1:]}
            )
        result.append(
            {
                "kind": kind,
                "dish": dish,
                "menu": menu,
                "slots": slots,
                "missing": [role for role in roles if role not in picks],
            }
        )
    return {"series": result}


_MENU = "pixcull.menu-history.v1"


def _ref(previous, rows):
    from pixcull.studio_proof import token

    return token(_MENU, previous, rows)


def _read_archive(document):
    """Validate the whole portable history. No local frame numbers or source paths."""
    if (
        not isinstance(document, dict)
        or set(document) != {"schema", "versions"}
        or document["schema"] != _MENU
        or not isinstance(document["versions"], list)
        or not 1 <= len(document["versions"]) <= 48
    ):
        raise ValueError("菜单历史格式无效，请使用带原片摘要的序列记录")
    previous = None
    for version in document["versions"]:
        if (
            not isinstance(version, dict)
            or set(version) != {"ref", "previous", "rows"}
            or version["previous"] != previous
            or not isinstance(version["rows"], list)
            or not 1 <= len(version["rows"]) <= 24
        ):
            raise ValueError("菜单版本顺序或记录数量不符")
        seen = set()
        for row in version["rows"]:
            if not isinstance(row, dict) or set(row) != {"hash", "dish", "menu", "role"}:
                raise ValueError("菜单中存在不支持的字段")
            sha = row["hash"]
            if (
                not isinstance(sha, str)
                or len(sha) != 64
                or any(c not in "0123456789abcdef" for c in sha)
                or sha in seen
                or row["role"] not in PLATES
                or _label(row["dish"]) != row["dish"]
                or _label(row["menu"]) != row["menu"]
            ):
                raise ValueError("同一版本含重复原片或菜品标记无效")
            seen.add(sha)
        previous = _ref(previous, version["rows"])
        if previous != version["ref"]:
            raise ValueError("菜单历史内容已变化，请从来源项目重新导出")
    return document["versions"]


def archive(series, document, fingerprint):
    versions = [] if document is None else _read_archive(document)
    rows = []
    seen = set()
    for group in series:
        if group["kind"] != "food":
            continue
        for slot in group["slots"]:
            for frame in (slot["first"], *slot["alternates"]):
                if frame is None:
                    continue
                value = fingerprint(frame)
                if value in seen:
                    raise ValueError("同一原片内容重复分配，请只保留一份后再保存菜单")
                seen.add(value)
                rows.append(
                    {
                        "dish": group["dish"],
                        "menu": group["menu"],
                        "role": slot["role"],
                        "hash": value,
                    }
                )
    if not rows:
        raise ValueError("本轮没有摆盘记录")
    if not versions or versions[-1]["rows"] != rows:
        if len(versions) >= 48:
            raise ValueError("已达 48 次记录，请保留旧文件后另建新序列")
        previous = versions[-1]["ref"] if versions else None
        versions = [*versions, {"previous": previous, "rows": rows, "ref": _ref(previous, rows)}]
    return {"schema": _MENU, "versions": versions}


def reconcile(request, indices, fingerprint):
    """Only return proposals. Match unique, eligible file contents, never names or positions."""
    versions = _read_archive(request.get("history"))
    pick = request.get("version")
    if type(pick) is not int or not 0 <= pick < len(versions):
        raise ValueError("请选择有效的历史记录")
    assigned = request.get("assignments")
    if (
        not isinstance(assigned, list)
        or len(assigned) > 24
        or any(not isinstance(r, dict) for r in assigned)
    ):
        raise ValueError("本行分配已变更")
    if assigned:
        allocated = [r.get("frame") for r in assigned]
        if any(type(i) is not int or i not in indices for i in allocated):
            raise ValueError("分配超出当前候选")
        review(request, allocated)
    held = {r["frame"]: r for r in assigned}
    found = defaultdict(list)
    for i in indices:
        found[fingerprint(i)].append(i)
    rows = []
    for item in versions[pick]["rows"]:
        item_ids = found.get(item["hash"], [])
        ref = {k: item[k] for k in ("dish", "menu", "role")}
        row = {"entry": ref, "status": "ambiguous" if item_ids else "missing"}
        if len(item_ids) == 1:
            i = item_ids[0]
            row["frame"] = i
            row["status"] = (
                "available"
                if i not in held
                else ("same" if all(held[i].get(k) == v for k, v in ref.items()) else "occupied")
            )
        rows.append(row)
    return {"matches": rows, "selectedRef": versions[pick]["ref"]}
