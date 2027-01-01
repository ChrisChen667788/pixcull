"""Offline release evidence tools. Read only, no packaging, tagging, uploads or publishing."""

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

from pixcull.studio_proof import digest
from pixcull.studio_trials import paired
from scripts.release_plan import queue_digest, targets


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("清单字段重复")
        result[key] = value
    return result


def _stamp(path):
    info = path.stat()
    if path.is_symlink() or not path.is_file() or info.st_nlink != 1:
        raise ValueError("演练文件不能使用链接")
    return info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_dev


def _preview_evidence(path, expected):
    # Bounded, lossless diagnostics only for 8-bit RGB PNG. Never return pixels, tags or paths.
    from PIL import Image

    before = _stamp(path)
    if before[1] > 32 * 1024**2 or path.suffix.lower() != ".png":
        return None
    with path.open("rb") as stream:
        header = stream.read(26)
        if (
            not header.startswith(b"\x89PNG\r\n\x1a\n")
            or header[12:16] != b"IHDR"
            or header[24:26] != b"\x08\x02"
            or int.from_bytes(header[16:20], "big") * int.from_bytes(header[20:24], "big")
            > 12_000_000
        ):
            return None
        stream.seek(0)
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise ValueError("输出正在变化")
        stream.seek(0)
        with Image.open(stream, formats=["PNG"]) as image:
            if (
                image.mode != "RGB"
                or getattr(image, "n_frames", 1) != 1
                or "transparency" in image.info
            ):
                return None
            pixels = hashlib.sha256()
            for y in range(0, image.height, 128):
                pixels.update(image.crop((0, y, image.width, min(y + 128, image.height))).tobytes())
            profile = image.info.get("icc_profile") or b""
            if len(profile) > 1024**2:
                return None
            result = (image.size, pixels.digest(), profile)
    if _stamp(path) != before:
        raise ValueError("输出正在变化")
    return result


def _explain_output(before, after, original, current):
    if original is None or current is None:
        return {"status": "added" if original is None else "missing"}
    try:
        a = _preview_evidence(before, original)
        b = _preview_evidence(after, current)
    except (ValueError, OSError, TypeError, SyntaxError):
        return {"status": "unreadable"}
    if not a or not b:
        return {"status": "notCompared"}
    profile = "same" if a[2] == b[2] else "changed"
    if (
        profile == "changed"
        and len(a[2]) >= 128
        and a[2][36:40] == b"acsp"
        and a[2][:24] == b[2][:24]
        and a[2][36:] == b[2][36:]
    ):
        profile = "creationFieldOnly"
    return {"status": "compared", "samePixels": a[:2] == b[:2], "profile": profile}


def _json(path):
    if path.resolve() != path or not path.is_file() or path.stat().st_size > 8 * 1024**2:
        raise ValueError("清单缺失、含链接或过大")
    before = _stamp(path)
    value = json.loads(path.read_bytes(), object_pairs_hook=_unique_fields)
    if before != _stamp(path):
        raise ValueError("清单正在变化")
    return value


def _dir_stamp(path):
    if path.resolve() != path or not path.is_dir():
        raise ValueError("演练目录不可用")
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns


def _readback(directory, files, directories):
    directories[directory] = _dir_stamp(directory)
    decisions = directory / "decisions.json"
    files[decisions] = _stamp(decisions)
    manifest = _json(decisions)
    if not isinstance(manifest, dict) or not manifest:
        raise ValueError("逐文件选择记录不能为空")
    hashes = {}
    for name, vote in manifest.items():
        if not re.fullmatch("[A-Za-z0-9_-]{1,64}", name) or vote not in (
            "keep",
            "maybe",
            "cull",
            "unset",
        ):
            raise ValueError("只接受匿名文件代号和规范的判片状态")
    for group in ("sources", "outputs"):
        root = directory / group
        directories[root] = _dir_stamp(root)
        names = set()
        for f in sorted(root.iterdir()):
            if (
                not f.is_file()
                or f.resolve() != f
                or f.stat().st_size == 0
                or not re.fullmatch("[A-Za-z0-9_-]{1,64}[.][A-Za-z0-9]{1,12}", f.name)
            ):
                raise ValueError("请使用无链接的非空匿名文件副本")
            if f.name.lower() in names or f.stem not in manifest:
                raise ValueError("存在无判片记录的文件或同名冲突")
            files[f] = _stamp(f)
            names.add(f.name.lower())
            hashes[group + "/" + f.name] = digest(f)
        stems = {Path(n).stem for n in hashes if n.startswith(group + "/")}
        if (group == "sources" and stems != set(manifest)) or (group == "outputs" and not stems):
            raise ValueError("缺少演练对照文件")
    return hashes, manifest


def _stage_delta(folder, reference, step, files, decisions, current, votes, explain):
    changed = [
        name
        for name in sorted(files.keys() | current.keys())
        if files.get(name) != current.get(name)
    ]
    labels = [
        key
        for key in sorted(decisions.keys() | votes.keys())
        if decisions.get(key) != votes.get(key)
    ]
    # A single "changed" count can hide an omitted original behind a new
    # export. Keep separate, anonymous buckets even beyond the PNG sample.
    delta = {kind: {"added": 0, "missing": 0, "modified": 0} for kind in ("sources", "outputs")}
    for name in changed:
        kind = name.partition("/")[0]
        reason = "added" if name not in files else "missing" if name not in current else "modified"
        delta[kind][reason] += 1
    result = {"files": len(current), "changed": changed, "choices": labels, "fileDelta": delta}
    if explain:
        outputs = [name for name in changed if name.startswith("outputs/")]
        result["diagnostics"] = {
            name: _explain_output(
                folder / reference / name,
                folder / step / name,
                files.get(name),
                current.get(name),
            )
            for name in outputs[:12]
        }
        result["unexamined"] = max(0, len(outputs) - 12)
    return result


def replay(root, *, explain=False):
    root = Path(root).absolute()
    versions = sorted({int(row.version.split(".")[0]) for row in targets()})
    results = []
    for v in versions:
        folder = root / str(v)
        if folder.is_symlink() or not folder.is_dir():
            results.append({"generation": v, "status": "missing"})
            continue
        try:
            # A baseline or its authorization can change during a long replay.
            # Pin directory membership too, so a late output cannot be missed.
            directories = {folder: _dir_stamp(folder)}
            authorization = folder / "fixture.json"
            stamps = {authorization: _stamp(authorization)}
            proof = _json(authorization)
            if (
                not isinstance(proof, dict)
                or proof.get("authorized") is not True
                or proof.get("kind") not in ("test", "real")
            ):
                raise ValueError("未确认授权")
            if "to" in proof and (
                not isinstance(proof["to"], str)
                or not re.fullmatch(rf"{v}\.[0-9]+\.[0-9]+(?:(?:\.dev|a|b|rc)[0-9]+)?", proof["to"])
            ):
                raise ValueError("夹具版本不属于该代")
            artifact = proof.get("artifactSha256")
            if artifact is not None and (
                not isinstance(artifact, str) or not re.fullmatch("[0-9a-f]{64}", artifact)
            ):
                raise ValueError("构建摘要无效")
            files, decisions = _readback(folder / "baseline", stamps, directories)
            checks = {}
            for step in ("upgrade", "rollback", "offline"):
                current, votes = _readback(folder / step, stamps, directories)
                if step == "upgrade":
                    upgraded, upgraded_votes = current, votes
                checks[step] = _stage_delta(
                    folder, "baseline", step, files, decisions, current, votes, explain
                )
            # A different result on the older build must still block the
            # migration, even if both candidate exports are byte-identical.
            repeat = _stage_delta(
                folder, "upgrade", "offline", upgraded, upgraded_votes, current, votes, explain
            )
            if any(_dir_stamp(p) != s for p, s in directories.items()) or any(
                _stamp(p) != s for p, s in stamps.items()
            ):
                raise ValueError("演练副本或授权已变化")
            passed = not any(row["changed"] or row["choices"] for row in checks.values())
            results.append(
                {
                    "generation": v,
                    "kind": proof["kind"],
                    "artifactSha256": artifact,
                    "status": "match" if passed else "changed",
                    "steps": checks,
                    "offlineVsUpgrade": repeat,
                }
            )
        except (OSError, ValueError, TypeError, KeyError):
            results.append({"generation": v, "status": "invalid"})
    return results


def review(rows, artifact=None, *, replays=None):
    if len(rows) != 200 or list(rows) != list(targets()):
        raise ValueError("需要完整的 200 项路线图，版本、状态、验收条件须与当前工作树一致")
    gaps = [
        {
            "index": r.index,
            "version": r.version,
            "status": r.status,
            "work": r.work,
            "needs": r.acceptance,
        }
        for r in rows
        if r.status != "已验收"
    ]
    doc = {
        "schema": "pixcull.candidate.check.1",
        "targets": len(rows),
        "queueDigest": queue_digest(rows),
        "counts": dict(Counter(r.status for r in rows)),
        "gaps": gaps,
        "releaseAuthorized": False,
        "evidenceRequired": [
            "photographer-paired-trials",
            "authorized-generation-replays",
            "rollback",
            "supported-platforms",
            "verification-records",
        ],
        "state": "blocked" if gaps else "evidence-review",
    }
    if artifact is not None:
        path = Path(artifact).absolute()
        if (
            path.resolve() != path
            or not path.is_file()
            or path.stat().st_size == 0
            or path.suffix not in (".whl", ".zip", ".dmg")
        ):
            raise ValueError("只接受本机构建副本")
        original = _stamp(path)
        doc["artifact"] = {"size": original[1], "sha256": digest(path)}
    doc["generations"] = []
    checks = {item["generation"]: item for item in replay(replays)} if replays is not None else {}
    supported = sorted({int(row.version.split(".")[0]) for row in rows})
    for generation in supported:
        bucket = [row for row in rows if int(row.version.split(".")[0]) == generation]
        check = checks.get(generation, {})
        state = check.get("status", "notProvided")
        bound = bool(
            check.get("artifactSha256")
            and check["artifactSha256"] == doc.get("artifact", {}).get("sha256")
        )
        if state != "match" or not bound:
            doc["state"] = "blocked"
        repeat = check.get("offlineVsUpgrade")
        doc["generations"].append(
            {
                "generation": generation,
                "targets": len(bucket),
                "remaining": [row.index for row in bucket if row.status != "已验收"],
                "replay": state,
                "boundToArtifact": bound,
                "offlineVsUpgrade": {
                    "files": repeat["files"],
                    "changed": len(repeat["changed"]),
                    "choices": len(repeat["choices"]),
                } if repeat else None,
                "fileDelta": {
                    **{name: data["fileDelta"] for name, data in check.get("steps", {}).items()},
                    **({"offlineVsUpgrade": repeat["fileDelta"]} if repeat else {}),
                },
                "stages": {
                    stage: {
                        "files": data["files"],
                        "changed": len(data["changed"]),
                        "choices": len(data["choices"]),
                    }
                    for stage, data in check.get("steps", {}).items()
                },
            }
        )
    # Distinguish regressions in the new build from differences observed
    # even after rolling back to the old build. Never waive a changed byte.
    for generation in doc["generations"]:
        delta = generation["fileDelta"]
        if not delta:
            continue
        generation["risks"] = [
            label for label, present in (
                ("originals", any(any(d["sources"].values()) for d in delta.values())),
                ("missing-output", any(d["outputs"]["missing"] for d in delta.values())),
                ("added-output", any(d["outputs"]["added"] for d in delta.values())),
                ("modified-output", any(d["outputs"]["modified"] for d in delta.values())),
                ("selection", any(d["choices"] for d in generation["stages"].values())),
                ("rollback", any(generation["stages"]["rollback"][k] for k in ("changed", "choices"))),
                ("offline-repeat", any(generation["offlineVsUpgrade"][k] for k in ("changed", "choices"))),
            ) if present
        ]
    if artifact is not None and (path.resolve() != path or _stamp(path) != original):
        raise ValueError("演练期间候选包发生变化，请重新核对")
    if list(rows) != list(targets()):
        raise ValueError("演练期间路线图发生变化，请重新核对")
    doc["planDigest"] = hashlib.sha256(
        json.dumps([vars(r) for r in rows], sort_keys=True).encode()
    ).hexdigest()
    return doc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cli = parser.add_subparsers(dest="command", required=True)
    cli.add_parser("paired").add_argument("pairs", type=Path)
    compare = cli.add_parser("replay")
    compare.add_argument("directory", type=Path)
    compare.add_argument(
        "--explain",
        action="store_true",
        help="逐阶段抽查前 12 个变化输出，仅诊断有界 RGB PNG，保留文件差异",
    )
    candidate = cli.add_parser("candidate")
    candidate.add_argument("--artifact", type=Path)
    candidate.add_argument(
        "--require-ready", action="store_true", help="有未验目标或跨代回放缺口时保留报告并以非零状态退出"
    )
    candidate.add_argument(
        "--replays", type=Path, help="本机已授权演练目录，按产品代际核对候选构建摘要"
    )
    args = parser.parse_args()
    if args.command == "paired":
        result = paired(_json(args.pairs.absolute()))
    elif args.command == "replay":
        result = replay(args.directory, explain=args.explain)
    else:
        result = review(targets(), args.artifact, replays=args.replays)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    if args.command == "candidate" and args.require_ready and result["state"] == "blocked":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
