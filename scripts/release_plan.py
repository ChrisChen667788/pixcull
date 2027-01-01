"""Validate the PixCull product roadmap without treating targets as releases."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path

DOCS = Path(__file__).resolve().parents[1] / "docs"
STATES = {"局部实现", "待开发", "待专项验收", "已验收"}
VERSION = re.compile(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}")


@dataclass(frozen=True)
class Target:
    index: int
    version: str
    legacy: str
    dependency: str
    work: str
    acceptance: str
    status: str


def parse(plan: str, original: str) -> list[Target]:
    previous = [
        line.strip("|").split("|")
        for line in original.splitlines()
        if re.match(r"\|3\.\d{3}\|", line)
    ]
    if len(previous) != 100:
        raise ValueError("Missing legacy contract")
    result = []
    seen = set()
    prior = (3, 175, 0)
    generation = 0
    for line in plan.splitlines():
        heading = re.match(r"## PixCull (\d+) ·", line)
        if heading:
            generation = int(heading[1])
        if not re.match(r"\|\d", line):
            continue
        idx, version, old, pre, goal, check, status = line.strip("|").split("|")
        n = len(result) + 1
        if idx != f"{n:03}" or not VERSION.fullmatch(version):
            raise ValueError(f"Invalid ID or version at row {n}")
        major, minor, patch = prior
        number = tuple(map(int, version.split(".")))
        if (
            number[0] != generation
            or number not in {(major + 1, 0, 0), (major, minor + 1, 0), (major, minor, patch + 1)}
            or (n == 1 and version != "4.0.0")
        ):
            raise ValueError(f"Out-of-sequence version {version}")
        if n <= 100:
            task, _, requires, content, criteria = previous[n - 1]
            if (old, pre, goal, check) != (
                task,
                "原 " + requires,
                content,
                criteria,
            ) or task != f"3.{175 + n}":
                raise ValueError(f"Legacy task changed at {version}")
        elif old != "—" or not re.fullmatch(r"序 [1-9]\d*", pre) or int(pre[2:]) >= n:
            raise ValueError(f"Invalid dependency at {version}")
        if not goal.strip() or goal in seen or not check.strip() or status not in STATES:
            raise ValueError(f"Missing or duplicate work at {version}")
        if status == "已验收" and not re.search(rf"^### 验收 {re.escape(version)} .+", plan, re.M):
            raise ValueError(f"Missing evidence at {version}")
        seen.add(goal)
        result.append(Target(n, version, old, pre, goal, check, status))
        prior = number
    if len(result) != 200:
        raise ValueError(f"Expected 200 product targets, found {len(result)}")
    return result


def targets():
    return parse(
        *(
            p.read_text(encoding="utf-8")
            for p in (DOCS / "ROADMAP-200.md", DOCS / "ROADMAP-v3.176-v3.275.md")
        )
    )


# Freeze the engineering queue at the start of the 100-target request. Do not
# select by live status or a completed task would silently move the finish line.
BATCH = (
    (18, 18),
    (24, 25),
    (30, 43),
    (45, 53),
    (55, 63),
    (65, 73),
    (75, 83),
    (85, 93),
    (95, 132),
)


# First 150 outstanding targets at the next hand-off. Earlier acceptances
# remain outside this queue even if their status later changes.
BATCH_150 = (
    (3, 3),
    (6, 11),
    (13, 31),
    (35, 103),
    (105, 105),
    (112, 112),
    (117, 157),
    (159, 164),
    (168, 173),
)


def queue_digest(rows):
    """Bind evidence to ordered targets, including scope, status and acceptance terms."""
    data = json.dumps([asdict(row) for row in rows], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(data.encode()).hexdigest()


def development_batch(rows, size=100):
    ranges = {100: BATCH, 150: BATCH_150, 200: ((1, 200),)}.get(size)
    if not ranges:
        raise ValueError("Unknown development batch")
    ids = [i for first, last in ranges for i in range(first, last + 1)]
    selected = [row for row in rows if row.index in ids]
    if len(ids) != size or [row.index for row in selected] != ids:
        raise ValueError("Invalid development batch")
    return selected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", help="Target number or original task number")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--batch", action="store_const", const=100, help="Fixed 100-target cohort")
    group.add_argument(
        "--batch-150",
        dest="batch",
        action="store_const",
        const=150,
        help="Fixed 150-target follow-up cohort",
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        rows = targets()
        if args.batch:
            rows = development_batch(rows, args.batch)
    except (ValueError, OSError) as e:
        parser.error(str(e))
    if args.version:
        rows = [r for r in rows if args.version in (r.version, r.legacy) and args.version != "—"]
        if not rows:
            parser.error("Unknown target")
    if args.json:
        print(json.dumps([asdict(r) for r in rows], ensure_ascii=False, indent=2))
        return
    counts = Counter(r.status for r in rows)
    print(f"{len(rows)} 个目标 · " + " · ".join(f"{k} {counts[k]}" for k in sorted(STATES)))
    if args.version:
        queue = rows
    else:
        # Keep external acceptance visible without obscuring the next engineering task.
        queue = []
        for statuses in ({"待专项验收"}, {"局部实现", "待开发"}):
            row = next((r for r in rows if r.status in statuses), None)
            if row:
                queue.append(row)
    for row in queue:
        print(
            f"{row.index:03}  {row.version}  {row.status}  {row.work}\n验收要求  {row.acceptance}"
        )


if __name__ == "__main__":
    main()
