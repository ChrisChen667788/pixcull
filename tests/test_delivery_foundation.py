"""Deterministic decision fixtures. No customer photos or classifier claims."""

import csv
import json
from pathlib import Path

import pytest
from PIL import Image
from typer.testing import CliRunner

from pixcull import client_picks, review
from pixcull.cli import app
from pixcull.pipeline.face_clustering import cluster_faces_across_rows
from pixcull.report.cli_audit import _emit_delivery_gate
from pixcull.scoring.target_count import plan
from pixcull.scoring.wedding_moments import MANDATORY_CHINESE, coverage_audit


def scores(root, rows):
    file = root / "scores.csv"
    with file.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return file


@pytest.fixture
def wedding(tmp_path):
    rows = []
    for i, key in enumerate(MANDATORY_CHINESE + ["ring_exchange"]):
        file = tmp_path / (key + str(i) + ".jpg")
        Image.new("RGB", (32, 32), (35 * i, 100, 30)).save(file)
        tea = key == "tea_ceremony"
        rows.append(
            {
                "filename": file.name,
                "path": str(file),
                "scene": "wedding",
                "wedding_moment": key,
                "score_final": 0.52 if tea else 0.96 - 0.02 * i,
                "decision": "cull" if tea else "keep",
            }
        )
    scores(tmp_path, rows)
    return tmp_path, rows, next(r["filename"] for r in rows if r["decision"] == "cull")


def test_legacy_threshold_and_lost_cluster_fields(wedding):
    root, rows, tea = wedding
    selected = plan(rows, 6)["keep"]
    kept = [r for r in rows if r["filename"] in selected]
    result = coverage_audit(kept, mandatory_keys=MANDATORY_CHINESE)
    assert len(kept) == 6 and result.missing_mandatory == ["tea_ceremony"]
    assert result.coverage_pct == 83.3
    assert "| 婚礼覆盖 | 🟢 PASS" in _emit_delivery_gate(
        scores(root, kept), root, None, "chinese", None
    )
    grouped = cluster_faces_across_rows(
        [dict(r, face_embeddings=[[1.0] + [0.0] * 511]) for r in rows]
    )
    assert all(r["face_clusters"] == [0] and "face_embeddings" not in r for r in grouped)
    assert "| 人脸库 | ⚪ N/A" in _emit_delivery_gate(
        scores(root, grouped), root, None, "chinese", None
    )


def test_legacy_pick_withdrawal_and_manual_decision(wedding):
    root, rows, tea = wedding
    paths = {r["filename"]: Path(r["path"]) for r in rows}

    def check(scope):
        report = review.review(root, paths, scope=scope)
        return report["selected"], report["blockers"]

    client_picks.record(root, [tea], source="test")
    assert check("keep") == (6, [])
    assert check("union") == (7, ["client_conflict"])
    assert check("client") == (1, ["client_conflict"])
    note = root / "annotations.jsonl"
    note.write_text(json.dumps({"filename": tea, "overall_label": "keep"}) + "\n")
    assert check("union") == (7, [])
    client_picks.record(root, [tea], picked=False, source="test")
    assert check("client") == (0, ["empty_selection"])
    note.write_text("")
    assert check("keep") == (6, [])


def cli(root, *args, code=0):
    result = CliRunner().invoke(app, ["review", str(root), *map(str, args)])
    assert result.exit_code == code, (result.output, result.exception)
    return json.loads(result.output) if code in (0, 3) else result.output


def checklist(**changes):
    from pixcull.commission import EMPTY

    return dict(
        EMPTY,
        **{
            "minimum": 6,
            "requirements": [{"moment": key, "minimum": 1} for key in MANDATORY_CHINESE],
            **changes,
        },
    )


def apply(root, doc, *args):
    file = root / "request.json"
    file.write_text(json.dumps(doc))
    preview = cli(root, "--plan-commission", file, *args)
    result = cli(root, "--approve", preview["id"], "--actor", "photographer")
    assert result["digest"] == preview["digest"]
    return result


def test_same_delivery_rules_in_both_commands(wedding, monkeypatch, capsys):
    import sys

    from pixcull.report.cli_audit import main

    root, rows, tea = wedding
    cli(root, "--init-project")
    result = apply(root, checklist())
    assert result["blockers"] == ["missing:tea_ceremony"]
    report = cli(root, "--commission", code=3)
    assert report["blockers"] == result["blockers"]
    assert "tea_ceremony" in review.as_html(report)
    monkeypatch.setattr(
        sys, "argv", ["audit", "--scores-csv", str(root / "scores.csv"), "--commission"]
    )
    with pytest.raises(SystemExit) as ex:
        main()
    assert ex.value.code == 3
    output = capsys.readouterr().out
    assert "| tea_ceremony | 🔴 FAIL | missing 0/1" in output
    assert "Overall: 🔴 **FAIL**" in output
    client_picks.record(root, [tea], source="test")
    assert {"approval_stale", "required_missing"} <= set(
        cli(root, "--commission", code=3)["blockers"]
    )
    (root / "annotations.jsonl").write_text(json.dumps({"filename": tea, "decision": "keep"}))
    assert cli(root, "--commission", code=3)["blockers"] == ["approval_stale"]
    apply(root, checklist())
    assert cli(root, "--commission")["blockers"] == []
    main()
    assert "| tea_ceremony | 🟢 PASS | fulfilled 1/1" in capsys.readouterr().out
    cli(root, "--commission", "--scope", "client", code=1)


def test_project_identity_reimport_and_relocation(tmp_path):
    from pixcull.assets import initialize
    from pixcull.operations import approve, check, deliver, preview

    root = tmp_path / "session"
    root.mkdir()
    rows = []
    for i, name in enumerate(["A/shot.jpg", "B/shot.jpg", "shot.cr3", "copy.jpg"]):
        path = root / "input" / name if "/" in name else root / "input" / "A" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(bytes([i % 3 + 1]))
        rows.append({"filename": name, "path": str(path), "decision": "cull" if i < 2 else "keep"})
    scores(root, rows)
    notes = root / "annotations.jsonl"
    notes.write_text(json.dumps({"filename": "A/shot.jpg", "overall_label": "keep"}))
    first = initialize(root)
    photos = first["photos"]
    assert len({p["photo_id"] for p in photos}) == 4
    assert photos[0]["family"] == photos[2]["family"] != photos[1]["family"]
    assert photos[0]["sha256"] == photos[3]["sha256"]
    assert initialize(root) == first
    root = root.rename(tmp_path / "moved")
    scores(root, rows[::-1])
    assert initialize(root)["photos"] == photos[::-1]
    destination = tmp_path / "send"
    op = preview(root, checklist(minimum=2, requirements=[]), destination=destination)
    approve(root, op["id"], "studio")
    report = check(root)
    assert [r["name"] for r in report["rows"] if not r["selected"]] == ["B/shot.jpg"]
    assert not report["blockers"]
    deliver(root, report, destination)
    deliver(root, report, destination)
    assert len(list(destination.iterdir())) == 3
    (root / "input" / "A" / "shot.jpg").write_bytes(b"changed")
    with pytest.raises(ValueError, match="Source changed"):
        initialize(root)


def test_reject_ambiguous_or_divergent_sources(wedding):
    from pixcull.assets import initialize

    root, rows, tea = wedding
    scores(root, rows + [rows[0]])
    with pytest.raises(ValueError, match="Ambiguous"):
        initialize(root)
    assert not (root / ".pixcull-project.sqlite3").exists()
    scores(root, rows)
    (root / "manifest.json").write_text(json.dumps({tea: str(root / "other" / tea)}))
    with pytest.raises(ValueError, match="Conflicting"):
        initialize(root)


def test_waiver_prohibition_minimum_and_unmeasured(wedding):
    root, rows, tea = wedding
    ids = {p["name"]: p["photo_id"] for p in cli(root, "--init-project")["photos"]}
    scores(root, [dict(r, wedding_moment="") for r in rows])
    doc = checklist(required=[ids[tea]], forbidden=[ids[rows[0]["filename"]]], minimum=7)
    doc["requirements"][0]["waiver"] = "client review"
    apply(root, doc)
    report = cli(root, "--commission", code=3)
    assert {"forbidden", "required_missing", "missing:total", "unmeasured:tea_ceremony"} <= set(
        report["blockers"]
    )
    checks = {item["id"]: item for item in report["commission"]["checks"]}
    assert checks["hair_combing"]["status"] == "waived"
    assert checks["tea_ceremony"]["status"] == "unmeasured"


def test_retries_supersession_expiry_and_undo(wedding, monkeypatch):
    from pixcull import assets
    from pixcull import operations as ops

    root, rows, tea = wedding
    assets.initialize(root)
    other = root / "other"
    other.mkdir()
    scores(other, rows)
    assets.initialize(other)
    first = ops.preview(root, checklist())
    with pytest.raises(ValueError, match="Unknown operation"):
        ops.approve(other, first["id"], "A")
    done = ops.approve(root, first["id"], "A")
    assert done == ops.approve(root, first["id"], "B")
    stale = ops.preview(root, checklist(minimum=1))
    assert "commission_pending" in ops.check(root)["blockers"]
    next_op = ops.preview(root, checklist(requirements=[]))
    assert next_op["changed"] == ["requirements"]
    with pytest.raises(ValueError, match="superseded"):
        ops.approve(root, stale["id"], "A")
    assert ops.approve(root, next_op["id"], "B")["revision"] == 2
    assert not ops.check(root)["blockers"]
    undo = ops.preview(root, undo=next_op["id"])
    assert ops.approve(root, undo["id"], "A")["revision"] == 3
    assert "missing:tea_ceremony" in ops.check(root)["blockers"]
    assert len(cli(root, "--history")) == 4
    pending = ops.preview(root, checklist())
    client_picks.record(root, [tea], source="test")
    with pytest.raises(ValueError, match="Selection changed"):
        ops.approve(root, pending["id"], "A")
    late = ops.preview(root, checklist())
    monkeypatch.setattr(ops.time, "time", lambda: late["expires"])
    with pytest.raises(ValueError, match="expired"):
        ops.approve(root, late["id"], "A")


def test_verified_export_is_bound_to_operation(wedding):
    root, rows, tea = wedding
    cli(root, "--init-project")
    dest = root / "sent"
    apply(root, checklist(requirements=[]), "--destination", dest)
    cli(root, "--deliver", dest, code=1)
    cli(root, "--commission", "--deliver", root / "elsewhere", code=1)
    assert not dest.exists()
    for _ in range(2):
        assert cli(root, "--commission", "--deliver", dest)["selected"] == 6
    assert len(list(dest.iterdir())) == 6 and not (dest / tea).exists()
    next(dest.iterdir()).write_bytes(b"unexpected")
    assert "changed" in cli(root, "--commission", "--deliver", dest, code=1)


@pytest.mark.parametrize(
    ("sample", "state"),
    [
        ({}, "unavailable"),
        ({"face_embeddings": []}, "empty"),
        ({"face_embeddings": [[0.0, 0.0]]}, "unavailable"),
        ({"face_embeddings": [[1.0], [1.0, 0.0]]}, "unavailable"),
        ({"face_embeddings": [[float("nan"), 0.0]]}, "unavailable"),
        ({"face_embeddings": [[1.0, 0.0]]}, "no_clusters"),
    ],
)
def test_face_quality_states(tmp_path, sample, state):
    from pixcull.pipeline import face_quality

    quality = {}
    rows = cluster_faces_across_rows([dict(sample, filename="example.jpg")], quality=quality)
    file = scores(tmp_path, rows)
    face_quality.save(file, quality)
    assert state == face_quality.read(file)["status"]
    assert f"| 人脸库 | ⚪ N/A | {state}" in _emit_delivery_gate(
        file, tmp_path, None, "chinese", None
    )


def test_one_cluster_persists_without_vectors_and_disabled_never_embeds(tmp_path, monkeypatch):
    from pixcull.pipeline import face_clustering, face_quality
    from pixcull.report.cli_audit import _emit_face_audit_section

    quality = {}
    rows = cluster_faces_across_rows(
        [{"filename": f"{i}.jpg", "face_embeddings": [[1.0, 0.0, 0.0]]} for i in range(7)],
        quality=quality,
    )
    file = scores(tmp_path, rows)
    face_quality.save(file, quality)
    assert face_quality.read(file) == {
        "status": "measured",
        "clusters": 1,
        "polluted": 0,
        "noise": 0,
    }
    assert set(json.loads((tmp_path / face_quality.FILE).read_text())) == {
        "schema",
        "scores_sha256",
        "clusters",
        "polluted",
        "noise",
        "status",
    }
    assert "embedding" not in file.read_text()
    assert "| 人脸库 | 🟢 PASS | 1 clusters" in _emit_delivery_gate(
        file, tmp_path, None, "chinese", None
    )
    assert "0 / 1 污染" in _emit_face_audit_section(tmp_path, None)
    file.write_text(file.read_text() + "\n")
    assert face_quality.read(file)["status"] == "unavailable"
    monkeypatch.setenv("PIXCULL_FACE_IDENTITY", "off")
    monkeypatch.setattr(
        face_clustering, "_get_insightface", lambda: pytest.fail("identity model loaded")
    )
    assert not len(face_clustering.embed_face_crops_for_image(None, [1], []))
    rows = cluster_faces_across_rows(
        [{"face_embeddings": [[1.0, 0.0, 0.0]], "face_bboxes": [1]}],
        quality=quality,
        output_dir=tmp_path,
        drop_embeddings=False,
    )
    assert rows == [{"face_clusters": []}]
    assert quality["status"] == "disabled"
    assert not (tmp_path / "face_centroids.npz").exists()
    assert "| 人脸库 | ⚪ N/A | disabled" in _emit_delivery_gate(
        file, tmp_path, None, "chinese", None
    )


def test_confirmed_frame_counts_only_when_selected(wedding):
    root, rows, tea = wedding
    scores(root, [dict(r, wedding_moment="") for r in rows])
    ids = {p["name"]: p["photo_id"] for p in cli(root, "--init-project")["photos"]}
    doc = checklist(
        requirements=[{"moment": "tea_ceremony", "minimum": 1, "confirmed": [ids[tea]]}]
    )
    apply(root, doc)
    assert "unmeasured:tea_ceremony" in cli(root, "--commission", code=3)["blockers"]
    (root / "annotations.jsonl").write_text(json.dumps({"filename": tea, "decision": "keep"}))
    apply(root, doc)
    check = cli(root, "--commission")["commission"]["checks"][1]
    assert check["status"] == "fulfilled" and check["confirmed"] == [ids[tea]]


def test_duplicate_banned_content_cannot_be_delivered(wedding):
    root, rows, tea = wedding
    (root / rows[0]["filename"]).write_bytes((root / tea).read_bytes())
    ids = {p["name"]: p["photo_id"] for p in cli(root, "--init-project")["photos"]}
    apply(root, checklist(requirements=[], forbidden=[ids[tea]]))
    assert cli(root, "--commission", code=3)["blockers"] == ["forbidden"]


def test_late_withdrawal_rolls_back_copies_and_variant_rows(wedding, monkeypatch):
    from pixcull import assets

    root, rows, tea = wedding
    first = rows[0]["filename"]
    client_picks.record(root, [first], source="test")
    cli(root, "--init-project")
    dest = root / "send"
    apply(root, checklist(requirements=[]), "--destination", dest)
    copy = review.shutil.copyfileobj

    def withdraw(src, dst):
        client_picks.record(root, [first], picked=False, source="test")
        copy(src, dst)

    monkeypatch.setattr(review.shutil, "copyfileobj", withdraw)
    assert "changed during delivery" in cli(root, "--commission", "--deliver", dest, code=1)
    assert not dest.exists()
    with assets.connect(root) as db:
        assert (
            db.execute("SELECT count(*) FROM variants WHERE kind='original_copy'").fetchone()[0]
            == 0
        )


def test_concurrent_approve_and_tamper_detection(wedding):
    from concurrent.futures import ThreadPoolExecutor

    from pixcull import assets, operations

    root, _, _ = wedding
    assets.initialize(root)
    op = operations.preview(root, checklist())
    with ThreadPoolExecutor(2) as executor:
        results = list(
            executor.map(lambda actor: operations.approve(root, op["id"], actor), ["A", "B"])
        )
    assert results[0] == results[1] and results[0]["revision"] == 1
    with assets.connect(root, write=True) as db:
        db.execute("UPDATE operations SET digest='invalid'")
    with pytest.raises(ValueError, match="digest"):
        operations.check(root)


def test_face_block_summary_matches_reference():
    import numpy as np

    from pixcull.pipeline.face_audit import cluster_precision_audit
    from pixcull.pipeline.face_quality import measure

    group = [[1.0, 0.0]] * 65 + [[-1.0, 0.0]]
    assert cluster_precision_audit(group).polluted
    assert measure(np.array(group), np.zeros(len(group), dtype=int))["polluted"] == 1


def test_blank_template_does_not_migrate_legacy_run(wedding):
    root, rows, tea = wedding
    template = Path(__file__).resolve().parents[1] / "docs" / "commission-personal.json"
    assert cli(root, "--commission-template") == json.loads(template.read_text())
    assert not (root / ".pixcull-project.sqlite3").exists()


def test_client_scope_approval_and_undo_first_revision(wedding):
    from pixcull import operations

    root, rows, tea = wedding
    client_picks.record(root, [rows[0]["filename"]], source="test")
    cli(root, "--init-project")
    first = apply(root, checklist(scope="client", minimum=1, requirements=[]))
    assert cli(root, "--commission")["selected"] == 1
    undo = cli(root, "--undo", first["id"])
    cli(root, "--approve", undo["id"], "--actor", "A")
    with pytest.raises(ValueError, match="No approved commission"):
        operations.check(root)


def test_separate_move_repeated_import_and_new_members(tmp_path):
    from pixcull import assets, operations

    root = tmp_path / "run"
    original = tmp_path / "cards"
    root.mkdir()
    original.mkdir()
    file = original / "frame.jpg"
    file.write_bytes(b"one")
    rows = [{"filename": file.name, "decision": "keep", "path": str(file)}]
    scores(root, rows)
    initial = assets.initialize(root)
    current = operations.preview(root, checklist(requirements=[], minimum=1))
    operations.approve(root, current["id"], "A")
    new = original.rename(tmp_path / "moved")
    assert assets.initialize(root, source_root=new) == initial
    assert not operations.check(root)["blockers"]
    extra = new / "next.jpg"
    extra.write_bytes(b"two")
    scores(root, rows + [{"filename": extra.name, "path": str(extra), "decision": "keep"}])
    with pytest.raises(ValueError, match="inventory"):
        operations.check(root)
    assert assets.initialize(root)["photos"][0] == initial["photos"][0]
    assert "approval_stale" in operations.check(root)["blockers"]


def test_ambiguous_legacy_annotation_leaves_no_registration(tmp_path):
    from pixcull import assets

    rows = []
    for camera in ("A", "B"):
        file = tmp_path / camera / "x.jpg"
        file.parent.mkdir()
        file.write_bytes(camera.encode())
        rows.append({"filename": camera + "/x.jpg", "decision": "keep", "path": str(file)})
    scores(tmp_path, rows)
    note = tmp_path / "annotations.jsonl"
    note.write_text(json.dumps({"filename": "x.jpg", "decision": "cull"}))
    with pytest.raises(ValueError, match="Unbound"):
        assets.initialize(tmp_path)
    assert not (tmp_path / assets.DB).exists()
    assert json.loads(note.read_text())["decision"] == "cull"
