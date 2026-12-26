"""Opt-in local manifest for delivery. Never rewrite legacy scores or annotations."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import uuid
from contextlib import closing, contextmanager
from pathlib import Path, PurePosixPath

from pixcull import review

DB = ".pixcull-project.sqlite3"

_SCHEMA = (
    "CREATE TABLE project (id TEXT PRIMARY KEY, source_root TEXT NOT NULL)",
    """CREATE TABLE assets (
       photo_id TEXT PRIMARY KEY, name TEXT UNIQUE, relpath TEXT UNIQUE,
       camera TEXT, family TEXT, sha256 TEXT, output_name TEXT UNIQUE)""",
    """CREATE TABLE variants (
       photo_id TEXT REFERENCES assets, operation_id TEXT, kind TEXT, location TEXT,
       sha256 TEXT, PRIMARY KEY(photo_id, operation_id))""",
    """CREATE TABLE operations (
       id TEXT PRIMARY KEY, plan TEXT NOT NULL, digest TEXT NOT NULL,
       status TEXT NOT NULL, result TEXT)""",
    """CREATE TABLE revisions (
       revision INTEGER PRIMARY KEY, operation_id TEXT UNIQUE REFERENCES operations,
       document TEXT, snapshot TEXT NOT NULL, actor TEXT NOT NULL, approved_at REAL)""",
)


@contextmanager
def connect(root, *, create=False, write=False, staging=None):
    file = staging or root / DB
    if file.is_symlink():
        raise ValueError("Project database cannot be a symlink")
    if not create and not file.is_file():
        raise ValueError("Initialize this run with --init-project first")
    mode = "rwc" if create else "rw" if write else "ro"
    with closing(sqlite3.connect(file.absolute().as_uri() + "?mode=" + mode, uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        with db:
            db.execute("BEGIN IMMEDIATE" if write or create else "BEGIN")
            yield db


def unique_dict(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError(f"Duplicate key: {name}")
        result[name] = value
    return result


def _valid(name):
    if not name or name.strip() != name or ":" in name or any(ord(c) < 32 for c in name):
        raise ValueError("Invalid project filename")
    for part in name.split("/"):
        review.check_name(part)
    return name


def _sources(root):
    """Require agreement between the two authoritative legacy lookups."""
    file = root / "manifest.json"
    manifest = (
        json.loads(file.read_text(encoding="utf-8"), object_pairs_hook=unique_dict)
        if file.exists()
        else {}
    )
    if not isinstance(manifest, dict):
        raise ValueError("Invalid manifest")
    seen = set()
    for row, _ in review.read_scores(root):
        name = _valid(row["filename"])
        if review.key(name) in seen:
            raise ValueError("Ambiguous score filename")
        seen.add(review.key(name))
        paths = []
        for raw in [row.get("path"), manifest.get(name)]:
            if raw:
                if not isinstance(raw, str):
                    raise ValueError("Invalid manifest path")
                p = Path(raw)
                if not p.is_absolute():
                    p = root / p
                if (
                    p.is_symlink()
                    or ".." in p.parts
                    or p.parts[-len(name.split("/")) :] != PurePosixPath(name).parts
                ):
                    raise ValueError(f"Source mismatch: {name}")
                paths.append(p.parent.resolve() / p.name)
        if not paths:
            paths.append((root.parent / "input" / name).absolute())
        yield name, paths, row.get("camera_serial") or row.get("camera_id") or ""


def _bind(sources, base, existing):
    assets, paths = {}, {}
    seen_paths, outputs = set(), set()
    for name, candidates, camera in sources:
        old = existing.get(name)
        if old:
            rel = PurePosixPath(_valid(old["relpath"]))
        else:
            if len(set(candidates)) > 1:
                raise ValueError(f"Conflicting manifest: {name}")
            rel = PurePosixPath(candidates[0].relative_to(base).as_posix())
        if any(
            p.parts[-len(rel.parts) :] != rel.parts
            or (p.exists() and p.resolve() != (base / rel).resolve())
            for p in candidates
        ):
            raise ValueError(f"Conflicting source location: {name}")
        _valid(str(rel))
        path = base / rel
        if (
            path.is_symlink()
            or not path.is_file()
            or path.resolve() != path
            or review.key(str(rel)) in seen_paths
        ):
            raise ValueError(f"Missing, linked or ambiguous source: {name}")
        seen_paths.add(review.key(str(rel)))
        sha = review.digest(path)
        camera = camera or str(rel.parent)
        if old and (old["sha256"] != sha or old["camera"] != camera):
            raise ValueError(f"Source changed: {name}")
        photo_id = old["photo_id"] if old else uuid.uuid4().hex
        output = name if "/" not in name else f"{photo_id}-{path.name}"
        review.check_name(output)
        if review.key(output) in outputs:
            raise ValueError("Duplicate output name")
        outputs.add(review.key(output))
        assets[name] = {
            "photo_id": photo_id,
            "name": name,
            "relpath": str(rel),
            "camera": camera,
            "family": str(rel.with_suffix("")),
            "sha256": sha,
            "output_name": output,
        }
        paths[name] = path
    if not assets or existing.keys() - assets.keys():
        raise ValueError("Missing project photos. Do not rebind old decisions.")
    return assets, paths


def read(db, root, source_root=None, *, initialize=False):
    meta = db.execute("SELECT * FROM project").fetchone()
    current = {r["name"]: dict(r) for r in db.execute("SELECT * FROM assets")}
    sources = list(_sources(root))
    if source_root:
        base = source_root.resolve(strict=True)
    elif meta:
        base = (root / meta["source_root"]).resolve()
    else:
        if not sources:
            raise ValueError("Empty project")
        base = Path(os.path.commonpath([paths[0].parent for _, paths, _ in sources])).resolve()
    bound, paths = _bind(sources, base, current)
    if not initialize:
        if bound != current:
            raise ValueError("Project inventory changed. Review and run --init-project again.")
        if meta is None:
            raise ValueError("No initialized project")
        return meta["id"], bound, paths
    project = meta["id"] if meta else uuid.uuid4().hex
    if not meta:
        db.execute("INSERT INTO project VALUES (?, ?)", (project, os.path.relpath(base, root)))
    else:
        db.execute("UPDATE project SET source_root=?", (os.path.relpath(base, root),))
    for name in bound.keys() - current.keys():
        asset = bound[name]
        db.execute(
            """INSERT INTO assets VALUES
            (:photo_id,:name,:relpath,:camera,:family,:sha256,:output_name)""",
            asset,
        )
        db.execute(
            """INSERT INTO variants VALUES
            (:photo_id,'source','original',:relpath,:sha256)""",
            asset,
        )
    return project, bound, paths


@contextmanager
def _initialize_db(root):
    if (root / DB).exists():
        with connect(root, write=True) as db:
            yield db
        return
    # Do not opt a legacy run into strict delivery if registration fails.
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        pending = Path(tmp) / DB
        with connect(root, create=True, staging=pending) as db:
            yield db
        os.link(pending, root / DB)


def initialize(root, source_root=None):
    root = root.resolve()
    with _initialize_db(root) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone():
            for sql in _SCHEMA:
                db.execute(sql)
        project, assets, paths = read(db, root, source_root, initialize=True)
        report = review.review(root, paths, assets=assets)
        if report["orphan_reviews"] or report["missing_picks"]:
            raise ValueError("Unbound manual decisions or client picks. Resolve before import.")
        return {"project": project, "photos": list(assets.values())}
