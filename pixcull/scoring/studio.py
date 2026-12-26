"""Local, reversible workbench recommendations. Levels 0, 1, 2, 3 mean off to strong."""

from __future__ import annotations

import math

LEVELS = {
    "eyes": (0.92, 0.80, 0.62),
    "blur": (24.0, 40.0, 75.0),
    "over": (12.0, 5.0, 2.0),
    "under": (12.0, 5.0, 2.0),
}
SCENES = (
    "general",
    "portrait",
    "id",
    "event",
    "wedding",
    "family",
    "child",
    "school",
    "maternity",
    "private",
)
DEFAULT = {
    "scene": "general",
    "count": None,
    "front": False,
    "select": True,
    "ties": False,
    "mark": "star",
    "protect": True,
    "laugh": True,
    "group": 0,
    "sharp": True,
    **dict.fromkeys(LEVELS, 2),
}


def options(settings, total):
    if not isinstance(settings, dict) or settings.keys() != DEFAULT.keys():
        raise ValueError("设置字段不完整，请重置")
    if settings["scene"] not in SCENES or settings["mark"] not in ("star", "color", "flag", "none"):
        raise ValueError("未知场景或标记")
    for key, default in DEFAULT.items():
        value = settings[key]
        if key == "count":
            if value is not None and (type(value) is not int or not 1 <= value <= total):
                raise ValueError("精选数量须在 1 到项目总数之间")
        elif type(value) is not type(default):
            raise ValueError("参数类型错误")
    if any(not 0 <= settings[key] <= 3 for key in LEVELS) or not 0 <= settings["group"] <= 999:
        raise ValueError("检测强度或合照人数越界")
    return settings


def _risk(value, threshold, below=False):
    if type(value) not in (int, float) or not math.isfinite(value):
        return "unknown"
    return "risk" if (value < threshold if below else value >= threshold) else "clear"


def _combine(states):
    if not states:
        return "unknown"
    return next(s for s in ("risk", "unknown", "excepted", "clear", "off") if s in states)


def assess(metrics, settings, subject=None):
    """One status per frame and per person. Never call a missing measurement a pass."""
    people = metrics.get("people") or []
    group = settings["group"]
    report = {}
    persons = []
    for key in ("over", "under"):
        level = settings[key]
        report[key] = _risk(metrics.get(key), LEVELS[key][level - 1]) if level else "off"
    for i, person in enumerate(people):
        eyes, blur = settings["eyes"], settings["blur"]
        blink = _risk(person.get("blink"), LEVELS["eyes"][eyes - 1])
        if blink == "unknown":
            blink = _risk(person.get("ear"), (0.11, 0.15, 0.19)[eyes - 1], True)
        if not eyes:
            blink = "off"
        elif (group and len(people) > group) or (settings["laugh"] and person.get("laugh") is True):
            blink = "excepted"
        sharp = _risk(person.get("sharpness"), LEVELS["blur"][blur - 1], True) if blur else "off"
        persons.append({"person": i, "eyes": blink, "blur": sharp, **person})
    for key in ("eyes", "blur"):
        report[key] = _combine([p[key] for p in persons]) if settings[key] else "off"
    if metrics.get("people") == []:
        report["eyes"] = "no_face" if settings["eyes"] else "off"
        report["blur"] = "no_face" if settings["blur"] else "off"
    if settings["blur"] and settings["sharp"] and report["blur"] != "clear":
        if subject is not None and 0 <= subject < len(persons):
            if persons[subject]["blur"] == "clear":
                report["blur"] = "excepted"
        elif subject is None and any(p["blur"] == "clear" for p in persons):
            report["blur"] = "excepted"
    return {
        "checks": report,
        "persons": persons,
        "issues": [k for k, v in report.items() if v == "risk"],
    }


def measure(path, detector):
    import cv2
    import numpy as np

    from pixcull.detectors.exposure import ExposureDetector
    from pixcull.io.loader import load_image

    photo = load_image(path, max_side=1600)
    if photo is None:
        return {"error": "无法解码"}
    photo = photo.convert("RGB")
    exposure = ExposureDetector().analyze(photo).metrics
    gray = cv2.cvtColor(np.asarray(photo), cv2.COLOR_RGB2GRAY)
    metrics = {
        "over": exposure["highlight_clip_pct"],
        "under": exposure["shadow_clip_pct"],
        "detail": float(cv2.Laplacian(gray, cv2.CV_64F).var()),
        "people": None,
    }
    try:
        result = detector.analyze(photo)
        if "face_count" in result.metrics:
            metrics["people"] = result.extras.get("quality_faces", [])
    except (ImportError, ValueError, RuntimeError, OSError, cv2.error):
        metrics["face_error"] = True
    return metrics


def rank(rows, settings):
    options(settings, len(rows))
    profile = (
        settings["scene"] if settings["scene"] in ("portrait", "wedding", "event") else "general"
    )
    order = []
    manual = []
    for i, r in enumerate(rows):
        metrics = r.get("metrics") or {}
        report = assess(metrics, settings, r.get("subject"))
        r.update(report)
        r["selected"] = False
        r["label"] = r.get("original") or ""
        if metrics.get("error") or not metrics:
            r["score"] = None
            if r.get("manual") == "keep":
                raise ValueError("锁定照片不可读，需先恢复原片")
            continue
        people = report["persons"]
        primary = r.get("subject")
        if primary is None and people:
            primary = max(range(len(people)), key=lambda j: people[j].get("area", 0))
        face = people[primary] if primary is not None and 0 <= primary < len(people) else {}
        detail = math.log1p(max(0, metrics.get("detail", 0)))
        penalties = {"eyes": 0.3, "blur": 0.28, "over": 0.14, "under": 0.14}
        cost = sum(penalties[k] for k in report["issues"])
        bonus = 0.12 if settings["front"] and face.get("frontal") else 0
        if profile == "portrait" and face.get("sharpness") is not None:
            detail = 0.45 * detail + 0.55 * math.log1p(face["sharpness"])
        elif profile == "wedding" and face.get("laugh"):
            bonus += 0.07
        elif profile == "event" and len(people) > 1 and report["eyes"] == "clear":
            bonus += 0.05
        r["score"] = round(max(0, 0.35 + min(0.45, detail / 18) + bonus - cost), 6)
        if r.get("manual") == "keep":
            manual.append(i)
        elif not r.get("manual"):
            order.append(i)
    order.sort(key=lambda i: -rows[i]["score"])
    count = settings["count"] or max(1, math.ceil(len(rows) * 0.3))
    if settings["select"] and settings["count"] is not None and count < len(manual):
        raise ValueError("人工保留已超过数量上限，请调高上限或解除锁定")
    if settings["count"] is None:
        count = max(count, len(manual))
    picks = order[: max(0, count - len(manual))] if settings["select"] else []
    if settings["ties"] and picks:
        cutoff = rows[picks[-1]]["score"]
        picks = [i for i in order if rows[i]["score"] >= cutoff]
    for i in manual + picks:
        r = rows[i]
        r["selected"] = True
        if not r.get("manual") and not (settings["protect"] and r["label"]):
            r["label"] = {"star": "★★★★★", "color": "Red", "flag": "⚑", "none": r["label"]}[
                settings["mark"]
            ]
    return {
        "profile": profile,
        "thresholds": {
            key: (v[settings[key] - 1] if settings[key] else None) for key, v in LEVELS.items()
        },
        "target": count,
        "selected": len(manual) + len(picks),
        "unreadable": sum(r["score"] is None for r in rows),
    }
