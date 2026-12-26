"""Aggregate run quality, without face vectors, boxes, names or individual IDs."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path

FILE = "face_quality.json"


def enabled():
    return os.environ.get("PIXCULL_FACE_IDENTITY", "on").strip().lower() in {
        "1",
        "true",
        "on",
        "yes",
    }


def summary(status, clusters=0, polluted=0, noise=0):
    return {"status": status, "clusters": clusters, "polluted": polluted, "noise": noise}


def measure(matrix, labels):
    """Same median-of-other-members test as face_audit, bounded scratch space."""
    import numpy as np

    from pixcull.pipeline.face_audit import CLUSTER_PAIR_OUTLIER_SIM

    clusters = np.unique(labels[labels >= 0])
    polluted = 0
    for label in clusters:
        group = matrix[labels == label].astype(np.float64)
        if len(group) < 2:
            continue
        norms = np.linalg.norm(group, axis=1, keepdims=True)
        group = np.divide(group, norms, out=np.zeros_like(group), where=norms > 1e-9)
        for start in range(0, len(group), 64):
            similarities = group[start : start + 64] @ group.T
            idx = np.arange(len(similarities))
            similarities[idx, start + idx] = np.nan
            if (np.nanmedian(similarities, axis=1) < CLUSTER_PAIR_OUTLIER_SIM).any():
                polluted += 1
                break
    return summary(
        "measured" if len(clusters) else "no_clusters",
        len(clusters),
        polluted,
        int((labels < 0).sum()),
    )


def _digest(file):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def save(scores, quality):
    document = dict(schema=1, scores_sha256=_digest(scores), **quality)
    with tempfile.NamedTemporaryFile(dir=scores.parent, delete=False) as stream:
        pending = Path(stream.name)
        try:
            stream.write(json.dumps(document, allow_nan=False).encode())
            stream.close()
            pending.replace(scores.parent / FILE)
        finally:
            pending.unlink(missing_ok=True)


def read(scores):
    if not enabled():
        return summary("disabled")
    file = scores.parent / FILE
    if scores.name != "scores.csv" or not file.exists():
        return None
    try:
        obj = json.loads(file.read_text(encoding="utf-8"))
        if (
            not isinstance(obj, dict)
            or obj.get("schema") != 1
            or obj.get("scores_sha256") != _digest(scores)
            or obj.get("status")
            not in ("disabled", "unavailable", "empty", "measured", "no_clusters")
            or any(
                type(obj.get(k)) is not int or obj[k] < 0 for k in ("clusters", "polluted", "noise")
            )
            or obj["polluted"] > obj["clusters"]
            or (obj["status"] == "measured") != bool(obj["clusters"])
        ):
            return summary("unavailable")
        return summary(obj["status"], obj["clusters"], obj["polluted"], obj["noise"])
    except (ValueError, OSError):
        return summary("unavailable")
