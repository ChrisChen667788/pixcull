"""Locate the latest local render batch. An index never records successful verification."""

import hashlib
import json
import re
import uuid
from pathlib import Path

from pixcull.studio_proof import digest


def project_for(directory, base):
    """Only accept the two layouts published by the local renderer."""
    project = directory.parent
    if re.fullmatch(r"max-[1-9][0-9]{1,4}px", directory.name) and re.fullmatch(
        r"sizes-[a-z0-9_]+", project.name
    ):
        project = project.parent
    elif not re.fullmatch(r"develop-[a-z0-9_]+", directory.name):
        return None
    if project.parent == base and re.fullmatch("[0-9a-f]{32}", project.name):
        return project
    return None


def index(project, state, result, side, kind, *, pending=None):
    from pixcull.studio_edit import receipt_path

    variants = []
    for output in result.get("variants") or [result]:
        directory = Path(output["directory"])
        receipt = receipt_path(directory)
        # Standard paired receipts move with the unpublished parent. Protected
        # receipts and all single-size receipts already reside outside it.
        if pending is not None and receipt.parent == directory.parent != project:
            receipt = pending / receipt.name
        variants.append(
            {
                "folder": directory.relative_to(project).as_posix(),
                "side": output.get("side", side),
                "digest": digest(receipt),
            }
        )
    return {
        "batch": uuid.uuid4().hex,
        "revision": state["revision"],
        "kind": kind,
        "count": len(result["mapping"]),
        "variants": variants,
    }


def summary(state):
    saved = state.get("recentExport")
    if not saved or saved["revision"] != state["revision"]:
        return None
    return {k: saved[k] for k in ("batch", "revision", "count", "kind")} | {
        "sides": [v["side"] for v in saved["variants"]]
    }


def _verified(project, state, items, request):
    from pixcull.studio_edit import receipt_path

    current = summary(state)
    if not current or current["batch"] != request.get("batch"):
        raise ValueError("输出批次或项目已变更，请重新打开项目")
    number = request.get("variant")
    if type(number) is not int or not 0 <= number < len(current["sides"]):
        raise ValueError("请选择有效的输出尺寸")
    variant = state["recentExport"]["variants"][number]
    directory = project / variant["folder"]
    if (
        project_for(directory, project.parent) != project
        or directory.resolve() != directory
        or not directory.is_dir()
    ):
        raise ValueError("成品目录已移动或不可用，请手动核对")
    receipt = receipt_path(directory)
    if receipt.is_symlink() or not receipt.is_file():
        raise ValueError("输出凭据不可用，请手动核对")
    data = receipt.read_bytes()
    if hashlib.sha256(data).hexdigest() != variant["digest"]:
        raise ValueError("输出凭据已变更，请手动核对")
    proof = json.loads(data)
    if len(proof) != current["count"] or not proof.keys() <= {r["name"] for r in items}:
        raise ValueError("输出清单与原片记录不一致")
    return directory, proof, current


def output_frame(project, state, items, request, index):
    """Resolve only an indexed local render, never a client-supplied output name."""
    from pixcull.studio_proof import local

    directory, proof, current = _verified(project, state, items, request)
    row = proof.get(items[index]["name"])
    if row is None:
        raise ValueError("此帧不在本次成品中，请核对输出选区")
    if row["recipe"] != state.get("edits", {}).get(str(index), {}):
        raise ValueError("配方已改变，请重新输出")
    if row["space"] not in ("sRGB", "P3"):
        raise ValueError("无法核对成品的色彩空间")
    return local(directory, row["output"]), row, current["batch"]


def restore(project, state, items, request):
    directory, proof, current = _verified(project, state, items, request)
    roots = {
        state.get("sourceLinks", {})
        .get(name, {})
        .get("folder", state["root"] or str(project / "input"))
        for name in proof
    }
    if len(roots) != 1:
        raise ValueError("成品对应多个原片目录，请分批核对")
    return {
        "directory": str(directory),
        "originals": roots.pop(),
        "mapping": {name: row["output"] for name, row in proof.items()},
        "recentExport": current,
    }


def retry_export(project, state, items, indices, request, source, write):
    """Bind one explicit attempt to one render, including across a lost response.

    A private intent is written just before the final directory rename. Never
    replay from staging, publish an orphan or replace a newer batch on retry.
    """
    from pixcull.studio_proof import local, token

    attempt = request["outputAttempt"]
    if not isinstance(attempt, str) or not re.fullmatch("[0-9a-f]{32}", attempt):
        raise ValueError("输出请求编号无效，请重新打开输出窗口")
    path = project / f".pixcull-export-{attempt}.json"
    sides = [request["side"]] + ([request["secondSide"]] if "secondSide" in request else [])
    fingerprint = token(
        state["id"], state["revision"], indices, sides, request["kind"], request.get("output", {})
    )
    prior = (state.get("recentExport") or {}).get("batch")
    if path.is_symlink():
        raise ValueError("输出恢复记录不可用，请检查项目目录")
    if not path.exists():
        def prepare(result, pending):
            saved = index(
                project, state, result, request["side"], request["kind"], pending=pending
            )
            saved["batch"] = attempt
            intent = {"scope": fingerprint, "prior": prior, "saved": saved}
            write(path, json.dumps(intent, allow_nan=False).encode())
            return saved

        return prepare, None, None

    if not path.is_file() or path.stat().st_size > 8192:
        raise ValueError("输出记录异常，请手动核对成品目录")
    intent = json.loads(path.read_bytes())
    if intent.get("scope") != fingerprint:
        raise ValueError("输出条件与上次不同，请核对已有成品后再另存")
    if prior not in (attempt, intent["prior"]):
        raise ValueError("已有更新的输出批次，请核对上次输出")
    saved = intent["saved"]
    if (
        saved["batch"] != attempt or saved["revision"] != state["revision"]
        or saved["kind"] != request["kind"] or saved["count"] != len(indices)
        or [v["side"] for v in saved["variants"]] != sides
    ):
        raise ValueError("输出记录与本次请求不匹配")
    snapshot = state | {"recentExport": saved}
    variants = []
    for n, side in enumerate(sides):
        directory, proof, _ = _verified(
            project, snapshot, items, {"batch": attempt, "variant": n}
        )
        mapping = {}
        originals = None
        for i in indices:
            name = items[i]["name"]
            row = proof.get(name)
            if not row or row["recipe"] != state.get("edits", {}).get(str(i), {}):
                raise ValueError("输出选区或配方已变化，请先核对")
            original = source(i)
            if originals is None:
                originals = str(Path(original).parents[len(Path(name).parts) - 1])
            if digest(original) != row["source"] or digest(local(directory, row["output"])) != row["digest"]:
                raise ValueError("原片或成品内容已变化，已阻止重复写出")
            mapping[name] = row["output"]
        variants.append({
            "directory": str(directory), "mapping": mapping, "side": side, "originals": originals
        })
    response = variants[0] | {"recovered": True}
    if len(variants) > 1:
        response["variants"] = variants
    return None, response, saved
