"""Read-only RAW benchmark. Only aggregate statistics leave memory."""

import argparse
import json
import math
import statistics
import time
from collections import Counter
from pathlib import Path

from pixcull.io.formats import RAW_EXTS
from pixcull.scoring.studio import DEFAULT, assess, measure
from pixcull.studio import _detector, _image, _walk


def summary(samples):
    return (
        {
            "n": len(samples),
            "p50_ms": round(statistics.median(samples) * 1000, 2),
            "p95_ms": round(sorted(samples)[math.ceil(0.95 * len(samples)) - 1] * 1000, 2),
        }
        if samples
        else {"n": 0}
    )


def probe(folder, limit):
    started = time.perf_counter()
    items = [i for i in _walk(folder) if Path(i["name"]).suffix.lower() in RAW_EXTS]
    items = items[:limit]
    if not items:
        raise ValueError("No RAWs")
    inventory = time.perf_counter() - started
    timings = []
    counts = Counter()
    levels = {i: Counter() for i in (1, 2, 3)}
    first = None
    for n, item in enumerate(items, 1):
        path = folder / item["name"]
        before = time.perf_counter()
        try:
            if n <= 12:
                _image(path, 420)
        except (ValueError, OSError):
            counts["preview_failed"] += 1
        if n == min(12, len(items)):
            first = time.perf_counter() - started - sum(timings)
        before = time.perf_counter()
        try:
            m = measure(path, _detector())
            if m.get("error"):
                counts["unreadable"] += 1
            else:
                counts["decoded"] += 1
                if m["people"] is None:
                    counts["face_unknown"] += 1
                elif m["people"]:
                    counts["with_faces"] += 1
                for level, c in levels.items():
                    c.update(
                        assess(
                            m, DEFAULT | dict.fromkeys(("eyes", "blur", "over", "under"), level)
                        )["issues"]
                    )
        except Exception as exc:
            counts[type(exc).__name__] += 1
        timings.append(time.perf_counter() - before)
        if n % 50 == 0:
            print(n, dict(counts), round(sum(timings), 2), flush=True)
    return {
        "photos": len(items),
        "bytes": sum(i["size"] for i in items),
        "inventory_s": inventory,
        "first_thumbs_s": first,
        "measurement_s": sum(timings),
        "latency": summary(timings),
        "counts": counts,
        "risks_by_level": levels,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--limit", type=int, default=1000)
    args = parser.parse_args()
    print(json.dumps(probe(args.folder.resolve(), args.limit)))
