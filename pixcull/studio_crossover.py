"""Summarize anonymous, paired field reviews. No import from live labeling tools."""

from __future__ import annotations

import csv
import io
import math
import random
import re
from collections import Counter, defaultdict
from statistics import median

HEADER = [
    "genre",
    "person",
    "order",
    "arm",
    "scenes",
    "wrong_rejects",
    "promises",
    "missed",
    "seconds",
    "fatigue",
    "consent",
]
GENRES = ("portrait", "landscape", "product", "macro", "architecture", "wedding", "sport")
METRICS = ("wrongRejectRate", "missRate", "seconds", "fatigue")


def _rank(values, p):
    return sorted(values)[max(0, math.ceil(len(values) * p) - 1)]


def _metrics(pairs, ready, orders):
    # Each person contributes once. The intervals are descriptive, not a test of superiority.
    data = {}
    for column, name in enumerate(METRICS):
        a, b = ([pair[arm][column] for pair in pairs] for arm in "AB")
        diff = [y - x for x, y in zip(a, b, strict=True)]
        data[name] = {
            "A": {"p50": median(a), "p95": _rank(a, 0.95)},
            "B": {"p50": median(b), "p95": _rank(b, 0.95)},
            "medianBminusA": median(diff),
            "worseB": sum(v > 0 for v in diff),
            "worstBminusA": max(diff),
            "interval95": None,
        }
        # Opposite order effects can cancel out in the pooled median. Do
        # not expose a one-person cell or infer superiority from a crossover.
        if ready and len(diff) >= 4:
            split = {
                order: median(v for v, arm in zip(diff, orders, strict=True) if arm == order)
                for order in ("AB", "BA")
            }
            data[name]["byOrder"] = split
            data[name]["directionReversed"] = split["AB"] * split["BA"] < 0
        if ready:
            gen = random.Random(712)
            estimates = [median(gen.choices(diff, k=len(diff))) for _ in range(2000)]
            data[name]["interval95"] = [_rank(estimates, 0.025), _rank(estimates, 0.975)]
    return data


def summarize(rows, minimum):
    if type(minimum) is not int or not 2 <= minimum <= 5000 or minimum % 2:
        raise ValueError("请事先指定每题材计划的偶数人数，最少 2 人")
    if len(rows) > 10000:
        raise ValueError("每次最多核对 10000 行")
    withdrawn = set()
    codes = {}
    for i, row in enumerate(rows, 2):
        if (
            not isinstance(row, dict)
            or set(row) != set(HEADER)
            or not all(isinstance(row[k], str) for k in HEADER)
            or row["consent"] not in ("yes", "withdrawn")
            or not re.fullmatch(r"P[0-9]{4,8}", row["person"])
        ):
            raise ValueError(f"第 {i} 行需使用匿名代号、固定字段与明确同意状态")
        code = row["person"]
        if codes.setdefault(int(code[1:]), code) != code:
            raise ValueError(f"第 {i} 行匿名代号存在不同前导零，请核对撤回状态和重复记录")
        if row["consent"] == "withdrawn":
            withdrawn.add(row["person"])
    observations = defaultdict(dict)
    for i, row in enumerate(rows, 2):
        if row["person"] in withdrawn:
            continue
        key = (row["genre"], row["person"])
        arm = row["arm"]
        if (
            row["genre"] not in GENRES
            or row["order"] not in ("AB", "BA")
            or arm not in ("A", "B")
            or arm in observations[key]
        ):
            raise ValueError(f"第 {i} 行题材、顺序、分组无效或记录重复")
        try:
            n, wrong, promises, missed, fatigue = (
                int(row[k]) for k in ("scenes", "wrong_rejects", "promises", "missed", "fatigue")
            )
            seconds = float(row["seconds"])
        except (ValueError, OverflowError) as exc:
            raise ValueError(f"第 {i} 行统计值无效") from exc
        if not (
            0 < n <= 1000000
            and 0 <= wrong <= n
            and 0 < promises <= 100000
            and 0 <= missed <= promises
            and 0 < seconds <= 86400
            and 1 <= fatigue <= 7
        ):
            raise ValueError(f"第 {i} 行分母、时长或疲劳评分越界")
        observations[key][arm] = (
            (row["order"], n, promises),
            (wrong / n, missed / promises, seconds, fatigue),
        )
    report = {}
    for genre in GENRES:
        pairs, orders = [], []
        order = Counter()
        pending = 0
        missing_arm, unfinished = Counter(), Counter()
        for (group, _), obs in sorted(observations.items()):
            if group != genre:
                continue
            if len(obs) != 2:
                pending += 1
                missing_arm["B" if "A" in obs else "A"] += 1
                unfinished[next(iter(obs.values()))[0][0]] += 1
                continue
            if obs["A"][0] != obs["B"][0]:
                raise ValueError("同一对的顺序、场景数或承诺数不一致")
            orders.append(obs["A"][0][0])
            order[orders[-1]] += 1
            pairs.append({arm: obs[arm][1] for arm in "AB"})
        if not pairs and not pending:
            continue
        ready = len(pairs) >= minimum and order["AB"] == order["BA"] and not pending
        report[genre] = {
            "complete": len(pairs),
            "incomplete": pending,
            "missingArm": {k: missing_arm[k] for k in "AB"},
            "openSlots": {
                k: max(0, minimum // 2 - order[k] - unfinished[k]) for k in ("AB", "BA")
            },
            "overPlan": any(
                order[k] + unfinished[k] > minimum // 2 for k in ("AB", "BA")
            ),
            "AB": order["AB"],
            "BA": order["BA"],
            "balancedAndEnough": ready,
            "metrics": _metrics(pairs, ready, orders) if pairs else {},
        }
    return {"plannedPerGenre": minimum, "withdrawn": len(withdrawn), "byGenre": report}


def review_csv(request):
    """Bound browser workloads. The command-line tool can process larger batches."""
    text = request.get("csv")
    if not isinstance(text, str) or not text or len(text.encode("utf-8")) > 512000:
        raise ValueError("请选择 512 KB 以内的匿名 CSV 副本")
    if request.get("scale") != "crossover-7":
        raise ValueError("请先确认来源使用 1–7 级疲劳量表")
    reader = csv.DictReader(io.StringIO(text.removeprefix("\ufeff"), newline=""), strict=True)
    try:
        if reader.fieldnames != HEADER:
            raise ValueError("请使用七级量表模板，保留表头与列顺序")
        rows = []
        for row in reader:
            if len(rows) == 400:
                raise ValueError("本机交互复核最多 400 行，较大批次请使用离线脚本")
            rows.append(row)
    except csv.Error:
        raise ValueError("CSV 引号或字段不完整，请检查导出格式") from None
    if not rows:
        raise ValueError("表内没有记录")
    report = summarize(rows, request.get("minimum"))
    return {
        "schema": "pixcull.crossover.1", "fatigueScale": [1, 7],
        "direction": "B-A", "interval": "paired-bootstrap-median-95", **report,
    }
