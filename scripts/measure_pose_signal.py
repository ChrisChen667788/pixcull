#!/usr/bin/env python3
"""Pose analysis for PixCull issue #11.

Maps blind labels to photos, runs MediaPipe PoseLandmarker, computes
photographer-relevant placement features, then tests whether those features
separate keep from cull.

Output: aggregate per-shoot AUC only.
"""

from __future__ import annotations

import csv
import json
import os
from pathlib import Path

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
SHEET_TO_SCORED = {
    "portrait": "scored/portrait",
    "landscape": "scored/landscape",
    "portrait_check": "scored/contig_portrait",
    "portrait2_check": "scored/contig_portrait2",
    "event_check": "scored/contig_event",
    "burst_check": "scored/contig",
}


# ---------------------------------------------------------------------------
# Step 1: build verdict + path table
# ---------------------------------------------------------------------------
def build_photo_table(base):
    """Returns list of dicts: sheet, filename, path, verdict, scores_row."""
    rows = []
    for sheet_name, scored_subdir in SHEET_TO_SCORED.items():
        blind_path = base / "blind_2026-09-12" / f"{sheet_name}.json"
        scores_path = base / scored_subdir / "scores.csv"

        with open(blind_path) as f:
            sheet = json.load(f)
        verdicts = sheet["verdicts"]

        with open(scores_path, newline="", encoding="utf-8") as f:
            score_rows = {r["filename"]: r for r in csv.DictReader(f)}

        for fname, verdict in verdicts.items():
            sr = score_rows.get(fname, {})
            path = sr.get("path", "")
            if not path:
                # Try to infer
                path_guess = base / scored_subdir.replace("scored/", "") / fname
                if path_guess.exists():
                    path = str(path_guess)
            rows.append(
                {
                    "sheet": sheet_name,
                    "filename": fname,
                    "path": path,
                    "verdict": verdict,
                    "score_final": sr.get("score_final", ""),
                    "face_count": sr.get("face_count", ""),
                    "scene": sr.get("scene", ""),
                    "laplacian_global": sr.get("laplacian_global", ""),
                    "face_max_blink": sr.get("face_max_blink", ""),
                    "face_min_ear": sr.get("face_min_ear", ""),
                    "rubric_subject_stars": sr.get("rubric_subject_stars", ""),
                    "rubric_technical_stars": sr.get("rubric_technical_stars", ""),
                    "decision_machine": sr.get("decision", ""),
                    "img_width": sr.get("img_width", ""),
                    "img_height": sr.get("img_height", ""),
                    "subject_fraction": sr.get("subject_fraction", ""),
                }
            )
    return rows


# ---------------------------------------------------------------------------
# Step 2: run pose landmarker
# ---------------------------------------------------------------------------
def run_pose(path: str, detector) -> dict:
    """Run pose detection, return feature dict."""
    import cv2
    import mediapipe as mp

    img = cv2.imread(path)
    if img is None:
        return {"pose_error": "read_failed", "person_present": 0, "num_persons": 0}

    # Resize long edge to 1024
    h, w = img.shape[:2]
    long = max(h, w)
    if long > 1024:
        scale = 1024 / long
        img = cv2.resize(img, (int(w * scale), int(h * scale)))
        h, w = img.shape[:2]

    rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
    mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
    result = detector.detect(mp_image)

    n = len(result.pose_landmarks)
    if n == 0:
        return {
            "pose_error": "",
            "person_present": 0,
            "num_persons": 0,
            "any_limb_clipped": 0,
            "hands_visible": 0,
            "feet_visible": 0,
            "head_to_frame_ratio": 0.0,
            "main_visibility_mean": 0.0,
            "any_key_low_visibility": 0,
        }

    # Use the first (most prominent) person
    lms = result.pose_landmarks[0]
    # MediaPipe landmark indices:
    # 0=nose 11,12=shoulders 13,14=elbows 15,16=wrists
    # 17,18=pinky 19,20=index 21,22=thumb
    # 23,24=hips 25,26=knees 27,28=ankles 29,30=heels 31,32=foot_index

    def lm(idx):
        if idx >= len(lms):
            return None
        p = lms[idx]
        return p  # has x, y (normalized 0-1), z, visibility, presence

    def vis(idx):
        p = lm(idx)
        if p is None:
            return 0.0
        return float(getattr(p, "visibility", 0) or 0)

    def xy(idx):
        p = lm(idx)
        if p is None:
            return (0.5, 0.5)
        return (float(p.x), float(p.y))

    border = 0.03  # within 3% of edge = clipped

    def is_clipped(idx):
        """Landmark near/beyond frame edge, while the joint above is inside."""
        p = lm(idx)
        if p is None:
            return False
        x, y = float(p.x), float(p.y)
        return x < border or x > 1 - border or y < border or y > 1 - border

    # Limb clipping: wrists, ankles, feet
    limb_indices = [15, 16, 27, 28, 31, 32]
    any_limb_clipped = int(any(is_clipped(i) for i in limb_indices if vis(i) > 0.3))

    # Hands visible: wrists with decent visibility
    hands_visible = int(vis(15) > 0.5 or vis(16) > 0.5)

    # Feet visible: ankles or foot index visible
    feet_visible = int(vis(27) > 0.5 or vis(28) > 0.5 or vis(31) > 0.5 or vis(32) > 0.5)

    # Head to frame ratio: use nose-to-shoulder distance vs frame height
    nose_y = xy(0)[1]
    left_shoulder_y = xy(11)[1]
    right_shoulder_y = xy(12)[1]
    shoulder_y = (left_shoulder_y + right_shoulder_y) / 2
    head_height_norm = abs(shoulder_y - nose_y)
    head_to_frame = head_height_norm  # fraction of frame height

    # Mean visibility of key landmarks
    key_landmarks = [0, 11, 12, 13, 14, 15, 16, 23, 24]
    visibilities = [vis(i) for i in key_landmarks]
    mean_vis = sum(visibilities) / len(visibilities)

    any_key_low = int(any(v < 0.3 for v in visibilities[:6]))  # upper body

    return {
        "pose_error": "",
        "person_present": 1,
        "num_persons": n,
        "any_limb_clipped": any_limb_clipped,
        "hands_visible": hands_visible,
        "feet_visible": feet_visible,
        "head_to_frame_ratio": round(head_to_frame, 4),
        "main_visibility_mean": round(mean_vis, 4),
        "any_key_low_visibility": any_key_low,
    }


# ---------------------------------------------------------------------------
# Step 3: analysis helpers
# ---------------------------------------------------------------------------
def safe_float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def measure(base, model):
    from mediapipe.tasks import python as mp_tasks
    from mediapipe.tasks.python.vision import PoseLandmarker, PoseLandmarkerOptions, RunningMode

    print("Building photo table...")
    photo_table = build_photo_table(base)
    print(f"Total verdicts in table: {len(photo_table)}")

    # Count path availability
    n_found = sum(1 for r in photo_table if r["path"] and os.path.exists(r["path"]))
    print(f"Photos found on disk: {n_found}/{len(photo_table)}")

    # Init pose detector
    base_options = mp_tasks.BaseOptions(model_asset_path=str(model))
    options = PoseLandmarkerOptions(
        base_options=base_options,
        running_mode=RunningMode.IMAGE,
        num_poses=4,
        min_pose_detection_confidence=0.4,
        min_pose_presence_confidence=0.4,
        min_tracking_confidence=0.4,
    )
    detector = PoseLandmarker.create_from_options(options)
    print("Pose detector loaded.")

    results = []
    n_skipped = 0
    for r in photo_table:
        path = r["path"]
        if not path or not os.path.exists(path):
            pose = {"pose_error": "not_found", "person_present": 0, "num_persons": 0}
            n_skipped += 1
        else:
            try:
                pose = run_pose(path, detector)
                if pose.get("pose_error"):
                    n_skipped += 1
            except Exception as e:
                pose = {"pose_error": str(e)[:80], "person_present": 0, "num_persons": 0}
                n_skipped += 1

        results.append({**r, **pose})
    detector.close()
    if n_skipped:
        raise ValueError(f"Missing or unreadable frames: {n_skipped}")
    return results


def held_out(rows):
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import roc_auc_score
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    existing = [
        "laplacian_global",
        "face_max_blink",
        "face_min_ear",
        "rubric_subject_stars",
        "rubric_technical_stars",
    ]
    pose = [
        "any_limb_clipped",
        "hands_visible",
        "feet_visible",
        "head_to_frame_ratio",
        "main_visibility_mean",
        "any_key_low_visibility",
    ]
    people = [r for r in rows if r["sheet"] != "landscape" and str(r["person_present"]) == "1"]
    print("total", len(rows), "detected outside landscape", len(people))
    for shoot in sorted({r["sheet"] for r in people}):
        train = [r for r in people if r["sheet"] != shoot]
        test = [r for r in people if r["sheet"] == shoot]
        y = [r["verdict"] == "cull" for r in test]
        if sum(y) < 4 or all(y):
            print(shoot, "insufficient classes", sum(y))
            continue
        scores = []
        for features in (existing, existing + pose, pose):

            def matrix(data, cols=features):
                return [[safe_float(r.get(k)) or 0 for k in cols] for r in data]

            model = make_pipeline(StandardScaler(), LogisticRegression(max_iter=1000))
            model.fit(matrix(train), [r["verdict"] == "cull" for r in train])
            scores.append(
                round(float(roc_auc_score(y, model.predict_proba(matrix(test))[:, 1])), 3)
            )
        print(shoot, len(y), sum(y), "baseline, combined, pose", scores)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--base", type=Path)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--measurements", type=Path)
    args = parser.parse_args()
    if args.measurements:
        with args.measurements.open() as stream:
            held_out(list(csv.DictReader(stream)))
    elif args.base and args.model:
        held_out(measure(args.base, args.model))
    else:
        parser.error("pass --base and --model or --measurements")
