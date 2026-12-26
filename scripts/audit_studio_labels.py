"""Measure coverage of explicit historical notes. Never infer a negative from silence."""

import csv
import json
import math
import re
import sys

from pixcull.scoring.studio import LEVELS


def audit(rows):
    signals = {
        "eyes": ("闭眼", "face_max_blink"),
        "blur": ("人脸模糊|脸部模糊", "face_region_lap_var"),
        "over": ("过曝", "highlight_clip_pct"),
        "under": ("欠曝|曝光不足|环境过暗", "shadow_clip_pct"),
    }
    result = {}
    for key, (pattern, column) in signals.items():
        declared = [r for r in rows if re.search(pattern, r.get("notes", ""))]
        observed = [
            float(r[column]) for r in declared if r.get(column) and math.isfinite(float(r[column]))
        ]
        result[key] = {
            "positive": len(declared),
            "measured": len(observed),
            "hits": [
                sum(v < t if key == "blur" else v >= t for v in observed) for t in LEVELS[key]
            ],
            "explicit_negatives": 0,
        }
    return result


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf-8-sig", newline="") as f:
        print(json.dumps(audit(list(csv.DictReader(f))), indent=2))
