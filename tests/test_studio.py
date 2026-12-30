"""Real local studio projects, using temporary files and no external services."""

from pathlib import Path

import pytest
from PIL import Image

from pixcull import license, studio
from pixcull.scoring.studio import DEFAULT, assess, options, rank


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(studio, "_base", lambda: tmp_path.resolve() / "studio")
    monkeypatch.setattr(license, "increment_usage", lambda n: n)
    monkeypatch.setattr(license, "check_quota", lambda n: (True, ""))
    p = tmp_path / "cards"
    p.mkdir()
    for i in range(14):
        Image.new("RGB", (80, 60), (18 * i, 30, 70)).save(p / f"{i:03}.jpg")
    return p.resolve()


def act(uid, action, **args):
    return studio.command({"action": action, "id": uid, **args})


def run(uid, revision=0, **settings):
    task = act(uid, "start", revision=revision, settings=DEFAULT | settings)
    while True:
        result = act(uid, "step", task=task["task"])
        if "rows" in result:
            return result


def row(people=None, **fields):
    return {"over": 0, "under": 0, "detail": 8, "people": people, **fields}


@pytest.mark.parametrize(
    ("key", "value"), [("over", 6), ("under", 6), ("eyes", 0.81), ("blur", 30)]
)
def test_levels(key, value):
    data = row([{"blink": 0.81, "sharpness": 30}], over=6, under=6)
    results = [assess(data, DEFAULT | {key: i})["checks"][key] for i in range(4)]
    assert results == ["off", "clear", "risk", "risk"]
    assert set(assess({}, DEFAULT)["checks"].values()) == {"unknown"}


def test_person_exceptions_and_partial_measurement():
    data = row([{"blink": 0.98, "laugh": True, "sharpness": 5}, {"blink": 0.12, "sharpness": 90}])
    result = assess(data, DEFAULT)
    assert result["checks"]["eyes"] == "excepted" and result["checks"]["blur"] == "excepted"
    assert result["persons"][0]["blur"] == "risk"
    assert assess(data, DEFAULT, 0)["issues"] == ["blur"]
    assert assess(data, DEFAULT | {"laugh": False, "group": 2})["issues"] == ["eyes"]
    assert assess(data, DEFAULT | {"laugh": False, "group": 1})["issues"] == []
    assert assess(row([]), DEFAULT)["checks"]["eyes"] == "no_face"
    assert assess(row([{}]), DEFAULT)["checks"]["eyes"] == "unknown"
    assert assess(row([{"ear": 0.07}]), DEFAULT)["checks"]["eyes"] == "risk"


@pytest.mark.parametrize(
    "change",
    [
        {"eyes": 4},
        {"scene": "xxx"},
        {"mark": "purple"},
        {"group": -2},
        {"front": 1},
        {"count": 0},
        {"count": 5},
        {"count": True},
    ],
)
def test_settings_validation(change):
    with pytest.raises(ValueError):
        options(DEFAULT | change, 4)


def test_subject_preference_locked_marks_and_ties():
    batch = [
        {"metrics": row([]), "manual": "keep"},
        {"metrics": row([{"frontal": False}])},
        {"metrics": row([{"frontal": True}]), "original": "Red"},
        {"metrics": row([]), "manual": "cull"},
    ]
    report = rank(batch, DEFAULT | {"count": 2, "front": True, "scene": "child"})
    assert report["profile"] == "child"
    assert [i for i, r in enumerate(batch) if r["selected"]] == [0, 2]
    assert batch[2]["label"] == "Red"
    assert (
        rank(batch, DEFAULT | {"count": 2, "ties": True, "mark": "flag", "protect": False})[
            "selected"
        ]
        == 3
    )
    assert batch[2]["label"] == "⚑"
    assert rank(batch, DEFAULT | {"select": False})["selected"] == 1
    batch[1]["manual"] = "keep"
    with pytest.raises(ValueError, match="超过"):
        rank(batch, DEFAULT | {"count": 1})


def test_real_analysis_rescue_undo_and_reopen(folder):
    uid = studio.create("commission", folder)
    assert studio.create("commission", folder) == uid
    state = act(uid, "manual", indices=[13], value="keep", revision=0)
    assert state["revision"] == 1
    with pytest.raises(ValueError, match="窗口"):
        act(uid, "manual", indices=[1], value="cull", revision=0)
    report = run(uid, 1, count=4)
    assert report["rows"][13]["selected"]
    assert report["summary"]["selected"] == 4
    table = Path(report["output"]) / "scores.csv"
    assert table.is_file() and studio.audit(table.parent)["selected"] == 4
    reopened = act(uid, "open")
    assert reopened["rows"] == report["rows"]
    assert studio.metadata(uid, 1)["size"] == [80, 60]
    assert len(studio.image(uid, 1, False)) > 100
    assert len(studio.image(uid, 1, True)) > 100
    revert = act(uid, "undo", revision=report["revision"])
    assert not revert["applied"] and not table.exists()
    assert revert["rows"][13]["manual"] == "keep"
    assert len(list(folder.iterdir())) == 14


def test_resume_only_unfinished_and_added_frames(folder, monkeypatch):
    seen = []
    charged = []
    monkeypatch.setattr(license, "increment_usage", charged.append)

    def measure(file):
        seen.append(file.name)
        return {"metrics": row([])}

    monkeypatch.setattr(studio, "_measurement", measure)
    uid = studio.create("personal", folder)
    launch = act(uid, "start", revision=0, settings=DEFAULT | {"scene": "wedding", "count": 6})
    assert act(uid, "step", task=launch["task"]) == {"done": 12}
    assert act(uid, "open")["task"] == launch["task"]
    paused = act(uid, "pause", **launch)
    with pytest.raises(ValueError, match="暂停"):
        act(uid, "step", task=launch["task"])
    draft = act(uid, "open")["draft"]
    assert draft["count"] == 6 and draft["scene"] == "wedding"
    first = run(uid, paused["revision"], **draft)
    assert "draft" not in first and first["summary"]["selected"] == 6
    assert len(seen) == 14
    Image.new("RGB", (8, 8)).save(folder / "new.jpg")
    more = act(uid, "rescan", revision=first["revision"])
    final = run(uid, more["revision"])
    assert final["total"] == len(seen) == 15 and charged == [14, 1]
    (folder / "000.jpg").write_bytes(b"changed")
    with pytest.raises(ValueError, match="替换"):
        act(uid, "rescan", revision=final["revision"])


def test_interrupted_file_drop_safe_names_and_duplicate_payload(folder):
    items = [
        {"name": "a/1.jpg", "size": 3, "time": "0"},
        {"name": "b/1.jpg", "size": 3, "time": "0"},
    ]
    uid = studio.create("personal", uploads=items)
    studio.upload(uid, 0, b"abc")
    assert act(uid, "open")["missing"] == [1]
    studio.upload(uid, 0, b"abc")
    with pytest.raises(ValueError):
        studio.upload(uid, 0, b"xyz")
    studio.upload(uid, 1, b"def")
    assert not act(uid, "open")["missing"]
    for name in ("/x.jpg", "../bad.jpg", "x.exe", "a\\b.jpg"):
        with pytest.raises(ValueError):
            studio.create("personal", uploads=[dict(items[0], name=name)])
    with pytest.raises(ValueError):
        studio.create("personal", uploads=items + items)


def test_empty_denied_and_symlink(folder, monkeypatch):
    empty = folder / "empty"
    empty.mkdir()
    (empty / "other.jpg").symlink_to(folder / "000.jpg")
    with pytest.raises(ValueError, match="没有"):
        studio.create("personal", empty)

    def denied(root, onerror):
        onerror(PermissionError())

    monkeypatch.setattr(studio.os, "walk", denied)
    with pytest.raises(PermissionError):
        studio.create("personal", folder)


@pytest.mark.parametrize("n", [149, 150, 151])
def test_hint_once_per_batch(n, folder):
    items = [{"name": f"{i}.jpg", "size": 1, "time": "0"} for i in range(n)]
    uid = studio.create("personal", uploads=items)
    assert act(uid, "open")["prompt"] == (n >= 150)
    act(uid, "dismiss", revision=0)
    assert not act(uid, "open")["prompt"]


def test_sidecar_protected_and_report_preserved(folder):
    (folder / "000.xmp").write_text('<x xmp:Rating="3" xmp:Label="Blue" xmp:Pick="1"/>')
    uid = studio.create("commission", folder)
    report = run(uid, count=14)
    assert report["rows"][0]["label"] == "3 Blue ⚑"
    table = Path(report["output"]) / "scores.csv"
    table.write_text("outside edit")
    with pytest.raises(ValueError, match="外部"):
        act(uid, "manual", indices=[0], value="cull", revision=report["revision"])
    assert table.read_text() == "outside edit"


def test_multi_camera_review_keeps_duplicate_basenames(folder):
    for card in ("a", "b"):
        (folder / card).mkdir()
        Image.new("RGB", (20, 20), card == "a" and "blue" or "yellow").save(
            folder / card / "dup.jpg"
        )
    uid = studio.create("personal", folder)
    report = run(uid, count=16)
    check = studio.audit(report["output"])
    assert check["selected"] == 16
    assert {"a/dup.jpg", "b/dup.jpg"} <= {r["name"] for r in check["rows"]}


def test_failed_job_recovers_without_losing_measurements(folder, monkeypatch):
    monkeypatch.setattr(license, "check_quota", lambda n: (False, "quota"))
    uid = studio.create("personal", folder)
    with pytest.raises(ValueError, match="quota"):
        run(uid)
    s = act(uid, "open")
    assert not s["task"] and s["done"] == 0
    monkeypatch.setattr(license, "check_quota", lambda n: (True, ""))
    (folder / "000.jpg").write_bytes(b"broken")
    with pytest.raises(ValueError, match="变更"):
        run(uid, s["revision"])
    assert not act(uid, "open")["task"]


def test_reassign_main_person_changes_report_and_undo(folder, monkeypatch):
    metrics = row([{"blink": 0.02, "sharpness": 12}, {"blink": 0.06, "sharpness": 66}])
    monkeypatch.setattr(studio, "_measurement", lambda p: {"metrics": metrics})
    uid = studio.create("personal", folder)
    state = run(uid)
    assert state["rows"][0]["checks"]["blur"] == "excepted"
    changed = act(uid, "subject", revision=state["revision"], indices=[0], value=0)
    assert changed["rows"][0]["checks"]["blur"] == "risk"
    restored = act(uid, "undo", revision=changed["revision"])
    assert restored["rows"][0]["checks"]["blur"] == "excepted"


def test_changed_source_requires_explicit_new_project(folder):
    uid = studio.create("personal", folder)
    old = run(uid)
    Image.new("RGB", (12, 13), "pink").save(folder / "000.jpg")
    with pytest.raises(ValueError, match="变更"):
        studio.audit(old["output"])
    uid2 = studio.create("personal", folder, fresh=True)
    assert uid2 != uid and studio.create("personal", folder) == uid2
    assert act(uid, "open")["rows"] == old["rows"]
    assert act(uid2, "open")["done"] == 0


@pytest.mark.parametrize(
    "scene",
    [
        "id",
        "child",
        "school",
        "family",
        "maternity",
        "private",
        "wedding",
        "event",
        "portrait",
        "general",
    ],
)
def test_all_profiles_are_explicit(scene):
    face = {
        "area": 0.08,
        "box": [0.3, 0.2, 0.7, 0.6],
        "laugh": scene == "wedding",
        "blink": 0.02,
        "sharpness": 90,
        "frontal": True,
    }
    batch = [{"metrics": row([])}, {"metrics": row([face])}, {"metrics": row([face, face])}]
    summary = rank(batch, DEFAULT | {"scene": scene, "count": 1})
    assert summary["profile"] == scene
    if scene != "general":
        assert max(r["score"] for r in batch) > batch[0]["score"]
    if scene == "id":
        assert batch[1]["selected"]
    if scene in ("school", "family", "event"):
        assert batch[2]["selected"]


def test_preview_and_protected_project_tag(folder):
    uid = studio.create("personal", folder)
    s = act(uid, "label", indices=[2], value="Purple", revision=0)
    result = run(uid, s["revision"], count=14)
    before = act(uid, "open")
    preview = act(uid, "preview", revision=result["revision"], settings=DEFAULT | {"count": 3})
    assert len(preview["removed"]) == 11 and not preview["added"]
    assert act(uid, "open") == before
    assert before["rows"][2]["label"] == "Purple"


def test_group_scan_and_split_undo(folder):
    (folder / "copy.jpg").write_bytes((folder / "000.jpg").read_bytes())
    uid = studio.create("personal", folder)
    s = act(uid, "manual", revision=0, indices=[14], value="keep")
    group = act(uid, "organize", revision=s["revision"], level=1)
    assert {"kind": "duplicate", "indices": [14, 0]} in group["groups"]
    split = act(uid, "split", revision=group["revision"], indices=[0])
    assert not any(0 in g["indices"] for g in split["groups"])
    assert act(uid, "undo", revision=split["revision"])["groups"] == group["groups"]
    assert act(uid, "open")["rows"][14]["manual"] == "keep"


def test_bursts_need_camera_evidence_and_visual_threshold():
    from pixcull.scoring.studio_groups import groups

    def frame(t, c, b):
        return {"manual": None, "signature": {"at": t, "camera": c, "bits": b, "rgb": [20] * 3}}

    seq = [
        frame(0, "a", "0"),
        frame(0.5, "a", "7f"),
        frame(0.8, "b", "1"),
        frame(1, None, "1"),
        frame(10, "a", "1"),
    ]
    assert [r["indices"] for r in groups(seq, 1, []) if r["kind"] == "burst"] == [[0, 1]]
    assert not any(
        0 in r["indices"] and 1 in r["indices"]
        for r in groups(seq, 1, [])
        if r["kind"] == "similar"
    )
    assert any(
        0 in r["indices"] and 1 in r["indices"]
        for r in groups(seq, 2, [])
        if r["kind"] == "similar"
    )


def test_non_destructive_edit_and_compare(folder):
    uid = studio.create("personal", folder)
    original = (folder / "002.jpg").read_bytes()
    s = act(
        uid,
        "edit",
        indices=[2, 3],
        value={"exposure": 1, "rotate": 1, "aspect": "1:1", "temperature": 12},
        revision=0,
    )
    assert s["rows"][2]["recipe"] == s["rows"][3]["recipe"]
    assert (
        len(studio.render_preview({"id": uid, "indices": [2], "value": {"saturation": -100}})) > 100
    )
    out = act(uid, "export", indices=[2], kind="PNG", side=2048, revision=s["revision"])
    with Image.open(Path(out["directory"]) / out["mapping"]["002.jpg"]) as im:
        assert im.size == (60, 60) and im.getpixel((1, 1))[1] > 30
    assert (folder / "002.jpg").read_bytes() == original
    x = act(uid, "pair", indices=[2, 3], value="preferred", winner=2, revision=s["revision"])
    assert x["rows"][2]["manual"] == "keep" and x["rows"][3]["manual"] is None
    with pytest.raises(ValueError, match="锁片"):
        act(uid, "pair", indices=[2, 3], value="neither", revision=x["revision"])
    different = act(uid, "pair", indices=[2, 3], value="different", revision=x["revision"])
    assert different["rows"] == x["rows"]
    assert act(uid, "undo", revision=different["revision"])["pairs"] == x["pairs"]


@pytest.mark.parametrize(
    "recipe",
    [
        {"exposure": 7},
        {"path": "test"},
        {"aspect": "../"},
        {"shadows": float("nan")},
        {"rotate": True},
    ],
)
def test_bad_recipe(folder, recipe):
    with pytest.raises(ValueError):
        act(studio.create("personal", folder), "edit", indices=[0], value=recipe, revision=0)


def test_delivery_import_idempotent_cancel_and_stale(folder):
    req = {
        "action": "delivery",
        "project": "event",
        "version": 2,
        "folder": str(folder),
        "confirmed": ["A/one.cr3", "A/one.cr3", "B/two.cr3", "cancel.jpg"],
        "cancelled": ["cancel.jpg"],
        "mapping": [["A/one.cr3", "000.jpg"], ["cancel.jpg", "001.jpg"]],
    }
    check = studio.command(req)
    assert check["imported"] and {r["status"] for r in check["rows"]} == {
        "matched",
        "missing",
        "cancelled_present",
        "extra",
    }
    assert not studio.command(req)["imported"]
    for params in (
        {"version": 1},
        {"confirmed": ["x"]},
        {"project": "../bad"},
        {"mapping": [["A/one.cr3", "../b"]]},
    ):
        with pytest.raises(ValueError):
            studio.command(req | params)
    newer = studio.command(
        req | {"version": 3, "mapping": [["B/two.cr3", "001.jpg"], ["A/one.cr3", "001.jpg"]]}
    )
    assert sum(r["status"] == "ambiguous" for r in newer["rows"]) == 2
    with pytest.raises(ValueError):
        studio.command(req)


def test_calibration_is_held_out_and_opt_in(folder):
    from pixcull.scoring.studio_calibration import propose

    rows = [
        (value, label, shoot)
        for shoot in ("a", "b", "c")
        for value, label in [(2, False), (4, True)]
        for _ in range(5)
    ]
    assert propose({"over": rows})["over"]["adopted"]
    assert not propose({"over": rows[:10]})["over"]["adopted"]
    uid = studio.create("personal", folder)
    s = run(uid)
    t = act(
        uid,
        "annotation",
        indices=[0],
        shoot="event",
        key="under",
        risk=True,
        revision=s["revision"],
    )
    assert t["calibration"]["under"]["n"] == 1
    with pytest.raises(ValueError, match="增益不足"):
        act(uid, "calibrate", revision=t["revision"])
    assert "0" not in act(uid, "undo", revision=t["revision"])["annotations"]


def test_bounded_cr3_preview_and_camera_orientation(tmp_path, monkeypatch):
    import io

    from pixcull.io import loader
    from pixcull.io.studio_preview import load_preview
    from pixcull.scoring.studio_groups import features

    def box(kind, data):
        return (len(data) + 8).to_bytes(4, "big") + kind + data

    def exif(tags):
        e = Image.Exif()
        e.update(tags)
        return e.tobytes()[6:]

    path = tmp_path / "camera.cr3"
    raw = io.BytesIO()
    Image.new("RGB", (900, 600), "red").save(raw, "JPEG")
    jpeg = raw.getvalue()
    header = (
        box(b"ftyp", b"crx ")
        + box(b"CMT1", exif({274: 8, 272: "Studio"}))
        + box(b"CMT2", exif({42033: "example", 36867: "2024:01:01 00:00:00", 37521: "125"}))
    )
    path.write_bytes(header + box(b"PRVW", bytes(12) + len(jpeg).to_bytes(4, "big") + jpeg))
    fallback = Image.new("RGB", (16, 16))
    monkeypatch.setattr(loader, "load_image", lambda *a, **kw: fallback)
    photo = load_preview(path, 420)
    assert photo.size == (280, 420)
    assert features(photo)["at"] % 1 == 0.125
    assert load_preview(path, 1600) is fallback
    path.write_bytes(header + b"\xff" * 4 + b"PRVW")
    assert load_preview(path, 420) is fallback
