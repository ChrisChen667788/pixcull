"""Summarize anonymous, paired field reviews. No import from live labeling tools."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pixcull.studio_crossover import HEADER, summarize  # noqa: E402

__all__ = ["HEADER", "summarize"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("--minimum", type=int, required=True)
    args = parser.parse_args()
    if args.csv.stat().st_size > 2_000_000:
        parser.error("仅支持 2 MB 以内的匿名统计表")
    with args.csv.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, strict=True)
        if reader.fieldnames != HEADER:
            parser.error("请使用约定列名和顺序")
        try:
            print(json.dumps(summarize(list(reader), args.minimum), indent=2, ensure_ascii=False))
        except (ValueError, csv.Error) as exc:
            parser.error(str(exc))


if __name__ == "__main__":
    main()
