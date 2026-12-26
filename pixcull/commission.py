"""Strict, project-scoped delivery checks shared by review and audit."""

from __future__ import annotations

import json
import re

from pixcull import assets, review

EMPTY = {"scope": "keep", "minimum": 0, "required": [], "forbidden": [], "requirements": []}


def validate(doc, inventory):
    if not isinstance(doc, dict) or doc.keys() != EMPTY.keys():
        raise ValueError("Use the complete personal commission template")
    if doc["scope"] not in ("keep", "client", "union"):
        raise ValueError("Invalid commission scope")
    if type(doc["minimum"]) is not int or doc["minimum"] < 0:
        raise ValueError("Expected nonnegative minimum")
    ids = {r["photo_id"] for r in inventory.values()}
    for field in ("required", "forbidden"):
        values = doc[field]
        if not isinstance(values, list) or not all(isinstance(i, str) and i in ids for i in values):
            raise ValueError(f"Invalid project photo IDs in {field}")
        if len(values) != len(set(values)):
            raise ValueError("Duplicate photo ID")
    if set(doc["required"]) & set(doc["forbidden"]):
        raise ValueError("A required photo cannot be forbidden")
    if not isinstance(doc["requirements"], list):
        raise ValueError("Expected a list of requirements")
    seen = set()
    confirmed = set()
    for req in doc["requirements"]:
        if not isinstance(req, dict) or set(req) not in (
            {"moment", "minimum"},
            {"moment", "minimum", "waiver"},
            {"moment", "minimum", "confirmed"},
        ):
            raise ValueError("Each requirement needs a moment, minimum and optional waiver")
        moment = req["moment"]
        if (
            not isinstance(moment, str)
            or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", moment)
            or moment in seen
            or moment in {"unknown", "nan", "none", "total"}
        ):
            raise ValueError("Invalid or duplicate moment")
        seen.add(moment)
        manual = req.get("confirmed", [])
        if not isinstance(manual, list):
            raise ValueError("Expected a list of confirmed photo IDs")
        for photo_id in manual:
            if (
                not isinstance(photo_id, str)
                or photo_id not in ids
                or photo_id in confirmed
                or photo_id in doc["forbidden"]
            ):
                raise ValueError("Invalid confirmed photo ID")
            confirmed.add(photo_id)
        if type(req["minimum"]) is not int or req["minimum"] < 1:
            raise ValueError("Expected positive moment count")
        if "waiver" in req and (not isinstance(req["waiver"], str) or not req["waiver"].strip()):
            raise ValueError("Explicit waiver reason required")
    return doc


def _validate_logs(root):
    # A dropped last line could silently reactivate a withdrawn pick or a rejection.
    for file in ("annotations.jsonl", "client_picks.jsonl"):
        path = root / file
        if not path.exists():
            continue
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                if not line.strip():
                    continue
                item = json.loads(line, object_pairs_hook=assets.unique_dict)
                if (
                    not isinstance(item, dict)
                    or not isinstance(item.get("filename"), str)
                    or not item["filename"].strip()
                    or file == "client_picks.jsonl"
                    and type(item.get("picked")) is not bool
                ):
                    raise ValueError(f"Malformed {file}")


def inspect(root, inventory, paths, doc, **options):
    validate(doc, inventory)
    _validate_logs(root)
    report = review.review(root, paths, assets=inventory, scope=doc["scope"], **options)
    errors = set(report["blockers"])
    if report["orphan_reviews"]:
        errors.add("unbound_decision")
    required, forbidden = set(doc["required"]), set(doc["forbidden"])
    banned_content = {r["sha256"] for r in inventory.values() if r["photo_id"] in forbidden}
    confirmed = {p: req["moment"] for req in doc["requirements"] for p in req.get("confirmed", [])}
    chosen = []
    for row in report["rows"]:
        if row["photo_id"] in confirmed:
            row["confirmed_moment"] = confirmed[row["photo_id"]]
        if row["selected"]:
            chosen.append(row)
            if row["sha256"] in banned_content:
                errors.add("forbidden")
                row["issues"].append("forbidden")
        elif row["client"] or row["photo_id"] in required:
            errors.add("required_missing")
            row["issues"].append("required_missing")
    if len(report["rows"]) != len(inventory):
        errors.add("inventory_changed")
    # Duplicate copies cannot manufacture additional coverage.
    total = len({r.get("sha256") for r in chosen if r.get("sha256")})
    checks = [
        {
            "id": "total",
            "count": total,
            "minimum": doc["minimum"],
            "status": "fulfilled" if total >= doc["minimum"] else "missing",
        }
    ]
    unknown = {"", "none", "nan", "unknown", "n/a"}
    for req in doc["requirements"]:
        moment = req["moment"]
        matches = [r for r in chosen if r.get("confirmed_moment", r["wedding_moment"]) == moment]
        count = len({r["sha256"] for r in matches if r.get("sha256")})
        if "waiver" in req:
            status = "waived"
        elif count >= req["minimum"]:
            status = "fulfilled"
        elif not chosen or any(
            r.get("confirmed_moment", r["wedding_moment"]).lower() in unknown for r in chosen
        ):
            status = "unmeasured"
        else:
            status = "missing"
        checks.append(
            {
                "id": moment,
                "minimum": req["minimum"],
                "count": count,
                "status": status,
                "waiver": req.get("waiver"),
                "evidence": [r["photo_id"] for r in matches],
                "confirmed": [r["photo_id"] for r in matches if "confirmed_moment" in r],
            }
        )
    for check in checks:
        if check["status"] in {"missing", "unmeasured"}:
            errors.add(f"{check['status']}:{check['id']}")
    report["commission"] = {"checks": checks}
    report["blockers"] = sorted(errors)
    for issue in ("forbidden", "required_missing"):
        if issue in errors:
            report["counts"][issue] = sum(issue in r["issues"] for r in report["rows"])
    return report
