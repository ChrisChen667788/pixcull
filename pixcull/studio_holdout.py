"""Opt-in five-genre holdouts. Consume a standalone snapshot, never auto-discover labels."""

from __future__ import annotations

import json
import math
import re
from collections import Counter, defaultdict
from statistics import mean

from pixcull.studio_taste import evaluate

GENRES = ("portrait", "landscape", "product", "macro", "architecture")
ORIGINS = {"blind", "photographer", "reviewed", "synthetic"}


def _prepare(doc):
    if doc["genre"] not in GENRES or doc["source"] not in ORIGINS:
        raise ValueError("未知题材或标注来源")
    for key in ("shoot", "photographer"):
        if not isinstance(doc[key], str) or not re.fullmatch("[A-Za-z0-9_-]{1,96}", doc[key]):
            raise ValueError("摄影师和场次须使用匿名编号")
    rows = doc["rows"]
    if (
        not isinstance(rows, list)
        or not rows
        or not isinstance(doc["assets"], list)
        or len(doc["assets"]) != len(rows)
    ):
        raise ValueError("每帧需要独立的来源摘要")
    if not all(
        isinstance(v, str) and re.fullmatch("[0-9a-f]{64}", v) for v in doc["assets"]
    ) or len(set(doc["assets"])) != len(rows):
        raise ValueError("场内摘要重复或不完整")
    clean = []
    for r in rows:
        # Human decisions, ranks with personal weights and client flags may leak labels.
        value = r["baseline"]
        if type(value) not in (float, int) or not math.isfinite(value):
            raise ValueError("需要未应用偏好的有效基础分")
        metrics = r["metrics"]
        if not isinstance(metrics, dict):
            raise ValueError("每帧需要明确的基础指标")
        people = metrics.get("people") or []
        if not isinstance(people, list) or len(people) > 128:
            raise ValueError("请核对人物指标")
        for group, keys in [(metrics, ("detail",))] + [
            (person, ("frontal", "laugh", "area")) for person in people
        ]:
            if not isinstance(group, dict):
                raise ValueError("人物指标格式无效")
            for key in keys:
                feature = group.get(key)
                if feature is not None and (
                    type(feature) not in (bool, float, int) or not math.isfinite(feature)
                ):
                    raise ValueError("指标必须为有效数值")
        clean.append({"score": value, "metrics": metrics})

    def ids(values):
        return (
            isinstance(values, list)
            and all(type(i) is int and 0 <= i < len(rows) for i in values)
            and len(set(values)) == len(values)
        )

    if (
        not ids(doc["keep"])
        or not ids(doc["critical"])
        or not set(doc["critical"]) <= set(doc["keep"])
    ):
        raise ValueError("关键帧及期望保留集不一致")
    if type(doc["limit"]) is not int or not 1 <= doc["limit"] <= len(rows):
        raise ValueError("选片配额无效")
    if "groups" in doc:
        if not isinstance(doc["groups"], list):
            raise ValueError("请提供互不重叠的组内索引")
        membership = {}
        for number, group in enumerate(doc["groups"]):
            if not ids(group) or len(group) < 2 or any(i in membership for i in group):
                raise ValueError("组内索引无效或跨组重复")
            membership.update(dict.fromkeys(group, number))
    if not isinstance(doc["comparisons"], list):
        raise ValueError("比较记录格式无效")
    seen = set()
    for c in doc["comparisons"]:
        if (
            not ids(c["indices"])
            or len(c["indices"]) < 2
            or type(c["winner"]) is not int
            or c["winner"] not in c["indices"]
        ):
            raise ValueError("相对判断超出场次")
        if "groups" in doc and (
            any(i not in membership for i in c["indices"])
            or len({membership[i] for i in c["indices"]}) != 1
        ):
            raise ValueError("相对判断必须在同一组中完成")
        pair = tuple(sorted(c["indices"]))
        if pair in seen:
            raise ValueError("重复或有争议的比较请先复核")
        seen.add(pair)
    return {**doc, "rows": clean}


def _ids(values):
    if not isinstance(values, list) or not all(
        isinstance(v, str) and re.fullmatch("[A-Za-z0-9_-]{1,96}", v) for v in values
    ):
        raise ValueError("场次与撤回记录须为匿名编号列表")
    return set(values)


def _unique_fields(pairs):
    row = dict(pairs)
    if len(row) != len(pairs):
        raise ValueError("快照存在重复字段，请核对原始导出")
    return row


def _invalid_number(_):
    raise ValueError("快照含有无效数值")


def _read_snapshot(raw):
    return json.loads(raw, object_pairs_hook=_unique_fields, parse_constant=_invalid_number)


def inspect_copy(raw, omit, checkpoint):
    """Only a deliberately supplied copy. Never discover or merge project labels."""
    if not isinstance(raw, str) or not raw or len(raw.encode("utf-8")) > 2_000_000:
        raise ValueError("请选择不超过 2 MB 的匿名评估快照")
    checkpoint()
    try:
        snap = _read_snapshot(raw)
        docs = snap["sessions"]
        if not isinstance(docs, list) or not 1 <= len(docs) <= 80:
            raise ValueError("工作台单次支持 1 至 80 场，请按完整题材拆分")
        removed = _ids(omit)
        if not removed <= _ids([d["shoot"] for d in docs]):
            raise ValueError("排除编号不在这份快照中，未生成报告")
        snap["withdrawn"] = sorted(_ids(snap.get("withdrawn", [])) | removed)
        if sum(len(d.get("rows", [])) for d in docs) > 10000 or sum(
            len(c.get("indices", [])) for d in docs for c in d.get("comparisons", [])
        ) > 20000:
            raise ValueError("单次评估上限为一万帧、两万个比较位置")
        report = audit(snap, checkpoint=checkpoint)
    except (KeyError, TypeError, AttributeError, OverflowError, RecursionError, json.JSONDecodeError):
        raise ValueError("快照格式或字段无效，未生成报告") from None
    report["omitted"] = len(removed)
    return report


def _conflicted_comparison(doc):
    """Legacy pairs have just indices and a winner. Never ignore explicit provenance."""
    for comparison in doc.get("comparisons", []):
        if not isinstance(comparison, dict):
            raise ValueError("比片记录必须为独立对象")
        if (
            comparison.get("origin", "human") != "human"
            or comparison.get("role", "photographer") != "photographer"
            or comparison.get("choice", "preferred") != "preferred"
            or comparison.get("source", doc.get("source")) != doc.get("source")
            or comparison.get("status", "complete") != "complete"
            or comparison.get("intent") == "technical"
            or comparison.get("consent", True) is not True
            or comparison.get("undone", False) is not False
            or comparison.get("disputed", False) is not False
            or "undo" in comparison
        ):
            return True
    return False


def audit(snapshot, *, checkpoint=None):
    """Recompute from scratch on every run, without reading previous models or metrics."""
    if snapshot.get("schema") != "pixcull.holdout.v1" or not isinstance(
        snapshot.get("sessions"), list
    ):
        raise ValueError("评估快照格式错误")
    docs = snapshot["sessions"]
    _ids([doc["shoot"] for doc in docs])
    revoked = _ids(snapshot.get("withdrawn", []))
    revoked.update(doc["shoot"] for doc in docs if doc.get("status") == "withdrawn")
    # Fail closed if a complete copy and an unfinished revision of a shoot coexist.
    blocked = {
        doc["shoot"]
        for doc in docs
        if doc.get("status") != "complete"
        or doc.get("consent") is not True
        or doc.get("disputed") is not False
    }
    # Removing only the bad pair would leave a potentially derived keep set in the fold.
    conflicts = {
        doc["shoot"] for doc in docs
        if doc["shoot"] not in revoked and doc["shoot"] not in blocked and _conflicted_comparison(doc)
    }
    blocked.update(conflicts)
    assets = defaultdict(set)
    for d in docs:
        hashes = d.get("assets", [])
        if not isinstance(hashes, list) or not all(
            isinstance(a, str) and re.fullmatch("[0-9a-f]{64}", a) for a in hashes
        ):
            raise ValueError("请核对匿名素材摘要，包括已撤回的记录")
        for a in hashes:
            assets[a].add(d["shoot"])
    excluded = Counter()
    reasons = Counter()
    origins = Counter()
    grouped = defaultdict(list)
    seen = set()
    for doc in docs:
        shoot = doc["shoot"]
        if shoot in revoked:
            excluded["withdrawn"] += 1
            continue
        if shoot in blocked:
            if shoot in conflicts:
                reasons["comparison"] += 1
            if doc.get("disputed") is not False:
                reasons["disputed"] += 1
            if doc.get("status") != "complete":
                reasons["unfinished"] += 1
            if doc.get("consent") is not True:
                reasons["noConsent"] += 1
            excluded["notCleared"] += 1
            continue
        if shoot in seen:
            raise ValueError("同一场次存在多个完成版本")
        seen.add(shoot)
        item = _prepare(doc)
        if any(len(assets[h]) > 1 for h in item["assets"]):
            excluded["sharedAssets"] += 1
            continue
        origins[item["source"]] += 1
        grouped[item["genre"]].append(item)
    if origins["synthetic"] and len(origins) > 1:
        raise ValueError("不得混合实拍与合成样本")
    result = {}
    for genre in GENRES:
        batch = grouped[genre]
        item = {"sessions": len(batch), "photographers": len({v["photographer"] for v in batch})}
        for key in ("photographer", "shoot"):
            reports = evaluate(batch, key, checkpoint=checkpoint)
            valid = [r for r in reports if r["fit"] == "candidate"]
            summary = {
                "tested": len(reports),
                "candidate": len(valid),
                "fallback": len(reports) - len(valid),
                "regressed": sum(
                    any(
                        row["base"][metric] is not None
                        and row["candidate"][metric] < row["base"][metric]
                        for metric in ("f1", "winRate")
                    )
                    for row in reports
                ),
                "newCriticalMisses": sum(v["candidate"]["newCriticalMisses"] for v in reports),
                # Keep the same per-genre order for both axes. No original identifiers.
                "folds": [
                    {
                        "fold": index,
                        "fit": row["fit"],
                        "evidence": row["evidence"],
                        "independent": row["independent"],
                        "groupCount": row["groupCount"],
                        "base": row["base"],
                        "candidate": row["candidate"],
                    }
                    for index, row in enumerate(reports, 1)
                ],
            }
            for m in ("base", "candidate"):
                for field in ("f1", "winRate", "criticalMisses", "changed", "movedFrames"):
                    vs = [r[m][field] for r in reports if r[m][field] is not None]
                    summary[m + "_" + field] = (
                        (mean(vs) if field in ("f1", "winRate") else sum(vs)) if vs else None
                    )
            summary["status"] = "insufficient"
            if valid and len(valid) == len(reports) and all(v["base"]["pairs"] for v in reports):
                gain = (
                    summary["candidate_f1"] > summary["base_f1"]
                    and summary["candidate_winRate"] > summary["base_winRate"]
                )
                # Recovering a different critical frame cannot offset losing one that
                # the baseline preserved, even when the aggregate miss count is flat.
                lost = summary["newCriticalMisses"] > 0 or summary["regressed"] > 0
                summary["status"] = "inspect" if gain and not lost else "keepBaseline"
            item[key] = summary
        result[genre] = item
    return {
        "schema": "pixcull.holdout-report.v1",
        "sources": dict(origins),
        "excluded": dict(excluded),
        "reasons": dict(reasons),
        "genres": result,
        "activation": False,
    }


def main():
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser(
        description="读取一份显式提供的匿名快照，将复核统计输出到标准输出。"
    )
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args()
    try:
        data = _read_snapshot(args.snapshot.read_text(encoding="utf-8-sig"))
        report = audit(data)
    except (KeyError, ValueError, TypeError, AttributeError, OSError, OverflowError, RecursionError):
        parser.error("快照缺项或存在冲突，请按说明核对。未生成评估。")
    print(json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
