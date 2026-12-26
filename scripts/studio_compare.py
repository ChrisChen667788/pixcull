"""Compare unscaled captures. Reference images stay outside the repository."""

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image


def compare(reference, candidate, indexes, tolerance):
    result = {}
    for name, spec in indexes.items():
        if spec.get("candidate_missing"):
            result[name] = {"status": "unmeasured", "reason": spec["candidate_missing"]}
            continue
        source, target = reference / spec["file"], candidate / (name + ".png")
        coords = candidate / (name + ".json")
        if not all(p.is_file() for p in (source, target, coords)):
            result[name] = {
                "status": "unmeasured",
                "missing": [p.name for p in (source, target, coords) if not p.is_file()],
            }
            continue
        with Image.open(source) as a, Image.open(target) as b:
            if a.size != b.size or list(a.size) != spec["size"]:
                result[name] = {"status": "unmeasured", "reason": "canvas mismatch"}
                continue
            error = np.abs(
                np.array(a.convert("RGB"), dtype=np.int16)
                - np.array(b.convert("RGB"), dtype=np.int16)
            ).max(axis=-1)
        for x, y, w, h in spec["mask"].values():
            error[y : y + h, x : x + w] = -1
        actual = json.loads(coords.read_text())
        delta = {
            key: [round(n - v, 1) for n, v in zip(actual[key], rect, strict=True)]
            if actual.get(key)
            else None
            for key, rect in spec["controls"].items()
        }
        measured = error >= 0
        diff = error > tolerance["channel"]
        zones = []
        for y in range(0, error.shape[0], 96):
            for x in range(0, error.shape[1], 96):
                zones.append([int(diff[y : y + 96, x : x + 96].sum()), x, y])
        accurate = all(d and max(map(abs, d)) <= tolerance["geometry"] for d in delta.values())
        result[name] = {
            "status": "within" if accurate and not diff.any() and measured.any() else "different",
            "geometry_within": accurate,
            "state_difference": spec.get("state_difference"),
            "delta": delta,
            "coverage": float(measured.mean()),
            "fraction_outside": float(diff.sum() / max(1, measured.sum())),
            "hotspots_count_x_y": sorted(zones, reverse=True)[:6],
        }
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    rules = json.loads(
        (Path(__file__).resolve().parents[1] / "docs/studio-reference.json").read_text()
    )
    print(
        json.dumps(
            compare(args.reference, args.candidate, rules["screens"], rules["tolerance"]), indent=2
        )
    )
