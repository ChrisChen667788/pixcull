"""Read local sidecars and prepare explicit, non-destructive copies for external editing."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import zipfile
from xml.dom import Node, minidom
from xml.parsers.expat import ExpatError, ParserCreate

from pixcull.studio_delivery import _key, _name
from pixcull.studio_proof import token

RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
XMP = "http://ns.adobe.com/xap/1.0/"
CRS = "http://ns.adobe.com/camera-raw-settings/1.0/"
COLORS = {"Red", "Green", "Yellow", "Blue", "Purple"}
EMPTY = f'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="{RDF}"><rdf:Description rdf:about="" xmlns:xmp="{XMP}"/></rdf:RDF></x:xmpmeta>'.encode()


def document(raw):
    try:
        xml = raw.decode("utf-8-sig")
        if "\0" in xml or re.search(r"<!DOCTYPE|<!ENTITY", xml, re.I) or xml.count("<") > 24000:
            raise ValueError("不支持外部声明或超大侧车")
        doc = minidom.parseString(xml)
        trees = doc.getElementsByTagNameNS(RDF, "RDF")
        if len(trees) != 1:
            raise ValueError("侧车包含多个或缺少 RDF 数据包")
        targets = [
            n
            for n in trees[0].childNodes
            if n.nodeType == Node.ELEMENT_NODE
            and n.namespaceURI == RDF
            and n.localName == "Description"
        ]
        if not targets or any(n.getAttributeNS(RDF, "about") for n in targets):
            raise ValueError("无法确定侧车目标")
        return doc, targets
    except (UnicodeError, ExpatError, RecursionError) as e:
        raise ValueError("无法解析 XMP，请保留原侧车") from e


def field(nodes, name):
    found = []
    for target in nodes:
        attr = target.getAttributeNodeNS(XMP, name)
        if attr:
            found.append((attr, attr.value))
        for el in target.childNodes:
            if el.nodeType == Node.ELEMENT_NODE and el.namespaceURI == XMP and el.localName == name:
                if any(
                    x.nodeType not in {Node.TEXT_NODE, Node.CDATA_SECTION_NODE}
                    for x in el.childNodes
                ):
                    raise ValueError("侧车字段结构过于复杂，保留原件")
                found.append((el, "".join(x.data for x in el.childNodes)))
    if len(found) > 1:
        raise ValueError("侧车有多个 " + name + " 字段，请先解决冲突")
    return found[0] if found else (None, None)


_PARAMETERS = {
    "exposure": "Exposure2012",
    "contrast": "Contrast2012",
    "temperature": "Temperature",
    "tint": "Tint",
    "sharpness": "Sharpness",
    "highlights": "Highlights2012",
    "shadows": "Shadows2012",
    "saturation": "Saturation",
}


def _camera_report(doc, edits, targets):
    """Describe fields without translating proprietary adjustments or embedding mask data."""
    names = set()
    scalars = {}
    versions = {"ProcessVersion", "Version"}
    wanted = set(_PARAMETERS.values()) | versions
    global_nodes = set(targets)
    nested = 0
    for parent in doc.getElementsByTagName("*"):
        for item in (parent, *parent.attributes.values()):
            if item.namespaceURI != CRS:
                continue
            key = item.localName
            names.add(key)
            if key not in wanted:
                continue
            owner = item.ownerElement if item.nodeType == Node.ATTRIBUTE_NODE else item.parentNode
            if owner not in global_nodes:
                nested += 1
                continue
            if item.nodeType == Node.ATTRIBUTE_NODE:
                val = item.value
            elif all(
                k.nodeType in (Node.TEXT_NODE, Node.CDATA_SECTION_NODE) for k in item.childNodes
            ):
                val = "".join(k.data for k in item.childNodes)
            else:
                val = None
            # Only show numerical recipe fields. Nested mask data stays in the sidecar.
            if val is not None and not re.fullmatch(r"[+-]?\d{1,7}(?:\.\d{1,8})?", val.strip()):
                val = None
            scalars.setdefault(key, []).append(val)

    def unique(key):
        values = scalars.get(key, [])
        return values[0] if len(values) == 1 else None

    return {
        "version": unique("Version"),
        "process": unique("ProcessVersion"),
        "nested": nested,
        "local": any(
            re.search("mask|brush|gradient|retouch|correction|paint|heal", k, re.I)
            and not k.startswith("Lens")
            for k in names
        ),
        "lens": any(
            k.startswith(("Lens", "Perspective", "Distort", "Upright", "Chromatic")) for k in names
        ),
        "uncertain": sorted(k for k in scalars if unique(k) is None),
        "parameters": [
            {"key": k, "proposed": edits[k], "rawField": raw, "existing": unique(raw)}
            for k, raw in _PARAMETERS.items()
            if k in edits
        ],
    }


def _replace_scalar(raw, doc, target, node, name, value):
    """Splice only the XML scalar. Preserve original bytes of unrelated vendor data."""
    element = (
        target
        if node is None
        else (node.ownerElement if node.nodeType == Node.ATTRIBUTE_NODE else node)
    )
    # The DOM validates namespaces. Expat supplies original UTF-8 byte offsets,
    # including a possible BOM and mixed line endings.
    nodes = iter(doc.getElementsByTagName("*"))
    parser = ParserCreate("UTF-8")
    start = end = None
    stack = []

    def enter(tag, attributes):
        nonlocal start
        found = next(nodes)
        if tag != found.nodeName:
            raise ValueError("无法定位侧车字段，已保留原件")
        stack.append(found)
        if found is element:
            start = parser.CurrentByteIndex

    def leave(tag):
        nonlocal end
        if stack.pop() is element:
            end = parser.CurrentByteIndex

    parser.StartElementHandler = enter
    parser.EndElementHandler = leave
    try:
        parser.Parse(raw, True)
    except (ExpatError, StopIteration) as exc:
        raise ValueError("无法核对侧车字节位置") from exc
    if start is None or end is None:
        raise ValueError("未能定位侧车原始字段")
    opening = re.compile(rb"""<(?:[^"'>]|"[^"]*"|'[^']*')*>""").match(raw, start)
    if not opening:
        raise ValueError("无法定位侧车标签")
    header = opening.group()
    closing = opening.end()
    encoded = value.encode("ascii")
    if node is not None and node.nodeType == Node.ATTRIBUTE_NODE:
        for attr in re.finditer(rb"""([^\s=<>]+)\s*=\s*("[^"]*"|'[^']*')""", header):
            if attr.group(1) == node.name.encode("utf-8"):
                return raw[: start + attr.start(2) + 1] + encoded + raw[start + attr.end(2) - 1 :]
        raise ValueError("侧车属性未能精确定位")
    if node is None:
        encoded = f'<pcxmp:{name} xmlns:pcxmp="{XMP}">{value}</pcxmp:{name}>'.encode()
    if header.endswith(b"/>"):
        tag = element.nodeName.encode("utf-8")
        return raw[: closing - 2] + b">" + encoded + b"</" + tag + b">" + raw[closing:]
    return raw[:closing] + encoded + raw[closing if node is None else end :]


def _opaque_count(doc):
    known = {
        RDF,
        XMP,
        CRS,
        None,
        "adobe:ns:meta/",
        "http://www.w3.org/2000/xmlns/",
        "http://www.w3.org/XML/1998/namespace",
    }
    return len(
        {
            item.namespaceURI
            for element in doc.getElementsByTagName("*")
            for item in (element, *element.attributes.values())
            if item.namespaceURI not in known
        }
    )


def update(raw, tag, *, comparison=None, edits=None):
    doc, targets = document(raw)
    if comparison is not None:
        comparison.update(_camera_report(doc, edits or {}, targets))
        comparison["opaqueNamespaces"] = _opaque_count(doc)
    report = {}
    camera = set()
    for target in targets:
        for n in [*target.attributes.values(), *target.childNodes]:
            if n.namespaceURI == CRS:
                camera.add(n.localName)
    data = raw
    for name in ("Rating", "Label"):
        node, old = field(targets, name)
        new = None
        if name == "Label" and tag in COLORS:
            new = tag
        if name == "Rating" and tag and re.fullmatch("★{1,5}", tag):
            new = str(len(tag))
        report[name] = {
            "before": old,
            "after": old if new is None else new,
            "conflict": new is not None and old is not None and old != new,
        }
        if new is None or new == old:
            continue
        data = _replace_scalar(raw, doc, targets[0], node, name, new)
    _, test = document(data)
    for key in report:
        if field(test, key)[1] != report[key]["after"]:
            raise ValueError("侧车回读不一致")
    return data, report, sorted(camera)


def _catalog(photos):
    """One scan per directory and pass, retaining only selected sidecar names."""
    catalog = {}
    for path in photos:
        catalog.setdefault(path.parent, {}).setdefault(_key(path.with_suffix(".xmp").name), [])
    for directory, expected in catalog.items():
        for candidate in directory.iterdir():
            matches = expected.get(_key(candidate.name))
            if matches is not None:
                matches.append(candidate)
    return catalog


def read(path, catalog=None):
    if catalog is None:
        catalog = _catalog([path])
    try:
        paths = catalog[path.parent][_key(path.with_suffix(".xmp").name)]
    except KeyError as exc:
        raise ValueError("原片路径已变化，请重新预览") from exc
    if not paths:
        return None
    if len(paths) > 1:
        raise ValueError("同名侧车有多个大小写版本")
    p = paths[0]
    if p.is_symlink() or p.resolve() != p or not p.is_file():
        raise ValueError("无法读取链接侧车")
    with p.open("rb") as f:
        data = f.read(2**20 + 1)
    if len(data) > 2**20:
        raise ValueError("单个侧车最大为 1 MB")
    return data


def plan(state, indices, source, req):
    if not state["root"] or len(indices) > 60:
        raise ValueError("从原片目录打开项目，选择 1–60 张照片")
    rows = []
    outputs = {}
    originals = {}
    seen = set()
    size = 0
    approved = state.get("brief")
    if approved and (
        state["revision"] != approved["revision"] or not set(indices) <= set(approved["indices"])
    ):
        raise ValueError("请先核对批准范围")
    target = req.get("targetProcess", "")
    if not isinstance(target, str) or (
        target and not re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,8})?", target)
    ):
        raise ValueError("目标处理版本请填数字或小数点，也可留空")
    photos = {i: source(i) for i in indices}
    catalog = _catalog(photos.values())
    for i in indices:
        path = photos[i]
        name = _name(path.with_suffix(".xmp").name)
        if _key(name) in seen:
            raise ValueError("选区中有同名侧车，请分批处理")
        seen.add(_key(name))
        original = read(path, catalog)
        tag = state.get("labels", {}).get(str(i))
        edits = state.get("edits", {}).get(str(i), {})
        comparison = {}
        originals[i] = original
        data, fields, camera = update(
            EMPTY if original is None else original, tag, comparison=comparison, edits=edits
        )
        # Process IDs are opaque. Even equal strings are not proof of matching rendering.
        process = comparison["process"]
        comparison["targetProcess"] = target
        comparison["targetStatus"] = (
            "unset"
            if not target
            else "unknown"
            if not process
            else "same"
            if process.strip() == target
            else "different"
        )
        size += len(data)
        if size > 8 * 1024**2:
            raise ValueError("总大小超过 8 MB，请分批处理")
        if source(i) != path:
            raise ValueError("原片路径已变化，请重新预览")
        changed = any(f["before"] != f["after"] for f in fields.values())
        flags = state.get("reviewFlags", {}).get(str(i)) or (tag if tag in ("⚑", "拒绝") else None)
        approximate = set(edits).intersection(_PARAMETERS)
        copy = changed or original is not None
        if copy:
            outputs[name] = data
        rows.append(
            {
                "i": i,
                "name": name,
                "exists": original is not None,
                "fields": fields,
                "flag": flags,
                "changed": changed,
                "original": hashlib.sha256(original).hexdigest() if original is not None else None,
                "copy": hashlib.sha256(data).hexdigest() if copy else None,
                "camera": camera,
                "comparison": comparison,
                "approximate": sorted(approximate),
                "unsupported": sorted(set(edits) - set(approximate)),
            }
        )
    stamp = token(state["id"], state["revision"], rows)
    if req["action"] == "sidecarPreview":
        return {"rows": rows, "token": stamp}
    conflicts = [row["i"] for row in rows if any(f["conflict"] for f in row["fields"].values())]
    replace, keep = req.get("resolve", []), req.get("preserve", [])
    if (
        req.get("confirm") is not True
        or req.get("token") != stamp
        or not all(
            isinstance(group, list) and all(type(i) is int for i in group)
            for group in (replace, keep)
        )
        or sorted(conflicts) != sorted(replace + keep)
    ):
        raise ValueError("侧车或授权已变更，请复核每项冲突")
    recheck = _catalog(photos.values())
    for row in rows:
        i = row["i"]
        if source(i) != photos[i] or read(photos[i], recheck) != originals[i]:
            raise ValueError("侧车在检查期间发生变化，请重新预览")
        if i in keep:
            original = originals[i]
            outputs[row["name"]] = original
            row.update(changed=False, copy=row["original"], decision="preserve")
            for field_info in row["fields"].values():
                field_info.update(requested=field_info["after"], after=field_info["before"])
        elif i in replace:
            row["decision"] = "replace"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in outputs.items():
            z.writestr(name, data)
        z.writestr(
            "pixcull-sidecars.json",
            json.dumps(
                {"schema": "pixcull.sidecar.v1", "items": rows}, ensure_ascii=False, indent=2
            ).encode(),
        )
    return {"archive": base64.b64encode(buf.getvalue()).decode("ascii")}
