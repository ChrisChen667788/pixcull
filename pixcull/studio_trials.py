"""Local paired trials. Missing attempts stay visible. No clips or image identifiers."""

import json
from collections import Counter
from functools import lru_cache
from math import isfinite
from statistics import median, quantiles

SCENES = ("portrait", "landscape", "still", "macro", "architecture")
METRICS = ("seconds", "misses", "fatigue")
FAILURES = ("cancelled", "crash", "timeout", "incomplete")


@lru_cache(maxsize=64)
def _cutoff(n):
    # Distribution-free two-sided sign interval for independent paired medians.
    # For n<6 even the outer order statistics do not reach 95% coverage.
    cutoff = None
    mass = 0
    coefficient = 1
    total = 1 << n
    for k in range(n // 2):
        mass += coefficient
        if 40 * mass > total:
            break
        cutoff = k
        coefficient = coefficient * (n - k) // (k + 1)
    return cutoff


def _difference(data, *, eligible=True):
    n = len(data)
    if n == 0:
        return {"median": None, "interval95": None}
    data = sorted(data)
    cutoff = _cutoff(n) if eligible else None
    return {
        "median": round(median(data), 4),
        "interval95": [round(data[cutoff], 4), round(data[-cutoff - 1], 4)]
        if cutoff is not None
        else None,
    }


def _scores(attempt):
    if not isinstance(attempt, dict):
        raise ValueError("缺少任务结果")
    if set(attempt) == {"failure"} and attempt["failure"] in FAILURES:
        return False
    if "falseRejects" in attempt and (
        type(attempt["falseRejects"]) is not int or not 0 <= attempt["falseRejects"] <= 100000
    ):
        raise ValueError("误剔请填 0–100000 的整数，未测时留空")
    if (
        set(attempt) - {"falseRejects"} != set(METRICS)
        or type(attempt["seconds"]) not in (int, float)
        or not 0 < attempt["seconds"] <= 86400
        or not isfinite(attempt["seconds"])
        or type(attempt["misses"]) is not int
        or not 0 <= attempt["misses"] <= 100000
        or type(attempt["fatigue"]) is not int
        or not 1 <= attempt["fatigue"] <= 10
    ):
        raise ValueError("请填写任务秒数、漏交整数和 1–10 级疲劳，或明确记录失败原因")
    return True


def _tradeoffs(complete, metrics=("misses", "falseRejects")):
    """List faster arms with documented regressions, never inferring an unmeasured count."""
    cases = []
    for row in complete:
        a, b = row["A"], row["B"]
        if a["seconds"] == b["seconds"]:
            continue
        fast, slow = ("A", "B") if a["seconds"] < b["seconds"] else ("B", "A")
        extra = {
            key: row[fast][key] - row[slow][key]
            for key in metrics
            if key in a and row[fast][key] > row[slow][key]
        }
        if extra:
            cases.append(
                {
                    "pair": row["pair"],
                    "order": row["order"],
                    "faster": fast,
                    "secondsSaved": round(row[slow]["seconds"] - row[fast]["seconds"], 4),
                    "extra": extra,
                }
            )
    return cases


def _middle_half(values):
    if len(values) < 2:
        return None
    quartiles = quantiles(values, n=4, method="inclusive")
    return [round(quartiles[0], 4), round(quartiles[-1], 4)]


def import_pairs(raw, existing):
    """Validate a whole batch before replacing anything in the browser."""

    def unique(pairs):
        result = dict(pairs)
        if len(pairs) != len(result):
            raise ValueError("匿名记录存在重复字段，未合并。请从原始记录重新导出。")
        return result

    invalid = "请使用本页保存的匿名记录，最多 512 KiB。"
    if not isinstance(raw, str) or len(raw.encode("utf-8")) > 512 * 1024:
        raise ValueError(invalid)
    try:
        batch = json.loads(raw, object_pairs_hook=unique)
    except (json.JSONDecodeError, RecursionError):
        raise ValueError(invalid) from None
    if not isinstance(batch, list) or not batch or not isinstance(existing, list):
        raise ValueError(invalid)
    merged = existing + batch
    return {"pairs": merged, "report": paired(merged)}


def paired(rows):
    if not isinstance(rows, list) or len(rows) > 1000:
        raise ValueError("每次限 1000 组配对")
    seen = set()
    groups = {scene: [] for scene in SCENES}
    for row in rows:
        if (
            not isinstance(row, dict)
            or set(row) != {"pair", "scene", "order", "A", "B"}
            or row["scene"] not in SCENES
            or row["order"] not in ("AB", "BA")
            or type(row["pair"]) is not int
            or not 1 <= row["pair"] <= 999999
            or (row["scene"], row["pair"]) in seen
        ):
            raise ValueError("请检查样本编号、题材及盲测顺序，不可重复计入同一配对")
        seen.add((row["scene"], row["pair"]))
        a, b = _scores(row["A"]), _scores(row["B"])
        if a and b and ("falseRejects" in row["A"]) != ("falseRejects" in row["B"]):
            raise ValueError("请为两次任务都填写误剔张数，未测时两处都留空")
        groups[row["scene"]].append(row)
    result = {}
    for scene, attempts in groups.items():
        failures = [
            {"pair": r["pair"], "arm": arm, "reason": r[arm]["failure"]}
            for r in attempts
            for arm in "AB"
            if "failure" in r[arm]
        ]
        complete = [r for r in attempts if all("failure" not in r[arm] for arm in "AB")]
        measured = [row for row in complete if "falseRejects" in row["A"]]
        metrics = (*METRICS, "falseRejects") if measured else METRICS
        values = {
            key: [row["B"][key] - row["A"][key] for row in complete if key in row["A"]]
            for key in metrics
        }
        by_order = {}
        for order in ("AB", "BA"):
            group = [r for r in complete if r["order"] == order]
            by_order[order] = {
                "attempts": sum(r["order"] == order for r in attempts),
                "count": len(group),
                "falseRejectPairs": sum("falseRejects" in r["A"] for r in group),
                "median": {},
            }
            for key in metrics:
                scores = [r["B"][key] - r["A"][key] for r in group if key in r["A"]]
                by_order[order]["median"][key] = round(median(scores), 4) if scores else None
        first, second = by_order.values()
        balanced = first["count"] == second["count"] > 0
        divergent = [
            k for k in metrics if (first["median"][k] or 0) * (second["median"][k] or 0) < 0
        ]
        result[scene] = {
            "orders": by_order,
            "incomplete": {
                "onlyA": sum("failure" not in r["A"] and "failure" in r["B"] for r in attempts),
                "onlyB": sum("failure" not in r["B"] and "failure" in r["A"] for r in attempts),
                "neither": sum("failure" in r["A"] and "failure" in r["B"] for r in attempts),
            },
            "oppositeDirections": divergent,
            "intervalStatus": "tooFew"
            if len(complete) < 6
            else "imbalanced"
            if not balanced
            else "available",
            "count": len(complete),
            "attempts": len(attempts),
            "order": dict(Counter(r["order"] for r in attempts)),
            "failures": failures,
            "pairs": [[r["pair"], r["order"]] for r in attempts],
            "falseRejectPairs": len(measured),
            "tradeoffs": _tradeoffs(complete),
            # A faster but more tiring pass matters even if delivery was correct.
            # Keep it separate: the same pair can have both kinds of regression.
            "fatigueTradeoffs": _tradeoffs(complete, ("fatigue",)),
            # A near-zero median can hide many regressions. Count only observed
            # complete pairs and compare before rounding the reported medians.
            "directions": {
                key: {
                    "lowerA": sum(delta > 0 for delta in scores),
                    "equal": scores.count(0),
                    "lowerB": sum(delta < 0 for delta in scores),
                }
                for key, scores in values.items()
            },
            "middle50": {k: _middle_half(scores) for k, scores in values.items()},
            "differences": {
                k: _difference(scores, eligible=balanced and len(scores) == len(complete))
                for k, scores in values.items()
            },
        }
    return {"direction": "B-A", "scenes": result, "fatigueScale": [1, 10]}
