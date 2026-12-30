import csv
import json

import pytest
from PIL import Image
from typer.testing import CliRunner

from pixcull import client_picks, review
from pixcull.cli import app
from pixcull.io.xmp import write_xmp


@pytest.fixture
def job(tmp_path):
    paths = {}
    with (tmp_path / "scores.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["filename", "path", "decision", "score_final", "scene", "flags", "cluster_id"])
        for i, name in enumerate(("first.jpg", "second.jpg", "=third.jpg", "fourth.jpg")):
            path = tmp_path / name
            paths[name] = path
            Image.new("RGB", (20, 20), "blue").save(path)
            writer.writerow(
                (
                    name,
                    path,
                    ("cull", "maybe", "keep", "cull")[i],
                    ("0.2", "0.55", "0.85", "nan")[i],
                    "people" if i else "",
                    "blink|tilt" if i == 1 else "",
                    i // 2,
                )
            )
    (tmp_path / "annotations.jsonl").write_text(
        '{"filename":"first.jpg","overall_label":"maybe"}\n'
        '{"filename":"first.jpg","overall_label":"keep"}\n'
        '{"filename":"=third.jpg","overall_label":"cull"}\n'
    )
    client_picks.record(tmp_path, ["fourth.jpg", "second.jpg"], source="test", note="private")
    client_picks.record(tmp_path, ["second.jpg"], source="test", picked=False)
    return tmp_path, paths


def test_worklist(job):
    root, paths = job
    report = review.review(root, paths, threshold=0.5, deep=True)
    rows = {r["name"]: r for r in report["rows"]}
    assert report["rows"][0]["name"] == "fourth.jpg"
    assert "client_conflict" in rows["fourth.jpg"]["issues"]
    assert rows["fourth.jpg"]["score"] is None
    assert "burst_empty" in rows["fourth.jpg"]["issues"]
    assert "rescued" in rows["first.jpg"]["issues"]
    assert "rejected" in rows["=third.jpg"]["issues"]
    assert not rows["second.jpg"]["client"]
    assert {"technical", "unreviewed", "borderline", "maybe"} <= set(rows["second.jpg"]["issues"])
    assert rows["first.jpg"]["scene"] == "unknown"
    assert report["selected"] == 1 and not report["blockers"]
    assert all(r["decode"] == "ok" for r in rows.values())
    assert "private" not in json.dumps(report)
    assert str(root) not in json.dumps(report)
    assert "'=third.jpg" in review.as_csv(rows.values())
    assert review.review(root, paths, scope="union")["selected"] == 2
    assert review.review(root, paths, scope="client")["blockers"] == ["client_conflict"]


def test_conflicts(job):
    root, paths = job
    photo = paths["first.jpg"]
    write_xmp(photo, 1, "Red", naming="darktable")
    assert "label_conflict" not in review.review(root, paths)["counts"]
    r = review.review(root, paths, naming="darktable", limit=1)
    assert r["counts"]["star_conflict"] == r["counts"]["label_conflict"] == 1
    assert r["total_bytes"] == photo.stat().st_size
    assert "over_budget" in r["blockers"]
    with (root / "annotations.jsonl").open("a") as f:
        f.write('{"filename":"second.jpg","overall_label":"keep"}\n')
        f.write('{"filename":"orphan.jpg","overall_label":"keep"}\n')
    client_picks.record(root, ["absent.jpg"], source="test")
    r = review.review(root, paths, hashes=True)
    assert r["counts"]["duplicate_content"] == r["counts"]["burst_multiple"] == 2
    assert r["missing_picks"] == ["absent.jpg"] and r["orphan_reviews"] == ["orphan.jpg"]
    assert "unknown_pick" in r["blockers"]


def test_invalid_and_missing_sources(job):
    root, paths = job
    paths["first.jpg"].write_bytes(b"bad")
    assert "decode_failed" in review.review(root, paths, deep=True)["blockers"]
    paths["first.jpg"].write_bytes(b"")
    assert "empty" in review.review(root, paths)["blockers"]
    paths["first.jpg"].unlink()
    assert "missing" in review.review(root, paths)["blockers"]


@pytest.mark.parametrize(
    "bad",
    [
        "filename\nx.jpg",
        "filename,decision\n../x,keep",
        "filename,decision\nx,invalid",
        "filename,decision\nx,keep,more",
    ],
)
def test_reject_bad_input(job, bad):
    root, paths = job
    (root / "scores.csv").write_text(bad)
    with pytest.raises(ValueError):
        review.review(root, paths)


@pytest.mark.parametrize(
    "a,b,reason",
    [
        ("A.jpg", "a.jpg", "name_collision"),
        ("é.jpg", "e\u0301.jpg", "name_collision"),
        ("a.jpg", "a.NEF", "sidecar_collision"),
    ],
)
def test_portability(job, a, b, reason):
    root, paths = job
    (root / "scores.csv").write_text(f"filename,decision\n{a},keep\n{b},keep\n")
    assert reason in review.review(root, paths)["blockers"]
    if reason == "sidecar_collision":
        assert reason not in review.review(root, paths, naming="darktable")["blockers"]


def test_failed_copy_is_clean(job):
    root, paths = job
    r = review.review(root, paths, hashes=True)
    paths["first.jpg"].write_bytes(b"changed")
    with pytest.raises(ValueError):
        review.deliver(r, paths, root / "new")
    assert not (root / "new").exists()


def test_real_cli_reports_and_delivery(job):
    root, paths = job

    def invoke(*args, code=0):
        result = CliRunner().invoke(app, ["review", str(root), *map(str, args)])
        assert result.exit_code == code, (result.output, result.exception)
        return result.output

    snapshot = root / "before.json"
    invoke("--out", snapshot, "--hashes", "--deliver", root / "send")
    assert [p.name for p in (root / "send").iterdir()] == ["first.jpg"]
    assert (root / "send/first.jpg").read_bytes() == paths["first.jpg"].read_bytes()
    invoke("--deliver", root / "send", code=1)
    invoke("--out", snapshot, code=1)
    invoke("--scope", "client", "--strict", "--out", root / "bad.json", code=3)
    assert json.loads((root / "bad.json").read_text())["blockers"]
    invoke(
        "--issue",
        "unreviewed",
        "--scene",
        "people",
        "--flag",
        "blink",
        "--out",
        root / "review.csv",
    )
    assert "second.jpg" in (root / "review.csv").read_text()
    assert "fourth.jpg" not in (root / "review.csv").read_text()
    paths["first.jpg"].write_bytes(b"changed")
    (root / "annotations.jsonl").write_text("")
    changed = json.loads(invoke("--previous", snapshot, "--hashes"))["changes"]
    assert changed["sha256"] == ["first.jpg"]
    assert sorted(changed["decision"]) == ["=third.jpg", "first.jpg"]
    invoke("--out", root / "report.html")
    assert "review-selection.json" in (root / "report.html").read_text()


def test_html_data_cannot_terminate_script(job):
    root, paths = job
    r = review.review(root, paths)
    r["rows"][0]["scene"] = "</script><script>alert(1)</script>"
    html = review.as_html(r)
    assert html.count("</script>") == 1
    assert str(root) not in html
