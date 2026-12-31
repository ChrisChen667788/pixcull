"""Paired stress checks, never used to learn photographer preferences."""

import argparse
import json
import tempfile
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from pixcull.detectors.exposure import ExposureDetector
from pixcull.io.formats import ALL_EXTS
from pixcull.io.studio_preview import load_preview
from pixcull.scoring.studio import LEVELS
from pixcull.studio_edit import export
from pixcull.studio_proof import digest


def evaluate(root, limit):
    source = sorted(
        p
        for p in root.rglob("*")
        if p.suffix.lower() in ALL_EXTS
        and p.is_file()
        and not p.is_symlink()
        and not p.name.startswith(".")
    )
    rows = [source[i] for i in np.linspace(0, len(source) - 1, min(len(source), limit), dtype=int)]
    if not rows:
        raise ValueError("没有可测样片")
    detector = ExposureDetector()
    results = {
        "attempts": len(rows),
        "decoded": 0,
        "control_over": 0,
        "control_under": 0,
        "injected_over": 0,
        "injected_under": 0,
        "blur_decreases_detail": 0,
    }
    start = time.perf_counter()
    for path in rows:
        im = load_preview(path, max_side=1600)
        if im is None:
            continue
        rgb = np.asarray(im.convert("RGB"))
        results["decoded"] += 1
        for key, metric, value in (
            ("over", "highlight_clip_pct", 255),
            ("under", "shadow_clip_pct", 0),
        ):
            dirty = rgb.copy()
            dirty[: max(1, len(rgb) // 5)] = value
            for prefix, image in (("control", rgb), ("injected", dirty)):
                results[prefix + "_" + key] += int(
                    detector.analyze(Image.fromarray(image)).metrics[metric] >= LEVELS[key][1]
                )
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        results["blur_decreases_detail"] += int(
            cv2.Laplacian(gray, cv2.CV_64F).var()
            > cv2.Laplacian(cv2.GaussianBlur(gray, (15, 15), 4), cv2.CV_64F).var()
        )
    results["seconds"] = round(time.perf_counter() - start, 3)
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("--count", type=int, default=48)
    parser.add_argument("--export", choices=("JPEG", "TIFF16"))
    args = parser.parse_args()
    print(json.dumps(evaluate(args.root, args.count)), flush=True)
    if args.export:
        with tempfile.TemporaryDirectory() as work:
            files = sorted(
                f
                for f in args.root.rglob("*")
                if f.suffix.lower() in ALL_EXTS
                and not f.name.startswith(".")
                and not f.is_symlink()
            )[: args.count]
            original = [digest(f) for f in files]
            start = time.perf_counter()
            res = export(
                Path(work),
                [(f.relative_to(args.root).as_posix(), f, {"exposure": 0.3}) for f in files],
                args.export,
                2048,
            )
            print(
                json.dumps(
                    {
                        "files": len(res["mapping"]),
                        "format": args.export,
                        "seconds": round(time.perf_counter() - start, 3),
                        "unchanged": original == [digest(f) for f in files],
                    }
                )
            )
