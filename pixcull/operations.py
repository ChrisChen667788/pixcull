"""Local command bus. Only host-issued plans can create a project revision."""

from __future__ import annotations

import hashlib
import json
import time
import uuid

from pixcull import assets, commission, review

TTL = 900


def _encode(obj):
    return json.dumps(
        obj, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )


def _digest(obj):
    return hashlib.sha256(_encode(obj).encode()).hexdigest()


def _current(db):
    row = db.execute("SELECT * FROM revisions ORDER BY revision DESC LIMIT 1").fetchone()
    if row is None:
        return 0, None, None
    return row["revision"], json.loads(row["document"]), row


def _load(db, operation_id):
    row = db.execute("SELECT * FROM operations WHERE id=?", (operation_id,)).fetchone()
    if not row:
        raise ValueError("Unknown operation in this project")
    plan = json.loads(row["plan"])
    if _digest(plan) != row["digest"] or plan["id"] != operation_id:
        raise ValueError("Invalid operation digest")
    return row, plan


def _snapshot(root, inventory, report):
    # Moving the folder and changing CSV order must not invalidate an identical selection.
    fields = (
        "photo_id",
        "sha256",
        "decision",
        "original",
        "client",
        "selected",
        "wedding_moment",
        "output_name",
    )
    rows = [{k: r.get(k) for k in fields} for r in report["rows"]]
    logs = {
        n: review.digest(root / n)
        for n in ("annotations.jsonl", "client_picks.jsonl")
        if (root / n).is_file()
    }
    return _digest([inventory, sorted(rows, key=lambda r: r["photo_id"]), logs])


def _preview(root, inventory, paths, doc):
    report = commission.inspect(root, inventory, paths, doc or commission.EMPTY)
    return {
        "snapshot": _snapshot(root, inventory, report),
        "selected": sorted(r["photo_id"] for r in report["rows"] if r["selected"]),
        "checks": report["commission"]["checks"],
        "blockers": report["blockers"],
    }


def preview(root, document=None, *, undo=None, destination=None, source_root=None):
    """A new proposal supersedes earlier approvals until explicitly reviewed."""
    if (document is None) == (undo is None):
        raise ValueError("Choose one operation")
    root = root.resolve()
    with assets.connect(root, write=True) as db:
        project, inventory, paths = assets.read(db, root, source_root)
        revision, before, last = _current(db)
        if undo:
            if not last or last["operation_id"] != undo or destination:
                raise ValueError("Undo applies to the current revision only, without export")
            _, prior = _load(db, undo)
            document = prior["before"]
        else:
            commission.validate(document, inventory)
        directory = None
        if destination is not None:
            if destination.is_symlink() or destination.exists() or not destination.parent.is_dir():
                raise ValueError("Choose a new destination under an existing folder")
            directory = str(destination.resolve())
        now = time.time()
        plan = dict(
            id=uuid.uuid4().hex,
            kind="undo" if undo else "replace_commission",
            project=project,
            base=revision,
            before=before,
            after=document,
            changed=sorted(
                k for k in commission.EMPTY if (before or {}).get(k) != (document or {}).get(k)
            ),
            undo=undo,
            created=now,
            expires=now + TTL,
            destination=directory,
            **_preview(root, inventory, paths, document),
        )
        digest = _digest(plan)
        db.execute("UPDATE operations SET status='superseded' WHERE status='pending'")
        db.execute(
            "INSERT INTO operations VALUES (?,?,?,'pending',NULL)",
            (plan["id"], _encode(plan), digest),
        )
        return dict(plan, digest=digest)


def approve(root, operation_id, actor, *, source_root=None):
    if not actor or not actor.strip():
        raise ValueError("Explicit approval requires --actor")
    root = root.resolve()
    with assets.connect(root, write=True) as db:
        row, plan = _load(db, operation_id)
        if row["status"] == "applied":
            return json.loads(row["result"])
        revision, before, _ = _current(db)
        if row["status"] != "pending" or revision != plan["base"] or before != plan["before"]:
            raise ValueError("Operation superseded")
        project, inventory, paths = assets.read(db, root, source_root)
        if project != plan["project"]:
            raise ValueError("Wrong project")
        current = _preview(root, inventory, paths, plan["after"])
        if any(plan[key] != value for key, value in current.items()):
            raise ValueError("Selection changed. Preview again.")
        now = time.time()
        if not plan["created"] <= now < plan["expires"]:
            raise ValueError("Approval expired. Preview again.")
        result = {
            "id": operation_id,
            "project": project,
            "revision": revision + 1,
            "actor": actor.strip(),
            "approved_at": now,
            "digest": row["digest"],
            "blockers": current["blockers"],
        }
        db.execute(
            "INSERT INTO revisions VALUES (?,?,?,?,?,?)",
            (
                revision + 1,
                operation_id,
                _encode(plan["after"]),
                plan["snapshot"],
                actor.strip(),
                now,
            ),
        )
        db.execute(
            "UPDATE operations SET status='applied', result=? WHERE id=?",
            (_encode(result), operation_id),
        )
        return result


def history(root):
    with assets.connect(root) as db:
        return [
            {
                "plan": json.loads(row["plan"]),
                "status": row["status"],
                "digest": row["digest"],
                "result": json.loads(row["result"]) if row["result"] else None,
            }
            for row in db.execute("SELECT * FROM operations ORDER BY rowid")
        ]


def _check(db, root, source_root, scope, **options):
    revision, doc, last = _current(db)
    if doc is None:
        raise ValueError("No approved commission. Preview and approve one first.")
    if scope is not None and scope != doc["scope"]:
        raise ValueError("Scope differs from approved commission")
    project, inventory, paths = assets.read(db, root, source_root)
    row, plan = _load(db, last["operation_id"])
    if (
        plan["after"] != doc
        or plan["project"] != project
        or plan["snapshot"] != last["snapshot"]
        or plan["base"] + 1 != revision
        or row["status"] != "applied"
    ):
        raise ValueError("Inconsistent approval")
    report = commission.inspect(root, inventory, paths, doc, **options)
    report["commission"].update(
        project=project,
        revision=revision,
        actor=last["actor"],
        operation_id=last["operation_id"],
        digest=row["digest"],
    )
    if db.execute("SELECT 1 FROM operations WHERE status='pending'").fetchone():
        report["blockers"].append("commission_pending")
    if _snapshot(root, inventory, report) != last["snapshot"]:
        report["blockers"].append("approval_stale")
    report["blockers"].sort()
    return report, paths, plan


def check(root, *, source_root=None, scope=None, **options):
    with assets.connect(root) as db:
        return _check(db, root.resolve(), source_root, scope, **options)[0]


def _control_files(root):
    files = [
        root / name
        for name in ("annotations.jsonl", "client_picks.jsonl", "scores.csv", "manifest.json")
    ]
    files.extend((root / "annotation").glob("*.json"))
    return {file: review.digest(file) for file in files if file.is_file()}


def deliver(root, report, destination, *, source_root=None):
    """Recheck under the project lock, publish once, and record original-copy variants."""
    root = root.resolve()
    if destination.is_symlink() or report.get("filtered") or report["blockers"]:
        raise ValueError("Invalid delivery request")
    destination = destination.resolve()
    with assets.connect(root, write=True) as db:
        control = _control_files(root)
        fresh, paths, plan = _check(db, root, source_root, report["scope"], naming=report["naming"])
        if (
            fresh["blockers"]
            or fresh["commission"] != report["commission"]
            or str(destination) != plan["destination"]
        ):
            raise ValueError("Delivery requires a current approval for this exact destination")
        selected = [r for r in fresh["rows"] if r["selected"]]
        saved = db.execute(
            "SELECT COUNT(*) FROM variants WHERE operation_id=?", (plan["id"],)
        ).fetchone()[0]
        if saved:
            if (
                saved != len(selected)
                or not destination.is_dir()
                or {f.name for f in destination.iterdir()} != {r["output_name"] for r in selected}
                or any(
                    (destination / r["output_name"]).is_symlink()
                    or review.digest(destination / r["output_name"]) != r["sha256"]
                    for r in selected
                )
            ):
                raise ValueError("Delivered output changed")
            return
        if not plan["created"] <= time.time() < plan["expires"]:
            raise ValueError("Delivery approval expired")
        db.executemany(
            "INSERT INTO variants VALUES (?,?,'original_copy',?,?)",
            [
                (r["photo_id"], plan["id"], str(destination / r["output_name"]), r["sha256"])
                for r in selected
            ],
        )

        def ensure_current():
            if control != _control_files(root):
                raise ValueError("Project changed during delivery")
            if time.time() >= plan["expires"]:
                raise ValueError("Delivery approval expired")

        review.deliver(fresh, paths, destination, before_publish=ensure_current)
