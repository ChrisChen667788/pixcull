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


def test_manual_delta_obeys_revision_undo_and_full_view_boundaries(folder):
    uid = studio.create("personal", folder)
    spec = {"indices": [0, 2], "value": "keep", "incremental": True}
    delta = act(uid, "manual", revision=0, **spec)
    assert delta == {
        "revision": 1,
        "id": uid,
        "decisions": {"0": "keep", "2": "keep"},
        "canUndo": True,
    }
    with pytest.raises(ValueError, match="窗口"):
        act(uid, "manual", revision=0, **spec)
    assert [row["selected"] for row in act(uid, "open")["rows"][:3]] == [True, False, True]
    cleared = act(uid, "manual", revision=1, **(spec | {"value": None}))
    assert cleared["decisions"] == {"0": None, "2": None}
    restored = act(uid, "undo", revision=2)
    assert restored["rows"][0]["selected"]
    group = act(uid, "organize", revision=restored["revision"], level=1)
    updated = act(uid, "manual", revision=group["revision"], **spec)
    assert "groups" in updated and "rows" in updated

    other = studio.create("commission", folder)
    state = run(other, count=5)
    updated = act(other, "manual", revision=state["revision"], **spec)
    assert updated["summary"]["selected"] == 5
    assert studio.audit(Path(updated["output"]))["selected"] == 5


def test_batch_sampling_selective_merge_and_undo(folder):
    Image.new("RGB", (40, 80)).save(folder / "003.jpg")
    uid = studio.create("personal", folder)
    mask = {"tool": "skin", "x": 0.5, "y": 0.5, "rx": 0.2, "ry": 0.2, "feather": 0.3, "amount": 30}
    prior = {"aspect": "4:5", "masks": [mask], "contrast": 17}
    old = act(uid, "edit", revision=0, indices=[3], value=prior)
    draft = {"exposure": 0.4, "aspect": "1:1", "contrast": -3, "masks": [mask]}
    body = {
        "indices": list(range(14)),
        "anchor": 0,
        "revision": 1,
        "fields": ["exposure"],
        "value": draft,
    }
    info = act(uid, "syncPlan", **body)
    assert set(info["orientations"]) == {"横幅", "竖幅"}
    assert len(info["samples"]) == 8 and info["masked"] == 1
    assert next(s for s in info["samples"] if s["i"] == 3)["after"] == prior | {"exposure": 0.4}
    assert act(uid, "open") == old
    with pytest.raises(ValueError, match="同步范围"):
        act(uid, "syncApply", **(body | {"fields": ["contrast"]}), token=info["token"])
    cropped = act(uid, "syncPlan", **(body | {"fields": ["crop"]}))
    assert [s["i"] for s in cropped["skipped"]] == [3]
    with pytest.raises(ValueError, match="参数"):
        act(uid, "syncPlan", **(body | {"fields": ["masks"]}))
    now = act(uid, "syncApply", **body, token=info["token"])
    assert now["rows"][0]["recipe"] == draft
    assert now["rows"][1]["recipe"] == {"exposure": 0.4}
    assert now["rows"][3]["recipe"] == prior | {"exposure": 0.4}
    with pytest.raises(ValueError, match="其他窗口"):
        act(uid, "syncApply", **body, token=info["token"])
    undo = act(uid, "undo", revision=2)
    assert undo["rows"] == old["rows"]
    assert act(uid, "undo", revision=3)["rows"][3]["recipe"] == {}


def test_sync_unreadable_and_replaced_sources_never_silently_apply(folder):
    (folder / "013.jpg").write_bytes(b"no JPEG here")
    uid = studio.create("personal", folder)
    body = {
        "indices": [0, 1, 13],
        "anchor": 0,
        "revision": 0,
        "value": {"exposure": 1},
        "fields": ["exposure"],
    }
    plan = act(uid, "syncPlan", **body)
    assert plan["changing"] == [0, 1]
    assert plan["skipped"][0]["i"] == 13
    (folder / "001.jpg").unlink()
    with pytest.raises(ValueError, match="同步范围"):
        act(uid, "syncApply", **body, token=plan["token"])
    assert act(uid, "open")["revision"] == 0


def test_export_pair_publishes_two_receipts_or_nothing(folder, monkeypatch):
    from pixcull import studio_edit

    uid = studio.create("commission", folder)
    args = {"revision": 0, "indices": [1, 2], "kind": "JPEG", "side": 64, "secondSide": 76}
    with pytest.raises(ValueError, match="不同"):
        act(uid, "export", **(args | {"secondSide": 64}))
    result = act(uid, "export", **args)
    assert result["directory"] == result["variants"][0]["directory"]
    for item, cap in zip(result["variants"], (64, 76), strict=True):
        directory = Path(item["directory"])
        assert studio_edit.receipt_path(directory).is_file()
        assert len(item["mapping"]) == 2
        for relative in item["mapping"].values():
            with Image.open(directory / relative) as im:
                assert max(im.size) == cap
    base = studio._project(uid)
    initial = set(base.iterdir())
    export = studio_edit.export

    def replaced(project, records, kind, side, output):
        if side == 76:
            Image.new("RGB", (128, 90)).save(records[0][1])
        return export(project, records, kind, side, output)

    monkeypatch.setattr(studio_edit, "export", replaced)
    with pytest.raises(ValueError, match="两次渲染"):
        act(uid, "export", **args)
    assert initial == set(base.iterdir())


def test_preference_replay_separates_sources_undo_and_purge(folder):
    from pixcull import studio_preference

    uid = studio.create("personal", folder)

    def do(action, **params):
        rev = act(uid, "open")["revision"]
        return act(uid, action, revision=rev, **params)

    def manual(value, origin="human"):
        return do("manual", indices=[0], origin=origin, value=value)

    manual("keep")
    assert do("tasteReport")["events"] == []
    do("setTaste", enabled=True, role="client")
    manual("cull", origin="model")
    assert do("tasteReport")["events"] == []
    with pytest.raises(ValueError, match="展示"):
        do("manual", indices=[0], origin="human", value="cull", shown=[0])
    manual("keep")
    do("setTaste", enabled=True, role="lead")
    manual("cull")
    do("pair", indices=[1, 2], value="preferred", winner=1, origin="human")
    a = do("tasteReport")
    assert a["roles"]["client"]["decisions"] == {"0": "keep"}
    assert a["roles"]["lead"]["decisions"] == {"0": "cull"}
    assert a["roles"]["lead"]["comparisons"][0]["winner"] == 1
    assert a["roles"]["delivery"]["decisions"] == {}
    before = act(uid, "open")
    trial = do("tasteTrial", indices=[3, 4], winner=4, value="preferred", origin="human")
    assert trial["rows"] == before["rows"]
    with pytest.raises(ValueError):
        do("tasteTrial", indices=[1, 1], winner=1, value="preferred", origin="human")
    do("setTaste", enabled=False, role="photographer")
    do("undo")
    assert do("tasteReport")["roles"] == a["roles"]
    do("undo")
    report = do("tasteReport")
    assert not report["roles"]["lead"]["comparisons"]
    assert studio_preference.replay(report["events"]) == report["roles"]
    assert "jpg" not in str(report) and str(folder) not in str(report)
    manual(None)
    assert report == (do("tasteReport") | {"revision": report["revision"]})
    with pytest.raises(ValueError, match="确认"):
        do("forgetTaste")
    do("forgetTaste", confirm=True)
    do("undo")
    do("undo")
    assert do("tasteReport")["events"] == []
    assert act(uid, "open")["rows"][0]["manual"] == "keep"


def test_mpf_only_accepts_primary_and_dependent_thumbnails():
    from types import SimpleNamespace

    from pixcull.studio_sync import _primary_with_thumbnails

    a = {
        "ImageDataFormat": "JPEG",
        "DependentParentImageFlag": True,
        "MPType": "Baseline MP Primary Image",
    }
    b = {
        "ImageDataFormat": "JPEG",
        "DependentChildImageFlag": True,
        "MPType": "Large Thumbnail (Full HD Equivalent)",
    }
    image = SimpleNamespace(
        format="MPO", n_frames=2, mpinfo={0xB002: [{"Attribute": a}, {"Attribute": b}]}
    )
    assert _primary_with_thumbnails(image)
    b["DependentChildImageFlag"] = False
    assert not _primary_with_thumbnails(image)
    b["DependentChildImageFlag"] = True
    for bad in ("Multi-Frame Disparity", "Undefined", "Baseline MP Primary Image"):
        b["MPType"] = bad
        assert not _primary_with_thumbnails(image)
    image.mpinfo = {}
    assert not _primary_with_thumbnails(image)


def test_header_cache_invalidated_on_same_size_and_mtime_change(folder):
    import os

    from pixcull import studio_sync

    uid = studio.create("personal", folder)
    params = {"revision": 0, "indices": [0, 1]}
    info = act(uid, "syncScan", **params)
    assert info == {"checked": 2, "unavailable": 0}
    before = studio_sync._geometry.cache_info().hits
    args = params | {"anchor": 0, "fields": ["exposure"], "value": {"exposure": 0.4}}
    preview = act(uid, "syncPlan", **args)
    assert preview["counts"] == {"横幅": 2}
    assert studio_sync._geometry.cache_info().hits >= before + 2
    path = folder / "001.jpg"
    old = path.stat()
    replacement = folder / "swap"
    replacement.write_bytes(path.read_bytes())
    os.utime(replacement, ns=(old.st_atime_ns, old.st_mtime_ns))
    replacement.replace(path)
    with pytest.raises(ValueError, match="同步范围"):
        act(uid, "syncApply", token=preview["token"], **args)
    assert act(uid, "open")["revision"] == 0
    with pytest.raises(ValueError, match="已变更"):
        act(uid, "syncScan", indices=[0], revision=1)
    with pytest.raises(ValueError, match="最多"):
        studio_sync.scan(list(range(33)), lambda i: None)


def test_partial_recipe_requires_exact_skip_list_and_undo(folder):
    uid = studio.create("personal", folder)
    before = act(uid, "open")
    (folder / "001.jpg").unlink()
    request = {
        "indices": [0, 1, 2],
        "anchor": 0,
        "revision": 0,
        "fields": ["contrast"],
        "value": {"contrast": 8},
    }
    review = act(uid, "syncPlan", **request)
    assert [item["i"] for item in review["skipped"]] == [1]
    assert review["changing"] == [0, 2]
    for invalid in (None, [], [True], [2], [1, 1], "1"):
        with pytest.raises(ValueError, match="跳过清单"):
            act(uid, "syncApply", **request, token=review["token"], acknowledgedSkips=invalid)
        assert act(uid, "open") == before
    changed = act(uid, "syncApply", **request, token=review["token"], acknowledgedSkips=[1])
    assert [r["recipe"] for r in changed["rows"][:3]] == [{"contrast": 8}, {}, {"contrast": 8}]
    undo = act(uid, "undo", revision=changed["revision"])
    assert undo["rows"] == before["rows"] and not undo["canUndo"]


def test_source_lost_during_commit_cannot_publish_partial_state(folder, monkeypatch):
    uid = studio.create("personal", folder)
    request = {
        "indices": [0, 1, 2],
        "anchor": 0,
        "revision": 0,
        "fields": ["contrast"],
        "value": {"contrast": 8},
    }
    review = act(uid, "syncPlan", **request)
    before = act(uid, "open")
    real = studio._source

    def disconnect(p, s, item):
        path = real(p, s, item)
        if item["name"] == "002.jpg":
            (folder / "000.jpg").unlink(missing_ok=True)
        return path

    monkeypatch.setattr(studio, "_source", disconnect)
    with pytest.raises(ValueError, match="离线"):
        act(uid, "syncApply", **request, token=review["token"])
    assert act(uid, "open") == before


def test_assistant_plan_checks_inventory_revision_and_valid_indices(folder):
    uid = studio.create("personal", folder)
    view = act(uid, "open")
    check = {"revision": view["revision"], "itemOrder": view["itemOrder"], "indices": [1, 0]}
    assert act(uid, "verifyPlan", **check) == {"current": True}
    for invalid in ([0, 0], [True], [14], [-1], "1", None):
        with pytest.raises(ValueError):
            act(uid, "verifyPlan", **(check | {"indices": invalid}))
    assert not act(uid, "verifyPlan", **(check | {"revision": False}))["current"]
    assert act(uid, "open") == view
    inventory = studio._project(uid) / "inventory.json"
    old = inventory.read_bytes()
    items = studio._load(inventory)
    items[0], items[1] = items[1], items[0]
    studio._write(inventory, studio._json(items))
    assert not act(uid, "verifyPlan", **check)["current"]
    studio._write(inventory, old)
    act(uid, "manual", revision=0, indices=[3], value="keep")
    assert not act(uid, "verifyPlan", **check)["current"]


def test_taste_timeline_follows_undo_and_live_role_without_mutating_project(folder):
    from pixcull import studio_preference as pref

    uid = studio.create("personal", folder)
    state_path = studio._project(uid) / "state.json"

    def do(action, **kw):
        return act(uid, action, revision=studio._load(state_path)["revision"], **kw)

    do("setTaste", enabled=True, role="lead")
    for i in range(10):
        do("manual", origin="human", indices=[i], value="keep" if i % 2 else "cull")
    do("manual", origin="human", indices=[0], value="maybe")
    do("tasteTrial", origin="human", indices=[11, 12], value="preferred", winner=12)
    do("setTaste", enabled=True, role="client")
    do("undo")
    do("manual", origin="model", indices=[13], value="cull")
    do("manual", origin="human", indices=[1, 2], value="keep")
    do("pair", origin="human", indices=[2, 3], value="preferred", winner=2)
    before = state_path.read_bytes()
    review = do("tasteReview", role="lead", page=0)
    assert (review["keep"], review["cull"], review["comparisons"], review["undone"]) == (5, 4, 0, 1)
    assert review["total"] == 12 and review["pages"] == 3 and len(review["items"]) == 5
    assert review["items"][0]["undone"] and review["items"][0]["winner"] == 12
    assert review["items"][1]["choice"] == "maybe" and review["shown"] == 0
    seq = [
        i["seq"] for page in range(3) for i in do("tasteReview", role="lead", page=page)["items"]
    ]
    assert len(set(seq)) == 12 and seq == sorted(seq, reverse=True)
    client = do("tasteReview", role="client", page=0)
    assert (client["keep"], client["cull"], client["comparisons"]) == (2, 0, 1)
    assert client["total"] == 2 and client["undone"] == 0
    assert do("tasteReview", role="delivery", page=0)["items"] == []
    assert state_path.read_bytes() == before
    assert "jpg" not in str(client) and str(folder) not in str(client)
    assert act(uid, "open")["taste"]["role"] == "client"
    for bad in (False, 1.1, -1, 3, "0"):
        with pytest.raises(ValueError):
            do("tasteReview", role="lead", page=bad)
    with pytest.raises(ValueError):
        do("tasteReview", role="model", page=0)
    with pytest.raises(ValueError, match="其他窗口"):
        act(uid, "tasteReview", role="lead", page=0, revision=0)
    report = do("tasteReport")
    foreign = {"seq": 900, "role": "client", "origin": "model", "choice": "cull", "indices": [0, 3]}
    assert pref.replay(report["events"] + [foreign]) == report["roles"]
    do("forgetTaste", confirm=True)
    assert do("tasteReview", role="lead", page=0)["total"] == 0
    assert do("tasteReview", role="client", page=0)["total"] == 0


def test_taste_visible_badges_not_replayed_after_undo(folder):
    uid = studio.create("personal", folder)
    view = run(uid, count=3)
    view = act(uid, "setTaste", revision=view["revision"], enabled=True, role="delivery")

    def review():
        return act(uid, "tasteReview", revision=view["revision"], role="delivery", page=0)

    i = next(i for i, r in enumerate(view["rows"]) if r["selected"])
    view = act(
        uid,
        "manual",
        revision=view["revision"],
        origin="human",
        indices=[i],
        value="keep",
        shown=[i, i],
    )
    assert review()["shown"] == 1 and review()["items"][0]["shown"] == 1
    view = act(uid, "undo", revision=view["revision"])
    assert review()["shown"] == review()["keep"] == 0
    assert review()["undone"] == 1 and review()["items"][0]["shown"] == 1


def test_manual_history_restores_partial_batches_and_legacy_frames(folder):
    uid = studio.create("personal", folder)
    path = studio._project(uid) / "state.json"
    state = studio._load(path)
    state["history"] = [studio._snapshot(state)]
    state["manual"] = {"1": "keep", "2": "maybe", "3": "cull"}
    studio._write(path, studio._json(state))
    act(uid, "manual", revision=0, indices=[0, 1, 2, 2], value="cull", incremental=True)
    act(uid, "manual", revision=1, indices=[1, 3], value=None, incremental=True)
    frame = studio._load(path)["history"][-1]
    assert "manual" not in frame and set(frame["_manualBefore"]) == {"1", "3"}
    for revision, expected in [
        (2, ["cull"] * 4),
        (3, [None, "keep", "maybe", "cull"]),
        (4, [None] * 4),
    ]:
        view = act(uid, "undo", revision=revision)
        assert [r["manual"] for r in view["rows"][:4]] == expected
        assert "_manualBefore" not in studio._load(path)


def test_relink_with_analyzed_offline_images_withholds_table_until_last_match(folder, monkeypatch):
    from pixcull.studio_resources import Budget

    # The fixture needs a complete exchange. Exercise abort and retry separately
    # in test_offline_pressure_discards_partial_batch_then_manual_retry.
    monkeypatch.setattr(studio, "budget", Budget(probe=lambda: (0, 1)))
    uid = studio.create("commission", folder)
    state = run(uid, count=4)
    table = Path(state["output"]) / "scores.csv"
    original = table.read_bytes()
    rev = state["revision"]
    batch = act(uid, "exchangeIssue", indices=list(range(14)), role="assistant", revision=rev)
    moved = folder.rename(folder.parent / "new-card")
    missing = (moved / "013.jpg").rename(moved / "parked.bin")
    link = {"batch": batch["batch"], "folder": str(moved)}

    def reconnect(revision):
        plan = act(uid, "relinkPreview", **link, revision=revision)
        return act(
            uid,
            "relinkApply",
            **link,
            revision=revision,
            token=plan["token"],
            confirm=True,
            accept=[r["ref"] for r in plan["rows"] if r["status"] == "match"],
        )

    first = reconnect(rev)
    assert first["scoresOffline"] and "output" not in first and not table.exists()
    assert (table.parent.parent / "previous-scores.csv").read_bytes() == original
    assert act(uid, "open")["scoresOffline"]
    marked = act(uid, "manual", revision=first["revision"], indices=[1], value="keep")
    assert marked["rows"][1]["manual"] == "keep" and not table.exists()
    missing.rename(moved / "013.jpg")
    final = reconnect(marked["revision"])
    assert not final.get("scoresOffline") and "output" in final
    assert str(moved) in table.read_text() and str(folder) not in table.read_text()
    assert studio.audit(table.parent)["selected"] == 4
    undo = act(uid, "undo", revision=final["revision"])
    assert undo["scoresOffline"] and not table.exists()


def test_tone_proof_renders_actual_recipe_once_and_rejects_unsafe_crops(folder, monkeypatch):
    from pixcull import studio_edit

    uid = studio.create("personal", folder)
    recipe = {"exposure": 1.3, "temperature": 15, "contrast": 12}
    act(uid, "edit", revision=0, indices=[4], value=recipe)
    view = act(uid, "open")
    query = {
        "revision": 1,
        "indices": [4],
        "rect": [0.25, 0.25, 0.75, 0.75],
        "itemOrder": view["itemOrder"],
    }
    photo = folder / "004.jpg"
    original = photo.read_bytes()
    proof = act(uid, "toneProof", **query)
    for step, params in [("before", {}), ("after", recipe)]:
        developed = studio_edit.develop(photo, params, 1600)[15:45, 20:60]
        assert proof[step]["count"] == 1200
        assert proof[step]["rgb"] == pytest.approx(developed.mean(axis=(0, 1)) / 257)
    assert proof["after"]["luma"] > proof["before"]["luma"]
    assert photo.read_bytes() == original and act(uid, "open")["revision"] == 1
    for bad in (
        {"indices": []},
        {"indices": [4, 4]},
        {"indices": [True]},
        {"revision": True},
        {"itemOrder": None},
        {"rect": [0, 0, 0.01, 0.5]},
        {"rect": [0, 0, 1, True]},
        {"rect": [0, 0, float("nan"), 1]},
        {"rect": [0.6, 0.1, 0.2, 0.9]},
    ):
        with pytest.raises(ValueError):
            act(uid, "toneProof", **(query | bad))
    for params in ({"mirror": True}, {"rotate": 1}, {"aspect": "1:1"}, {"straighten": 1}):
        with pytest.raises(ValueError, match="构图"):
            studio_edit.tone_proof(photo, params, query["rect"])
    with pytest.raises(ValueError, match="RAW"):
        studio_edit.tone_proof(photo.with_suffix(".CR3"), {}, query["rect"])

    real = studio_edit.tone_proof

    def replace_while_rendering(*args):
        result = real(*args)
        act(uid, "edit", revision=1, indices=[4], value={"exposure": -1})
        return result

    monkeypatch.setattr(studio_edit, "tone_proof", replace_while_rendering)
    with pytest.raises(ValueError, match="项目已变化"):
        act(uid, "toneProof", **query)


def test_tone_proof_preserves_uint16_step_and_reports_channel_clip(tmp_path):
    import numpy as np
    import tifffile

    from pixcull.studio_edit import tone_proof

    photo = tmp_path / "range.tif"
    pixels = np.full((20, 20, 3), 65534, dtype=np.uint16)
    pixels[:4, :, 0] = 65535
    tifffile.imwrite(photo, pixels)
    proof = tone_proof(photo, {"exposure": 1}, [0, 0, 1, 1])
    assert proof["before"]["clipped"] == 20 and proof["after"]["clipped"] == 100
    assert proof["before"]["rgb"][0] > proof["before"]["rgb"][1]


def test_layer_proof_tracks_native_crop_and_does_not_change_recipe(folder, monkeypatch):
    import base64
    import io

    import numpy as np

    from pixcull import studio_edit

    photo = folder / "004.jpg"
    arr = np.random.default_rng(4).integers(32, 150, size=(520, 640, 3), dtype=np.uint8)
    Image.fromarray(arr).save(photo, quality=98)
    original = photo.read_bytes()
    uid = studio.create("personal", folder)
    view = act(uid, "open")
    mask = {"x": 0.5, "y": 0.5, "rx": 0.32, "ry": 0.30, "feather": 0.35, "amount": 80}
    masks = [dict(mask, tool=key) for key in ("dodge", "skin", "spot", "protect", "detail", "warm")]
    masks[-1]["enabled"] = False
    draft = {"rotate": 1, "exposure": 0.22, "aspect": "4:5", "masks": masks}
    query = {
        "revision": 0,
        "indices": [4],
        "value": draft,
        "layer": "light",
        "center": [0.5, 0.5],
        "itemOrder": view["itemOrder"],
    }
    for group, muted, count in [
        ("light", ["dodge", "warm"], 1),
        ("texture", ["skin", "detail"], 2),
        ("blemish", ["spot"], 1),
        ("protect", ["protect"], 1),
    ]:
        result = act(uid, "layerProof", **{**query, "layer": group})
        assert result["count"] == count and result["changed"] > 0
        for mode in ("before", "after"):
            expected = {
                **draft,
                "masks": [m for m in masks if mode == "after" or m["tool"] not in muted],
            }
            reference = studio_edit.render(photo, expected)
            state = result[mode]
            x, y, w, h = state["bounds"]
            assert (w, h) == (192, 192) and state["size"] == list(reference.size)
            patch = Image.open(io.BytesIO(base64.b64decode(state["patch"])))
            assert patch.tobytes() == reference.crop((x, y, x + w, y + h)).tobytes()
    edge = act(uid, "layerProof", **{**query, "center": [0, 1]})["after"]
    assert edge["bounds"] == [0, edge["size"][1] - 192, 192, 192]
    assert photo.read_bytes() == original and act(uid, "open")["revision"] == 0
    assert masks[-1]["enabled"] is False
    for invalid in (
        {"center": [True, 0.5]},
        {"center": [1.1, 0.1]},
        {"layer": []},
        {"value": {}},
        {"indices": [3, 4]},
        {"itemOrder": None},
        {"revision": True},
    ):
        with pytest.raises(ValueError):
            act(uid, "layerProof", **{**query, **invalid})
    run = studio_edit.layer_proof

    def late(*args):
        result = run(*args)
        act(uid, "edit", revision=0, indices=[4], value={"exposure": 1})
        return result

    monkeypatch.setattr(studio_edit, "layer_proof", late)
    with pytest.raises(ValueError, match="已变化"):
        act(uid, "layerProof", **query)


@pytest.mark.parametrize("kind", ["JPEG", "PNG", "TIFF16"])
def test_output_tone_binds_receipt_and_both_files(folder, kind):
    import os

    from pixcull.studio_edit import _decode, receipt_path

    uid = studio.create("personal", folder)
    view = act(uid, "open")
    args = {"revision": 0, "indices": [4], "side": 64, "secondSide": 76, "kind": kind}
    output = act(uid, "export", **args)
    query = {
        "indices": [4],
        "itemOrder": view["itemOrder"],
        "revision": 0,
        "rect": [0.25, 0.25, 0.75, 0.75],
        "batch": output["recentExport"]["batch"],
        "variant": 0,
    }
    for i, item in enumerate(output["variants"]):
        query["variant"] = i
        result = act(uid, "outputTone", **query)
        target = Path(item["directory"]) / item["mapping"]["004.jpg"]
        rgb = _decode(target)
        h, w = rgb.shape[:2]
        patch = rgb[h // 4 : 3 * h // 4, w // 4 : 3 * w // 4]
        assert result["rgb"] == pytest.approx(patch.mean(axis=(0, 1)) / 257)
        assert result["size"] == [w, h] and result["count"] == patch.shape[0] * patch.shape[1]
        assert result["variant"] == i and result["batch"] == query["batch"]
        assert not any(k in result for k in ("path", "source", "directory"))
    for invalid in (
        {"indices": [3]},
        {"batch": "old"},
        {"variant": False},
        {"variant": 2},
        {"rect": [0, 0.1, 0.9, 0.1]},
    ):
        with pytest.raises(ValueError):
            act(uid, "outputTone", **{**query, **invalid})
    for file in (target, folder / "004.jpg", receipt_path(Path(item["directory"]))):
        stamp = file.stat()
        saved = file.read_bytes()
        file.write_bytes(saved + b"x")
        with pytest.raises(ValueError, match="变更"):
            act(uid, "outputTone", **query)
        file.write_bytes(saved)
        os.utime(file, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    moved = target.with_name("elsewhere")
    target.rename(moved)
    target.symlink_to(moved)
    with pytest.raises(ValueError, match="链接"):
        act(uid, "outputTone", **query)
    target.unlink()
    moved.rename(target)
    act(uid, "export", **args)
    with pytest.raises(ValueError, match="批次"):
        act(uid, "outputTone", **query)


def _sky(folder):
    import numpy as np
    from PIL import ImageDraw

    array = np.random.default_rng(12).integers(10, 70, size=(400, 500), dtype=np.uint8)
    array[:220, :] = 8
    for i, second in enumerate([0, 10, 40, 50]):
        ex = Image.Exif()
        ex[42033] = "test-body"
        ex[272] = "Test"
        ex[37386] = 35 if i < 3 else 50
        ex[33434] = 5
        ex[34855] = 800
        ex[36867] = f"2024:06:08 21:00:{second:02}"
        im = Image.fromarray(np.roll(array, (i, 2 * i), (0, 1))).convert("RGB")
        ImageDraw.Draw(im).line((243 + 2 * i, 120 + i, 257 + 2 * i, 120 + i), fill="white", width=3)
        im.save(folder / f"{i:03}.jpg", quality=99, exif=ex)
    uid = studio.create("personal", folder)
    view = act(uid, "open")
    return uid, {
        "indices": [0, 1, 2, 3],
        "itemOrder": view["itemOrder"],
        "revision": 0,
        "interval": 10,
        "mode": "trail",
    }


def test_night_preview_dark_frames_excluded_from_delivery_until_undo(folder):
    uid, query = _sky(folder)
    light = {"role": "light", "temperature": 15, "tracker": "on"}
    dark = {"role": "dark", "temperature": None, "tracker": "off"}
    draft = {"0": light, "1": dark, "2": light, "3": dark.copy()}
    query["settings"] = draft
    check = act(uid, "nightPreview", **query)
    assert not check["rows"][0]["matches"] and check["rows"][0]["unknown"]
    assert check["rows"][2]["gap"] == 3 and check["rows"][2]["timing"] == "break"
    dark["temperature"] = 17
    draft["3"]["temperature"] = 16
    with pytest.raises(ValueError, match="变化"):
        act(uid, "nightApply", **query, confirm=True, stamp=check["stamp"])
    query["mode"] = "point"
    check = act(uid, "nightPreview", **query)
    assert check["rows"][2]["timing"] == "gap" and check["rows"][0]["matches"] == [1]
    assert "camera" not in check["rows"][0]
    res = act(uid, "nightApply", **query, confirm=True, stamp=check["stamp"])
    assert res["revision"] == 1 and res["rows"][1]["darkFrame"]
    for action, opts in [
        ("manual", {"value": "keep"}),
        ("export", {"kind": "PNG", "side": 1024}),
        ("exchangeIssue", {"role": "client"}),
        ("sidecarCopies", {}),
    ]:
        with pytest.raises(ValueError, match="暗场"):
            act(uid, action, revision=1, indices=[0, 1], **opts)
    with pytest.raises(ValueError, match="暗场"):
        act(uid, "briefPlan", revision=1, text="星空 1张", links=[[1]], limit=1)
    assert not act(uid, "open")["rows"][1]["selected"]
    restored = act(uid, "undo", revision=1)
    assert not restored["rows"][1].get("darkFrame")
    assert act(uid, "export", revision=2, indices=[1], kind="JPEG", side=300)["mapping"]


def test_night_invalid_edits_and_unknown_metadata_do_not_grant_a_match(folder):
    uid, q = _sky(folder)
    q["indices"] = [0, 4]
    light = {"role": "light", "tracker": "unknown", "temperature": 15}
    q["settings"] = {"0": {**light, "role": "dark"}, "4": light}
    result = act(uid, "nightPreview", **q)
    assert not result["rows"][1]["matches"] and result["rows"][1]["timing"] == "unknown"
    for invalid in (
        {"settings": {"1": light}},
        {"indices": [0, 0]},
        {"mode": "blind"},
        {"interval": False},
        {"settings": {"0": {**light, "temperature": True}}},
        {"itemOrder": "old"},
    ):
        with pytest.raises(ValueError):
            act(uid, "nightPreview", **{**q, **invalid})
    act(uid, "manual", indices=[0], revision=0, value="keep")
    q["revision"] = 1
    preview = act(uid, "nightPreview", **q)
    with pytest.raises(ValueError, match="保留"):
        act(uid, "nightApply", **q, stamp=preview["stamp"], confirm=True)


def test_night_loupe_uses_native_pixels_and_rejects_unrelated_focals(folder):
    uid, q = _sky(folder)
    q.update(points=[[0.5, 0.3], [0.5, 0.75]], indices=[0, 1])
    result = act(uid, "nightLoupe", **q)
    a, b = result["rows"]
    assert a["size"] == [500, 400] and len(b["corners"]) == 4
    assert 10 <= a["star"]["length"] <= 18
    assert b["groundShift"] == {"dx": 2, "dy": 1, "distance": 2.2}
    mixed = act(uid, "nightLoupe", **{**q, "indices": [0, 3]})["rows"][1]
    assert "groundShift" not in mixed and "skyShift" not in mixed
    for bad in ([[1, 0.2]], [True, False], [[0.2, -0.1], [0.5, 0.2]]):
        with pytest.raises(ValueError):
            act(uid, "nightLoupe", **{**q, "points": bad})
    assert act(uid, "open")["revision"] == 0


def test_shot_segment_rechecks_boundary_identity_and_never_renames_sources(folder):
    from pixcull.studio_shots import preview

    uid, q = _sky(folder)
    line = preview({"kind": "product", "text": "SKU,色号,规格,角度,渠道\n0001,03,L,正面,详情页"})[
        "items"
    ][0]["raw"]
    args = {
        "first": 0,
        "last": 2,
        "line": line,
        "itemOrder": q["itemOrder"],
        "code": "0001",
        "revision": 0,
    }
    names = sorted(folder.iterdir())
    segment = act(uid, "shotSegment", **args)
    assert not segment["warnings"]
    assert act(uid, "shotSegment", **args, confirm=True, stamp=segment["stamp"]) == segment
    for bad in [
        {"code": "1"},
        {"code": ""},
        {"first": True},
        {"last": 60},
        {"first": 3},
        {"line": "broken"},
        {"stamp": segment["stamp"], "last": 1, "confirm": True},
        {"last": 4},
        {"itemOrder": "other"},
    ]:
        with pytest.raises(ValueError):
            act(uid, "shotSegment", **{**args, **bad})
    assert names == sorted(folder.iterdir()) and act(uid, "open")["revision"] == 0


def test_product_proof_rechecks_reference_and_limits_measurement(folder):
    from PIL import ImageCms, ImageDraw

    from pixcull.studio_shots import preview

    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    for i in (4, 5, 6):
        picture = Image.new("RGB", (200, 140), "white")
        ImageDraw.Draw(picture).rectangle((50, 20, 150, 120), (80 + i * 4, 100, 90))
        picture.save(folder / f"{i:03}.jpg", icc_profile=profile)
    uid = studio.create("personal", folder)
    order = act(uid, "open")["itemOrder"]
    table = (
        "SKU,色号,规格,角度,渠道\n0001,03,L,正面,详情页\n0001,03,L,侧面,详情页\n1,03,L,侧面,详情页"
    )
    lines = [r["raw"] for r in preview({"kind": "product", "text": table})["items"]]
    args = {
        "indices": [4, 5],
        "revision": 0,
        "itemOrder": order,
        "lines": lines[:2],
        "light": "day",
        "material": "matte",
        "target": "surface",
        "radius": 0.08,
        "points": [[0.5, 0.5], [0.5, 0.5]],
    }

    def check(**override):
        return act(uid, "productProof", **(args | override))

    proof = check()
    versions = [
        {"line": lines[k], "version": r["version"], "index": r["index"]}
        for k, r in enumerate(proof["rows"])
    ]

    def verify_points(records):
        return act(uid, "productMarks", revision=0, itemOrder=order, proofs=records)

    assert verify_points(versions)["verified"] == 2
    for changed in (
        [],
        versions * 2,
        [None],
        [versions[0] | {"index": True}],
        [versions[0], versions[1] | {"line": lines[2]}],
        [versions[0] | {"version": "bad"}],
    ):
        with pytest.raises(ValueError):
            verify_points(changed)
    assert proof["difference"]["mean"] > 0
    assert len(proof["difference"]["cells"]) == 4
    assert proof["rows"][0]["edge"]["box"] and not proof["rows"][0]["edge"]["touches"]
    assert check(reference=proof["reference"], stamp=proof["stamp"]) == proof
    with pytest.raises(ValueError, match="对照"):
        check(detail=True)
    patches = check(detail=True, stamp=proof["stamp"])["details"]
    assert patches[1]["source"] == [100, 70, 200, 140] and patches[1]["size"] == [192, 140]
    assert check(indices=[4, 6], reference=proof["reference"])["stamp"] != proof["stamp"]
    for bad in [
        {"indices": [4, 4]},
        {"indices": [4, 4, 5]},
        {"lines": lines[::2]},
        {"lines": [lines[0]] * 2},
        {"points": [[0, 1], [True, 0.5]]},
        {"points": [[1.1, 0], [0, 0]]},
        {"radius": 0},
        {"itemOrder": "stale"},
        {"revision": True},
        {"reference": proof["reference"], "light": "flash"},
        {"stamp": proof["stamp"], "indices": [4, 6]},
    ]:
        with pytest.raises(ValueError):
            check(**bad)
    for other in [
        {"indices": [4, 7]},
        {"material": "gloss"},
        {"light": "mixed"},
        {"points": [[0.1, 0.12], [0.5, 0.5]]},
    ]:
        assert check(**other)["difference"] is None
    assert check(material="glass")["rows"][1]["edge"]["box"] is None
    Image.new("RGB", (180, 190)).save(folder / "004.jpg")
    with pytest.raises(ValueError, match="原片"):
        check(reference=proof["reference"])


def test_night_decode_releases_project_lock_and_rejects_late_result(folder, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from pixcull import studio_edit

    uid, q = _sky(folder)
    q.update(points=[[0.5, 0.3], [0.5, 0.75]], indices=[0])
    original = studio_edit._decode
    entered, release = Event(), Event()

    def delayed(path):
        entered.set()
        assert release.wait(6)
        return original(path)

    monkeypatch.setattr(studio_edit, "_decode", delayed)
    with ThreadPoolExecutor(max_workers=2) as workers:
        pending = workers.submit(act, uid, "nightLoupe", **q)
        try:
            assert entered.wait(3)
            update = workers.submit(act, uid, "manual", revision=0, indices=[1], value="keep")
            assert update.result(timeout=2)["revision"] == 1
        finally:
            release.set()
        with pytest.raises(ValueError, match="项目已变化"):
            pending.result(timeout=3)


@pytest.mark.parametrize("turns", range(4))
@pytest.mark.parametrize("mirror", [True, False])
@pytest.mark.parametrize("straighten", [0, 6])
def test_product_mark_points_back_to_original_after_transform(tmp_path, turns, mirror, straighten):
    import base64
    import io

    import numpy as np

    from pixcull.studio_product import detail

    # The first two source channels are a native pixel coordinate grid.
    y, x = np.mgrid[0:140, 0:220]
    path = tmp_path / "grid.png"
    Image.fromarray(np.stack((x, y, x * 0), axis=-1).astype("uint8")).save(path)
    recipe = {
        "rotate": turns,
        "mirror": mirror,
        "straighten": straighten,
        "aspect": "1:1",
        "x": 40,
        "y": -30,
    }
    for point in ([0.3, 0.7], [0, 1], [1, 0]):
        proof = detail(path, recipe, point)
        with Image.open(io.BytesIO(base64.b64decode(proof["image"]))) as patch:
            sample = patch.getpixel(tuple(proof["mark"]))[:2]
            base, dx, dy = np.asarray(proof["axes"])
            for x, y in ((3, 4), (patch.width - 5, patch.height - 6), tuple(proof["mark"])):
                position = base + x * dx + y * dy
                assert position == pytest.approx(
                    patch.getpixel((x, y))[:2], abs=0.75 if straighten else 0
                )
        assert proof["source"][:2] == pytest.approx(sample, abs=0.75 if straighten else 0)
        assert proof["source"][2:] == [220, 140]


@pytest.mark.parametrize("rotate", range(4))
@pytest.mark.parametrize("mirror", [False, True])
@pytest.mark.parametrize("straighten", [0, 7])
def test_mapped_tone_excludes_outside_pixels_and_preserves_source_location(
    tmp_path, rotate, mirror, straighten
):
    import numpy as np

    from pixcull.studio_edit import tone_proof

    path = tmp_path / "swatch.png"
    # Noncentral marked region against saturated white. Sampling its bounding
    # box after straightening would pull the background into the reading.
    pixels = np.full((320, 400, 3), 255, np.uint8)
    pixels[112:176, 188:268] = (40, 80, 120)
    Image.fromarray(pixels).save(path)
    rect = [0.47, 0.35, 0.67, 0.55]
    recipe = {
        "rotate": rotate,
        "mirror": mirror,
        "aspect": "1:1",
        "straighten": straighten,
        "exposure": 0.5,
    }
    measured = tone_proof(path, recipe, rect, basis="oriented-original")
    assert len(measured["polygon"]) == 4
    assert measured["before"]["count"] == pytest.approx(5120, abs=6)
    assert measured["before"]["rgb"] == pytest.approx([40, 80, 120], abs=2)
    assert measured["before"]["clipped"] == 0
    assert measured["after"]["luma"] > measured["before"]["luma"]
    assert measured["after"]["count"] == measured["before"]["count"]
    if not straighten:
        assert measured["before"]["count"] == 5120
        assert measured["before"]["rgb"] == [40, 80, 120]


@pytest.mark.parametrize("kind", ["JPEG", "PNG", "TIFF16"])
def test_tone_reads_transformed_export_not_frame_at_old_coordinates(folder, kind):
    import numpy as np

    uid_path = folder / "004.jpg"
    pixels = np.full((320, 480, 3), 30, np.uint8)
    pixels[80:220, 240:360] = (50, 150, 100)
    Image.fromarray(pixels).save(uid_path, quality=99, subsampling=0)
    uid = studio.create("personal", folder)
    recipe = {"aspect": "1:1", "x": 60, "rotate": 1, "mirror": True, "y": 50, "straighten": 4}
    act(uid, "edit", revision=0, indices=[4], value=recipe)
    view = act(uid, "open")
    query = {
        "indices": [4],
        "revision": 1,
        "itemOrder": view["itemOrder"],
        "basis": "oriented-original",
        "rect": [0.55, 0.35, 0.65, 0.50],
    }
    proof = act(uid, "toneProof", **query)
    output = act(uid, "export", revision=1, indices=[4], kind=kind, side=208, secondSide=128)
    for variant, side in enumerate([208, 128]):
        opts = dict(query, batch=output["recentExport"]["batch"], variant=variant)
        result = act(uid, "outputTone", **opts)
        assert result["polygon"] == proof["polygon"]
        assert result["size"] == [side, side]
        assert result["rgb"] == pytest.approx([50, 150, 100], abs=4)
        assert result["black"] == result["clipped"] == 0
        for bad in ({"basis": "preview"}, {"basis": None}, {"rect": [0.02, 0.1, 0.42, 0.9]}):
            with pytest.raises(ValueError, match="裁切|构图"):
                act(uid, "outputTone", **(opts | bad))
    assert act(uid, "open")["revision"] == 1


def test_tone_frame_uses_oriented_jpeg_grid_and_rejects_ambiguous_tiff(tmp_path):
    import numpy as np

    from pixcull.studio_edit import tone_proof

    pixels = np.full((180, 300, 3), 40, np.uint8)
    pixels[56:120, 155:207] = [67, 193, 98]
    exif = Image.Exif()
    exif[274] = 6
    photo = tmp_path / "turn.jpg"
    Image.fromarray(pixels).save(photo, exif=exif, quality=99, subsampling=0)
    recipe = {"rotate": 3, "mirror": True, "aspect": "1:1", "straighten": -3}
    # EXIF 6 turns an on-disk horizontal photo into a 180 by 300 portrait.
    rect = [0.4, 0.54, 0.6, 0.65]
    result = tone_proof(photo, recipe, rect, basis="oriented-original")
    assert result["before"]["rgb"] == pytest.approx([67, 193, 98], abs=3)
    tiff = tmp_path / "turn.tiff"
    Image.fromarray(pixels).save(tiff, exif=exif)
    with pytest.raises(ValueError, match="方向"):
        tone_proof(tiff, recipe, rect, basis="oriented-original")


@pytest.mark.parametrize("kind", ["JPEG", "PNG", "TIFF", "TIFF16"])
def test_output_tone_p3_keeps_native_codes_and_rejects_missing_profile(folder, kind):
    import numpy as np
    import tifffile

    from pixcull.studio_edit import _delivered_pixels

    if not Path("/System/Library/ColorSync/Profiles/Display P3.icc").is_file():
        pytest.skip("macOS Display P3 profile required")
    Image.new("RGB", (220, 160), (245, 62, 8)).save(folder / "004.jpg", quality=99)
    uid = studio.create("personal", folder)
    view = act(uid, "open")
    act(uid, "edit", revision=0, indices=[4], value={"rotate": 1, "mirror": True, "straighten": 3})
    res = act(uid, "export", revision=1, indices=[4], kind=kind, side=142, output={"space": "P3"})
    query = {
        "indices": [4],
        "itemOrder": view["itemOrder"],
        "revision": 1,
        "rect": [0.35, 0.35, 0.65, 0.65],
        "basis": "oriented-original",
        "batch": res["recentExport"]["batch"],
        "variant": 0,
    }
    proof = act(uid, "outputTone", **query)
    assert proof["space"] == "P3" and proof["polygon"]
    import base64
    import io

    loupe = act(uid, "outputTone", **query, edgePoint=4)["detail"]
    with Image.open(io.BytesIO(base64.b64decode(loupe["image"]))) as patch:
        assert (
            patch.info["icc_profile"]
            == Path("/System/Library/ColorSync/Profiles/Display P3.icc").read_bytes()
        )
        assert patch.size == tuple(proof["size"])
    target = Path(res["directory"]) / res["mapping"]["004.jpg"]
    if kind == "TIFF16":
        native = tifffile.imread(target)[50, 50] / 257
        assert any(native != np.round(native))
    else:
        with Image.open(target) as image:
            native = image.getpixel((50, 50))
    assert np.allclose(proof["rgb"], native, atol=0.01)
    assert proof["luma"] == pytest.approx(np.dot(native, [0.22897456, 0.69173852, 0.07928692]))
    Image.new("RGB", (80, 60)).save(target)
    with pytest.raises(ValueError, match="配置"):
        _delivered_pixels(target, "P3")
    with pytest.raises(ValueError, match="成品已变更"):
        act(uid, "outputTone", **query)


def _product_delivery(
    folder, lines="001,03,L,正面,目录\n002,08,L,侧面,目录", kind="PNG", white=False
):
    from pixcull.studio_shots import preview

    uid = studio.create("personal", folder)
    rows = preview({"kind": "product", "text": "SKU,色号,规格,角度,渠道\n" + lines})["items"]
    args = {
        "text": "\n".join(r["raw"] for r in rows),
        "links": [[i] for i in range(len(rows))],
        "limit": len(rows),
        "revision": 0,
    }
    plan = act(uid, "briefPlan", **args)
    view = act(uid, "briefApply", **args, confirm=True, token=plan["token"])
    channels = [{"channel": "目录", "side": 64, "kind": kind, "white": white}]
    params = {"revision": 1, "itemOrder": view["itemOrder"], "channels": channels}

    def send(action, **extra):
        return act(uid, "order" + action, **(params | extra))

    result = send("Preview")
    params["stamp"] = result["stamp"]
    return uid, send, result


@pytest.mark.parametrize("kind", ["PNG", "JPEG", "TIFF16"])
def test_product_order_restart_and_review(folder, kind, monkeypatch):
    from pixcull import studio_orders

    uid, send, preview = _product_delivery(folder, kind=kind)
    assert preview["ready"] and not preview["started"]
    assert not send("Status")["found"]
    with pytest.raises(ValueError, match="确认"):
        send("Start")
    start = send("Start", confirm=True)
    root = Path(start["directory"])
    assert not list(root.iterdir())
    original = studio_orders.os.link

    def interrupted(src, dst):
        original(src, dst)
        raise OSError("interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(studio_orders.os, "link", interrupted)
        with pytest.raises(OSError, match="interrupted"):
            send("Step", done=0)
    first = root / preview["rows"][0]["file"]
    inode = first.stat().st_ino
    assert send("Status")["done"] == 0
    assert send("Step", done=0)["done"] == 1 and first.stat().st_ino == inode
    with pytest.raises(ValueError, match="进度"):
        send("Step", done=0)
    with pytest.raises(ValueError, match="续做"):
        send("Verify")
    assert send("Step", done=1)["done"] == 2
    audit = send("Verify")
    assert audit["clean"] and not audit["approved"]
    assert audit["rows"][0]["size"] == [64, 48]
    with pytest.raises(ValueError, match="人工"):
        send("Approve", audit="old", confirm=True)
    assert send("Approve", audit=audit["audit"], confirm=True)["approved"]
    assert send("Verify")["approved"]
    assert act(uid, "open")["revision"] == 1
    first.write_bytes((root / preview["rows"][1]["file"]).read_bytes())
    (root / "extra.jpg").write_bytes(b"extra")
    changed = send("Verify")
    assert not changed["clean"] and not changed["approved"] and changed["extras"] == ["extra.jpg"]
    assert {"SKU错配", "色号错配", "角度错配", "文件已替换"} <= set(changed["rows"][0]["issues"])
    with pytest.raises(ValueError, match="例外"):
        send("Approve", confirm=True, audit=audit["audit"])
    first.unlink()
    assert "链接或缺件" in send("Verify")["rows"][0]["issues"]


@pytest.mark.parametrize(
    "lines",
    [
        "CON,03,L,前,目录",
        "a/b,03,L,前,目录",
        "a／b,03,L,前,目录",
        "a,03,L,前,目录\nA,03,L,前,目录",
        "a-b,c,L,前,目录\na,b-c,L,前,目录",
        "长" * 56 + "," + "色" * 40 + ",L,前,目录",
    ],
)
def test_product_order_blocks_ambiguous_names_before_writing(folder, lines):
    uid, send, preview = _product_delivery(folder, lines)
    assert not preview["ready"] and preview["rows"][0]["issues"]
    with pytest.raises(ValueError):
        send("Start", confirm=True)
    assert not list(studio._project(uid).glob("order-*"))


def test_product_order_never_overwrites_and_checks_white_corners(folder):
    uid, send, preview = _product_delivery(folder, white=True)
    with pytest.raises(ValueError):
        send("Start", confirm=True, stamp="invalid")
    with pytest.raises(ValueError):
        send("Preview", channels=[])
    root = Path(send("Start", confirm=True)["directory"])
    first = root / preview["rows"][0]["file"]
    first.write_bytes(b"untouched")
    with pytest.raises(ValueError, match="未覆盖"):
        send("Step", done=0)
    assert first.read_bytes() == b"untouched"
    first.unlink()
    first.symlink_to(folder / "000.jpg")
    with pytest.raises(ValueError, match="链接"):
        send("Step", done=0)
    first.unlink()
    send("Step", done=0)
    send("Step", done=1)
    audit = send("Verify")
    assert "白底四角低于 245" in audit["rows"][0]["issues"]
    Image.new("RGB", (70, 90), "white").save(first)
    assert {"尺寸不符", "ICC 不符"} <= set(send("Verify")["rows"][0]["issues"])
    act(uid, "edit", revision=1, indices=[0], value={"mirror": True})
    with pytest.raises(ValueError, match="重新核对"):
        send("Verify", revision=2)


def test_product_order_revision_change_while_rendering(folder, monkeypatch):
    uid, send, _ = _product_delivery(folder)
    root = Path(send("Start", confirm=True)["directory"])
    from pixcull import studio_edit

    render = studio_edit.export

    def raced(*args):
        result = render(*args)
        act(uid, "edit", revision=1, indices=[1], value={"rotate": 1})
        return result

    monkeypatch.setattr(studio_edit, "export", raced)
    with pytest.raises(ValueError, match="项目已变化"):
        send("Step", done=0)
    assert not list(root.iterdir())


def test_architecture_orders_scope_privacy_and_delivery_copy(folder):
    from pixcull.studio_shots import preview

    uid = studio.create("personal", folder)
    inputs = "楼层,房间,机位,朝向,时段,用途\n2F,书房,01,东,日落,楼盘\n1F,书房,01,东,白天,楼盘\n1F,客厅,02,西,白天,档案"
    rows = preview({"kind": "space", "text": inputs})["items"]
    args = {
        "text": "\n".join(r["raw"] for r in rows),
        "links": [[0], [1], [2]],
        "limit": 3,
        "revision": 0,
    }
    plan = act(uid, "briefPlan", **args)
    view = act(uid, "briefApply", **args, confirm=True, token=plan["token"])
    channels = [{"channel": "楼盘", "side": 64, "kind": "JPEG", "white": False}]
    params = {
        "revision": 1,
        "itemOrder": view["itemOrder"],
        "channels": channels,
        "audience": "A1",
        "purpose": "楼盘",
        "sequence": "room",
    }

    def send(action, **extra):
        return act(uid, "order" + action, **(params | extra))

    with pytest.raises(ValueError, match="隐私复核"):
        act(uid, "export", revision=1, indices=[0, 1, 2], kind="JPEG", side=64)
    result = send("Preview")
    assert [r["i"] for r in result["rows"]] == [1, 0]
    assert result["rows"][0]["file"] == "view-0001.jpg"
    assert send("Preview", audience="B2")["stamp"] != result["stamp"]
    assert send("Preview", sequence="sheet")["stamp"] != result["stamp"]
    with pytest.raises(ValueError):
        send("Preview", purpose="档案")
    params["stamp"] = result["stamp"]
    start = send("Start", confirm=True)
    for done in (0, 1):
        send("Step", done=done)
    audit = send("Verify")
    assert audit["clean"] and not audit["approved"]
    with pytest.raises(ValueError, match="隐私"):
        send("Approve", confirm=True, audit=audit["audit"])
    checks = [
        {
            "digest": r["digest"],
            "file": r["file"],
            "mirror": True,
            "screen": True,
            "number": True,
            "private": True,
        }
        for r in audit["rows"]
    ]
    with pytest.raises(ValueError, match="隐私"):
        send("Approve", confirm=True, audit=audit["audit"], checks=checks[::-1])
    approved = send("Approve", confirm=True, audit=audit["audit"], checks=checks)
    public = Path(approved["reviewedDirectory"])
    draft = Path(start["directory"])
    assert public != draft and send("Verify")["approved"]
    retry = send("Approve", confirm=True, audit=audit["audit"], checks=checks)
    assert retry["reviewedDirectory"] == str(public)
    (public / "view-0001.jpg").write_bytes(b"changed")
    with pytest.raises(ValueError, match="重新回读"):
        send("Approve", confirm=True, audit=audit["audit"], checks=checks)
    assert list(public.parent.parent.glob("reviewed-*")) == [public.parent]
    revoked = send("Verify")
    assert revoked["clean"] and not revoked["approved"] and revoked["reviewChanged"]
    with pytest.raises(ValueError):
        send("Approve", audience="B2", confirm=True, audit=audit["audit"], checks=checks)
    assert act(uid, "open")["revision"] == 1


@pytest.mark.parametrize("order,cleared", [("oldest", 0), ("recent", 1)])
def test_thumbnail_policy_reclaims_by_explicit_order(order, cleared):
    from pixcull.studio_thumbnails import ThumbnailPool

    cache = ThumbnailPool()
    cache.control("p", {"action": "thumbPolicy", "mib": 1, "parallel": 1, "order": order})
    calls = []

    def render(key):
        calls.append(key)
        return bytes(480 * 1024)

    for k in (0, 1, 0, 2):
        cache.get("p", k, lambda key=k: render(key))
    assert calls == [0, 1, 2]
    cache.get("p", cleared, lambda: render(cleared))
    assert calls == [0, 1, 2, cleared]
    assert cache.control("p", {"action": "thumbStatus"})["bytes"] <= 1024**2


def test_thumbnail_project_clear_preserves_sources_and_pending_state(folder):
    uid = studio.create("personal", folder)
    second = studio.create("personal", folder, fresh=True)
    before = {f: f.read_bytes() for f in folder.iterdir()}
    for project in (uid, second):
        act(project, "manual", indices=[1], value="keep", revision=0)
        studio.image(project, 0, False)
    state = studio._project(uid) / "state.json"
    saved = state.read_bytes()
    with pytest.raises(ValueError, match="确认"):
        act(uid, "thumbClear")
    with pytest.raises(ValueError, match="有效"):
        act(uid, "thumbPolicy", mib=True, parallel=1, order="recent")
    assert act(uid, "thumbClear", confirm=True)["count"] == 0
    assert act(second, "thumbStatus")["count"] == 1
    act(uid, "thumbPolicy", mib=0, order="oldest", parallel=1)
    assert studio.image(uid, 0, False)
    assert not act(uid, "thumbStatus")["bytes"]
    assert state.read_bytes() == saved
    assert before == {f: f.read_bytes() for f in folder.iterdir()}


def test_thumbnail_queue_timeout_cancel_and_reconnect(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from pixcull import studio_thumbnails
    from pixcull.studio_resources import Budget
    from pixcull.studio_thumbnails import ThumbnailPool

    # Exercise the per-project limit while the shared budget has spare lanes.
    monkeypatch.setattr("pixcull.studio_resources.os.cpu_count", lambda: 8)
    monkeypatch.setattr(studio_thumbnails, "budget", Budget(lambda: (0, 1)))
    cache = ThumbnailPool(timeout=0.1)
    cache.control("p", {"action": "thumbPolicy", "mib": 1, "parallel": 1, "order": "recent"})
    entered, release = Event(), Event()

    def delayed():
        entered.set()
        assert release.wait(timeout=4)
        return b"late"

    with ThreadPoolExecutor(2) as workers:
        pending = workers.submit(cache.get, "p", 1, delayed)
        assert entered.wait(timeout=2)
        try:
            with pytest.raises(ValueError, match="超时"):
                cache.get("p", 2, lambda: b"unexpected")
            assert cache.get("q", 1, lambda: b"ok") == b"ok"
            cache.control("p", {"action": "thumbCancel"})
        finally:
            release.set()
        with pytest.raises(ValueError, match="取消"):
            pending.result()
    assert not cache.control("p", {"action": "thumbStatus"})["count"]

    def disconnected():
        raise OSError("offline")

    with pytest.raises(OSError):
        cache.get("p", 1, disconnected)
    assert cache.get("p", 1, lambda: b"fresh") == b"fresh"
    assert not cache.control("p", {"action": "thumbStatus"})["active"]


def _portable_sample(folder):
    uid = studio.create("personal", folder)
    act(uid, "manual", value="keep", indices=[0], revision=0)
    act(uid, "edit", value={"saturation": 10.0}, indices=[1], revision=1)
    act(uid, "label", value="Blue", indices=[2], revision=2)
    act(uid, "label", value="⚑", indices=[2], revision=3)
    raw = act(uid, "catalogExport", revision=4)["snapshot"]
    assert str(folder) not in raw and uid not in raw and "root" not in raw
    return uid, raw


def test_catalog_read_only_review_restore_undo_and_mismatch(folder):
    import json

    uid, raw = _portable_sample(folder)
    assert not act(uid, "catalogReview", revision=4, snapshot=raw)["stamp"]
    new = studio.create("personal", folder, fresh=True)
    options = {"revision": 0, "snapshot": raw}
    report = act(new, "catalogReview", **options)
    assert report["decisions"] == report["marks"] == report["edits"] == 1
    body = json.loads(raw)
    body["entries"][2]["recipe"] = {"private": "hidden"}
    body["entries"][3]["manual"] = "invalid"
    result = act(new, "catalogReview", revision=0, snapshot=json.dumps(body))
    assert len(result["issues"]) == 3 and not result["stamp"]
    with pytest.raises(ValueError, match="未恢复"):
        act(
            new,
            "catalogApply",
            revision=0,
            snapshot=json.dumps(body),
            confirm=True,
            stamp=report["stamp"],
        )
    with pytest.raises(ValueError, match="未恢复"):
        act(new, "catalogApply", **options, stamp=report["stamp"])
    restored = act(new, "catalogApply", **options, stamp=report["stamp"], confirm=True)
    assert restored["revision"] == 1 and restored["canUndo"]
    state = studio._load(studio._project(new) / "state.json")
    assert state["manual"] == {"0": "keep"} and state["labels"] == {"2": "Blue"}
    assert state["edits"] == {"1": {"saturation": 10.0}} and state["reviewFlags"] == {"2": "⚑"}
    with pytest.raises(ValueError):
        act(new, "catalogApply", **options, stamp=report["stamp"], confirm=True)
    act(new, "undo", revision=1)
    state = studio._load(studio._project(new) / "state.json")
    assert not any(state[k] for k in ("manual", "labels", "reviewFlags", "edits"))
    assert act(uid, "open")["revision"] == 4


@pytest.mark.parametrize("step", ["create", "write", "flush", "fsync", "read", "short", "replace"])
def test_catalog_disk_full_keeps_original_state_and_retry(folder, monkeypatch, step):
    import errno

    from pixcull import studio_portable

    uid, raw = _portable_sample(folder)
    new = studio.create("personal", folder, fresh=True)
    options = {"revision": 0, "snapshot": raw}
    report = act(new, "catalogReview", **options)
    target = studio._project(new)
    before = (target / "state.json").read_bytes()

    def fail(*_):
        raise OSError(errno.ENOSPC, "disk full")

    with monkeypatch.context() as patch:
        temporary = studio_portable.tempfile.NamedTemporaryFile
        read = Path.read_bytes

        def partial(*args, **kwargs):
            f = temporary(*args, **kwargs)
            if step == "write":
                write = f.write

                def short_write(data):
                    write(data[:13])
                    fail()

                f.write = short_write
            else:
                f.flush = fail
            return f

        def check(path):
            if path.name.startswith(".migrate-"):
                if step == "read":
                    fail()
                return read(path)[:-1]
            return read(path)

        if step == "create":
            patch.setattr(studio_portable.tempfile, "NamedTemporaryFile", lambda **kw: fail())
        elif step in {"write", "flush"}:
            patch.setattr(studio_portable.tempfile, "NamedTemporaryFile", partial)
        elif step in {"read", "short"}:
            patch.setattr(Path, "read_bytes", check)
        else:
            patch.setattr(studio_portable.os, step, fail)
        with pytest.raises(ValueError if step == "short" else OSError):
            act(new, "catalogApply", **options, stamp=report["stamp"], confirm=True)
    assert (target / "state.json").read_bytes() == before and not list(target.glob(".migrate-*"))
    assert act(new, "catalogApply", **options, stamp=report["stamp"], confirm=True)["revision"] == 1
    assert act(uid, "open")["revision"] == 4


def test_catalog_no_same_name_substitution_or_concurrent_migration(folder, monkeypatch):
    import os

    from pixcull import studio_portable

    _, raw = _portable_sample(folder)
    uid = studio.create("personal", folder, fresh=True)
    src = folder / "000.jpg"
    st = src.stat()
    content = src.read_bytes()
    src.write_bytes(content[:-1] + bytes([content[-1] ^ 1]))
    os.utime(src, ns=(st.st_atime_ns, st.st_mtime_ns))
    opts = {"snapshot": raw, "revision": 0}
    result = act(uid, "catalogReview", **opts)
    assert not result["stamp"] and "内容不同" in str(result["issues"])
    src.write_bytes(content)
    os.utime(src, ns=(st.st_atime_ns, st.st_mtime_ns))
    report = act(uid, "catalogReview", **opts)
    original = studio_portable.digest

    def changed(path):
        monkeypatch.setattr(studio_portable, "digest", original)
        act(uid, "manual", indices=[1], value="maybe", revision=0)
        return original(path)

    monkeypatch.setattr(studio_portable, "digest", changed)
    with pytest.raises(ValueError):
        act(uid, "catalogApply", **opts, confirm=True, stamp=report["stamp"])
    assert act(uid, "open")["rows"][1]["manual"] == "maybe"


@pytest.mark.skipif(__import__("os").name != "posix", reason="POSIX project directory lock")
@pytest.mark.parametrize("phase", ["staged", "published"])
def test_catalog_process_crash_and_concurrent_edits(folder, phase):
    """A second process may inspect the committed state but cannot overwrite it."""
    import json
    import subprocess
    import sys
    import time

    _, raw = _portable_sample(folder)
    uid = studio.create("personal", folder, fresh=True)
    opts = {"revision": 0, "snapshot": raw}
    stamp = act(uid, "catalogReview", **opts)["stamp"]
    base = studio._base()
    spec = base / "request.json"
    spec.write_text(
        json.dumps(dict(opts, id=uid, stamp=stamp, confirm=True, action="catalogApply"))
    )
    worker = """
import json, os, sys, time
from pathlib import Path
from pixcull import studio, studio_portable
spec, phase = Path(sys.argv[1]), sys.argv[2]
studio._base = lambda: spec.parent
publish = os.replace
def interrupted(src, dst):
    if phase == 'published':
        publish(src, dst)
    (spec.parent / 'inside').touch()
    for _ in range(600):
        if (spec.parent / 'crash').exists():
            os._exit(73)
        time.sleep(.05)
    os._exit(74)
studio_portable.os.replace = interrupted
studio.command(json.loads(spec.read_text()))
"""
    proc = subprocess.Popen([sys.executable, "-c", worker, str(spec), phase])
    try:
        end = time.monotonic() + 35
        while not (base / "inside").exists():
            assert proc.poll() is None and time.monotonic() < end
            time.sleep(0.05)
        current = act(uid, "open")
        assert current["revision"] == int(phase == "published")
        with pytest.raises(ValueError, match="另一个工作台"):
            act(uid, "manual", revision=current["revision"], indices=[0], value="cull")
        if phase == "staged":
            with pytest.raises(ValueError, match="另一个工作台"):
                act(uid, "catalogApply", **opts, stamp=stamp, confirm=True)
    finally:
        (base / "crash").touch()
        proc.wait(timeout=35)
    assert proc.returncode == 73
    if phase == "staged":
        assert not act(uid, "open")["rows"][0].get("manual")
        act(uid, "catalogApply", **opts, stamp=stamp, confirm=True)
    with pytest.raises(ValueError):
        act(uid, "catalogApply", **opts, stamp=stamp, confirm=True)
    state = studio._load(studio._project(uid) / "state.json")
    assert state["revision"] == 1 and state["manual"] == {"0": "keep"}
    assert state["labels"] == {"2": "Blue"} and state["reviewFlags"] == {"2": "⚑"}
    assert state["edits"] == {"1": {"saturation": 10.0}}
    act(uid, "undo", revision=1)
    assert not act(uid, "open")["rows"][0].get("manual")


def test_catalog_offline_comparison_reports_invalid_fields_without_opening_media(folder):
    uid, _ = _portable_sample(folder)
    target = studio.create("personal", folder, fresh=True)
    folder.rename(folder.with_name("offline"))
    original = studio._project(uid) / "state.json"
    current = studio._project(target) / "state.json"
    options = {"revision": 0, "prior": uid, "priorRevision": 4}
    before = original.read_bytes(), current.read_bytes()
    report = act(target, "catalogCompare", **options)
    assert [r["old"] for r in report["differences"]] == [1, 2, 3]
    assert "保留" in str(report) and "配方" in str(report) and "Blue" in str(report)
    assert not report["issues"] and (original.read_bytes(), current.read_bytes()) == before
    state = studio._load(original)
    state.update(
        manual={"0": []},
        labels={"0": "private"},
        edits={"1": {"raw": "private"}},
        reviewFlags={"0": {}, "80": "clear"},
    )
    studio._write(original, studio._json(state))
    damaged = original.read_bytes()
    report = act(target, "catalogCompare", **options)
    assert len(report["issues"]) == 5
    assert all(path not in str(report) for path in ("private", str(folder), uid, "000.jpg"))
    assert damaged == original.read_bytes() and before[1] == current.read_bytes()
    for change in [
        {"priorRevision": 3},
        {"revision": True},
        {"prior": "../invalid"},
        {"prior": target},
    ]:
        with pytest.raises(ValueError):
            act(target, "catalogCompare", **(options | change))


def test_catalog_duplicate_keys_and_non_finite_values_cannot_confirm(folder):
    _, raw = _portable_sample(folder)
    uid = studio.create("personal", folder, fresh=True)
    for value in ['"hash":"another"', '"unknown":NaN', '"unknown":Infinity']:
        with pytest.raises(ValueError, match="损坏"):
            act(uid, "catalogReview", revision=0, snapshot="{" + value + "," + raw[1:])
    assert act(uid, "open")["revision"] == 0


def test_output_loupe_reads_verified_native_edges_and_rejects_stale_variant(folder):
    import base64
    import io

    import numpy as np

    from pixcull.studio_edit import _decode

    pixels = np.zeros((360, 480, 3), np.uint8)
    pixels[:, :, 0] = np.arange(480) % 250
    pixels[:, :, 1] = np.arange(360)[:, None] % 245
    pixels[:, :, 2] = 130
    # Narrow high-contrast lines make a wrong crop detectable.
    pixels[::3, 180:206] = 255
    Image.fromarray(pixels).save(folder / "004.jpg", quality=99, subsampling=0)
    uid = studio.create("personal", folder)
    recipe = {"rotate": 1, "mirror": True, "straighten": -5, "aspect": "1:1", "y": 40}
    act(uid, "edit", revision=0, indices=[4], value=recipe)
    query = {
        "indices": [4],
        "revision": 1,
        "itemOrder": act(uid, "open")["itemOrder"],
        "rect": [0.36, 0.23, 0.74, 0.72],
        "basis": "oriented-original",
    }
    res = act(uid, "export", revision=1, indices=[4], kind="TIFF16", side=320, secondSide=110)
    query["batch"] = res["recentExport"]["batch"]
    for variant, item in enumerate(res["variants"]):
        query["variant"] = variant
        original = act(uid, "outputTone", **query)
        assert "detail" not in original
        target = Path(item["directory"]) / item["mapping"]["004.jpg"]
        native = _decode(target)
        corners = np.array(original["polygon"]) * original["size"]
        for point in range(9):
            result = act(uid, "outputTone", **query, edgePoint=point)
            crop = result.pop("detail")
            assert result == original
            row, col = divmod(point, 3)
            expected = (
                (2 - row) * ((2 - col) * corners[0] + col * corners[1])
                + row * ((2 - col) * corners[3] + col * corners[2])
            ) / 4
            assert crop["focus"] == np.floor(expected).astype(int).tolist()
            if point == 0:
                samples = crop["samples"]
                assert len(samples) == 9
            assert crop["samples"] == samples
            assert samples[point]["focus"] == crop["focus"]
            assert original["edgeCounts"] == [[s["limited"], s["pixels"]] for s in samples]
            px, py = crop["focus"]
            area = native[max(0, py - 16) : py + 17, max(0, px - 16) : px + 17]
            assert samples[point]["pixels"] == area.shape[0] * area.shape[1]
            assert samples[point]["limited"] == np.any((area == 65535) | (area == 0), axis=2).sum()
            x, y = crop["origin"]
            w, h = crop["size"]
            assert w == h == (110 if variant else 160)
            actual = Image.open(io.BytesIO(base64.b64decode(crop["image"])))
            assert np.array_equal(actual, np.rint(native[y : y + h, x : x + w] / 257))
    for bad in [True, 2.0, -1, 9, "1", [0]]:
        with pytest.raises(ValueError, match="位置"):
            act(uid, "outputTone", **query, edgePoint=bad)
    target.write_bytes(b"changed")
    with pytest.raises(ValueError, match="成品"):
        act(uid, "outputTone", **query, edgePoint=2)
    assert act(uid, "open")["revision"] == 1


def test_loupe_flags_native_codes_before_preview_rounding():
    import base64
    import io

    import numpy as np

    from pixcull.studio_edit import _edge_detail

    rgb = np.full((48, 280, 3), 65534, dtype=np.uint16)
    rgb[2, 0] = [1, 65000, 1]
    rgb[2, 1] = [0, 65000, 1]
    rgb[2, 2] = [65535, 65000, 1]
    rgb[2, 3] = [65535, 0, 1]
    polygon = np.array([[0, 0], [1, 0], [1, 1], [0, 1]])
    crop = _edge_detail(rgb, polygon, 0, "sRGB")
    assert crop["high"] == crop["low"] == 2 and crop["both"] == 1
    mask = np.array(Image.open(io.BytesIO(base64.b64decode(crop["limits"]))))
    assert mask.shape == (48, 160, 4)
    assert np.count_nonzero(mask[:, :, 3]) == 3 and not mask[2, 0, 3]
    assert len(set(map(tuple, mask[2, 1:4]))) == 3
    corner = _edge_detail(rgb, polygon, 8, "sRGB")
    assert corner["focus"] == [279, 47] and corner["origin"] == [120, 0]
    assert crop["samples"] == corner["samples"]
    assert crop["samples"][0] == {"focus": [0, 0], "pixels": 17**2, "limited": 3}
    assert crop["samples"][4]["pixels"] == 33**2
    assert not any(s["limited"] for s in crop["samples"][1:])


def test_sync_samples_include_reference_and_only_changed_target(folder):
    uid = studio.create("personal", folder)
    indices = list(range(14))
    act(uid, "edit", indices=[i for i in indices if i != 5], revision=0, value={"exposure": 0.4})
    args = {
        "indices": indices,
        "anchor": 3,
        "revision": 1,
        "fields": ["exposure"],
        "value": {"exposure": 0.4},
    }
    preview = act(uid, "syncPlan", **args)
    sample = [s["i"] for s in preview["samples"]]
    assert preview["changing"] == [5]
    assert {3, 5}.issubset(sample)
    assert sample == sorted(set(sample)) and len(sample) == 8
    assert act(uid, "syncPlan", **args) == preview
    extra = next(i for i in indices if i not in sample)
    retry = act(uid, "syncPlan", **args, recheck=extra)
    assert retry["token"] == preview["token"]
    assert len(retry["samples"]) == 8
    assert {3, 5, extra}.issubset({s["i"] for s in retry["samples"]})
    for bad in [True, 1.2, -1, 99, "3"]:
        with pytest.raises(ValueError, match="复核"):
            act(uid, "syncPlan", **args, recheck=bad)
    assert act(uid, "open")["revision"] == 1


def test_sync_sampling_preserves_distinct_orientations_and_risks():
    from pixcull.studio_sync import _samples

    rows = [
        {
            "i": i,
            "shape": {5: "portrait", 9: "square"}.get(i, "landscape"),
            "masked": i == 4,
            "cropped": i == 1,
            "raw": i == 11,
            "embedded": i == 7,
            "changed": i == 13,
        }
        for i in range(15)
    ]
    assert [s["i"] for s in _samples(rows, 3)] == [1, 3, 4, 5, 7, 9, 11, 13]


def test_night_variable_exposure_gaps_are_not_missing_frame_estimates(folder):
    uid, query = _sky(folder)
    query["settings"] = {
        str(i): {"role": "light", "temperature": None, "tracker": "off"} for i in range(4)
    }
    query.update(variable=True, idleLimit=5)
    data = act(uid, "nightPreview", **query)
    frame = data["rows"][2]
    assert frame["previous"] == 1 and frame["elapsed"] == 30
    assert frame["idle"] == 25 and frame["longIdle"] and frame["timing"] == "idle"
    assert frame["gap"] is None and not data["rows"][1]["longIdle"]
    query["idleLimit"] = 25
    assert not act(uid, "nightPreview", **query)["rows"][2]["longIdle"]
    with pytest.raises(ValueError, match="变化"):
        act(uid, "nightApply", **query, stamp=data["stamp"], confirm=True)
    for bad in (None, False, 86401, -1):
        with pytest.raises(ValueError, match="空档"):
            act(uid, "nightPreview", **(query | {"idleLimit": bad}))
    query.update(variable=False, idleLimit=4)
    fixed = act(uid, "nightPreview", **query)
    assert fixed["rows"][2]["gap"] == 2 and fixed["rows"][1]["longIdle"]
    assert act(uid, "open")["revision"] == 0


def test_night_isolated_peak_rejects_ambiguous_rotated_and_different_body(folder):
    for i, (x, orientation, camera) in enumerate(
        [(80, 1, "A"), (80, 1, "A"), (85, 1, "A"), (80, 3, "A"),
         (80, 1, "B"), (80, None, "A"), (80, 1, "A")]
    ):
        image = Image.new("RGB", (160, 160))
        image.putpixel((x, 80), (255, 255, 255))
        if i == 6:
            image.putpixel((74, 80), (255, 255, 255))
        exif = Image.Exif()
        exif[42033] = camera
        exif[37386] = 35
        if orientation:
            exif[274] = orientation
        image.save(folder / f"{i:03}.jpg", exif=exif, quality=100)
    uid = studio.create("personal", folder)
    query = {"itemOrder": act(uid, "open")["itemOrder"], "revision": 0}
    groups = act(uid, "nightPreview", **query, indices=list(range(7)), interval=10, mode="trail")
    basis = [r["coordinateGroup"] for r in groups["rows"]]
    assert basis[0] == basis[1] == basis[2] and basis[0] is not None
    assert basis[3] != basis[0] and basis[4] != basis[0] and basis[5] is None
    for i, verdict in enumerate(("fixed", "moving", "different", "different", "different", "uncertain"), 1):
        pair = act(uid, "nightLoupe", **query, indices=[0, i], points=[[.5, .5], [.2, .8]])
        other = pair["rows"][1]
        assert other["pointEvidence"] == verdict
        if verdict == "different":
            assert "peakDistance" not in other
        if i == 2:
            assert other["peakDistance"] == 5
    assert act(uid, "open")["revision"] == 0


def test_quiet_batch_uses_queue_and_disk_pause_keeps_draft(folder, monkeypatch):
    monkeypatch.setattr(studio.budget, "suspend_analysis", lambda _p: False)
    uid = studio.create("personal", folder)
    target = studio._project(uid) / "measurements"
    seen = []
    scans = []
    glob = Path.glob

    def scan(self, *args, **kw):
        if self == target:
            scans.append(1)
        return glob(self, *args, **kw)

    def measure(source):
        seen.append(source.name)
        return {"metrics": row([])}

    monkeypatch.setattr(Path, "glob", scan)
    monkeypatch.setattr(studio, "_measurement", measure)
    monkeypatch.setattr(studio, "disk_low", lambda p: False)
    info = act(uid, "thumbPolicy", mib=1, parallel=4, order="recent", mode="quiet")
    assert info["parallel"] == 4 and info["resources"]["limit"] == 1
    with pytest.raises(ValueError):
        act(uid, "thumbPolicy", mib=1, parallel=4, order="recent", mode="turbo")
    launch = act(uid, "start", revision=0, settings=DEFAULT | {"count": 3})
    for count in (2, 4, 6, 8):
        progress = act(uid, "step", task=launch["task"], adaptive=True)
        assert progress["done"] == count and 160 <= progress["restMs"] <= 2000
    assert len(scans) == 1
    (target / "2.json").unlink()
    assert act(uid, "step", task=launch["task"], adaptive=True)["done"] == 9
    assert len(scans) == 2 and seen[2] == seen[8]
    monkeypatch.setattr(studio, "disk_low", lambda p: True)
    paused = act(uid, "step", task=launch["task"], adaptive=True)
    assert paused["pauseReason"] == "disk" and paused["draft"]["count"] == 3
    assert paused["task"] is None and len(seen) == 10
    monkeypatch.setattr(studio, "disk_low", lambda p: False)
    resumed = run(uid, paused["revision"], **paused["draft"])
    assert resumed["done"] == 14 and len(seen) == 15 and len(set(seen)) == 14


def test_sync_locked_frames_mask_geometry_and_scope_revalidation(folder):
    Image.new("RGB", (40, 80)).save(folder / "003.jpg")
    uid = studio.create("personal", folder)
    mask = {"tool": "dodge", "x": 0.3, "y": 0.2, "rx": 0.1, "ry": 0.1, "amount": 50, "feather": 0.3}
    old = act(uid, "edit", indices=[2], revision=0, value={"temperature": -30})
    copied = act(uid, "edit", indices=[4], revision=old["revision"], value={"masks": [mask]})
    draft = {"masks": [mask], "temperature": 20, "contrast": 12}
    params = {
        "indices": [0, 1, 2, 3, 4],
        "anchor": 0,
        "revision": copied["revision"],
        "value": draft,
        "fields": ["temperature"],
        "locked": [2],
        "copyMasks": True,
    }
    report = act(uid, "syncPlan", **params)
    assert [s["i"] for s in report["skipped"]] == [3, 4]
    assert report["locked"] == [2] and report["changing"] == [0, 1]
    for invalid in ([0], [2, 2], [True], [5]):
        with pytest.raises(ValueError):
            act(uid, "syncPlan", **(params | {"locked": invalid}))
    with pytest.raises(ValueError):
        act(
            uid,
            "syncApply",
            **(params | {"locked": []}),
            token=report["token"],
            acknowledgedSkips=[3, 4],
        )
    merged = act(uid, "syncApply", **params, token=report["token"], acknowledgedSkips=[3, 4])
    assert merged["rows"][1]["recipe"] == {"temperature": 20, "masks": [mask]}
    assert merged["rows"][2]["recipe"] == {"temperature": -30}
    assert merged["rows"][3]["recipe"] == {}
    restored = act(uid, "undo", revision=merged["revision"])
    assert [r["recipe"] for r in restored["rows"]] == [r["recipe"] for r in copied["rows"]]


def test_studio_pressure_pauses_before_charge_and_resumes_same_draft(folder, monkeypatch):
    from pixcull.studio_resources import Budget

    now = [0]
    probe = [4, 1]
    gate = Budget(lambda: tuple(probe), lambda: now[0])
    monkeypatch.setattr(studio, "budget", gate)
    monkeypatch.setattr(studio, "disk_low", lambda p: False)
    uid = studio.create("personal", folder)
    gate.status("foreground")
    launch = act(uid, "start", revision=0, settings=DEFAULT | {"count": 3})
    now[0] = 16
    res = act(uid, "step", task=launch["task"], adaptive=True)
    assert res["pauseReason"] == "pressure" and res["draft"]["count"] == 3
    assert not studio._load(studio._project(uid) / "state.json")["charged"]
    probe[0] = 0
    now[0] = 35
    start = act(uid, "start", revision=res["revision"], settings=res["draft"])
    monkeypatch.setattr(studio, "_measurement", lambda _: {"metrics": row([])})
    assert act(uid, "step", task=start["task"], adaptive=True)["done"] == 12
    assert act(uid, "step", task=start["task"], adaptive=True)["applied"]


def test_night_alignment_relative_motion_corner_and_dark_reasons(folder):
    import numpy as np

    rng = np.random.default_rng(3)
    ref = rng.integers(10, 180, (420, 560), dtype=np.uint8)
    for i in range(3):
        tags = Image.Exif()
        tags.update(
            {274: 1, 42033: "body", 272: "Body", 37386: 35 if i < 2 else 50, 33434: 5, 34855: 800}
        )
        frame = ref.copy()
        if i:
            frame[:200] = np.roll(ref[:200], (3, 5), (0, 1))
            frame[200:] = np.roll(ref[200:], (0, 1), (0, 1))
        Image.fromarray(frame).save(folder / f"{i:03}.jpg", quality=99, exif=tags)
    uid = studio.create("personal", folder)
    q = {
        "revision": 0,
        "itemOrder": act(uid, "open")["itemOrder"],
        "indices": [0, 1],
        "points": [[0.5, 0.25], [0.5, 0.75]],
    }
    b = act(uid, "nightLoupe", **q)["rows"][1]
    assert b["relativeShift"] == {"dx": 4, "dy": 3, "distance": 5}
    assert [c["dy"] for c in b["cornerShift"]] == [3, 3, 0, 0]
    q["indices"] = [0, 2]
    b = act(uid, "nightLoupe", **q)["rows"][1]
    assert "relativeShift" not in b and "cornerShift" not in b
    light = {"role": "light", "temperature": 11, "tracker": "on"}
    settings = {
        "0": light,
        "1": dict(light, role="dark", temperature=14),
        "2": dict(light, role="dark", temperature=None),
    }
    result = act(
        uid,
        "nightPreview",
        **(q | {"indices": [0, 1, 2]}),
        mode="trail",
        interval=15,
        settings=settings,
    )
    first = result["rows"][0]
    assert not first["matches"]
    assert first["darkReview"] == [
        {"i": 1, "different": ["temperature"], "missing": []},
        {"i": 2, "different": ["focal"], "missing": ["temperature"]},
    ]


@pytest.mark.parametrize("action", ["nightLoupe", "productProof"])
def test_full_size_wait_rechecks_before_decoding(folder, monkeypatch, action):
    from contextlib import contextmanager

    from pixcull import studio_edit

    uid, q = _sky(folder)
    q.update(indices=[0, 1], points=[[0.5, 0.3], [0.5, 0.75]])
    seen = []

    @contextmanager
    def queued(project, *, large, deadline):
        assert large and deadline > 0 and project == studio._project(uid)
        seen.append(True)
        act(uid, "manual", indices=[1], revision=0, value="keep")
        yield

    monkeypatch.setattr(studio.budget, "slot", queued)
    monkeypatch.setattr(studio_edit, "_decode", lambda path: pytest.fail("obsolete input decoded"))
    with pytest.raises(ValueError, match="项目已变化"):
        act(uid, action, **q)
    assert seen and act(uid, "open")["rows"][1]["manual"] == "keep"


def test_shot_slate_blocks_gaps_unknowns_and_rechecks_other_boundaries(folder):
    from pixcull.studio_shots import preview

    uid, q = _sky(folder)
    line = preview({"kind": "product", "text": "SKU,色号,规格,角度,渠道\n0001,03,L,正面,详情页"})[
        "items"
    ][0]["raw"]
    args = {"revision": 0, "itemOrder": q["itemOrder"], "codes": ["0001", "0002"]}

    def plan(text):
        return act(uid, "shotSlate", **args, slate=text)["rows"]

    text = "1 2 0001\n3 3 #换卡\n4 4 0002"
    assert plan(text)[1] == {"first": 2, "last": 2, "skip": True, "code": "#换卡"}
    for bad in (
        "1 2 0001\n4 4 0002",
        "1 2 0001\n2 4 0001",
        "1 2 1",
        "1 2 0001\n\n3 4 0002",
        "1 999 0002",
        None,
    ):
        with pytest.raises(ValueError):
            plan(bad)
    with pytest.raises(ValueError, match="第 1 行漏扫.*第 2 行漏扫"):
        plan("1 1 ?\n2 3\n4 4 0002")
    bound = dict(**args, slate=text, slateRow=0, first=0, last=1, code="0001", line=line)
    proof = act(uid, "shotSegment", **bound)
    assert act(uid, "shotSegment", **bound, stamp=proof["stamp"], confirm=True) == proof
    for changed in (
        {"slateRow": True},
        {"slateRow": 1},
        {"slate": text.replace("0002", "0001")},
        {"last": 2},
    ):
        with pytest.raises(ValueError):
            act(uid, "shotSegment", **{**bound, **changed}, stamp=proof["stamp"], confirm=True)
    assert act(uid, "open")["revision"] == 0


def test_shot_slate_never_decodes_under_pressure_or_commits_during_source_change(
    folder, monkeypatch
):
    from pixcull import studio_field, studio_resources
    from pixcull.studio_shots import preview

    uid, q = _sky(folder)
    line = preview({"kind": "product", "text": "SKU,色号,规格,角度,渠道\n0001,03,L,正面,详情页"})[
        "items"
    ][0]["raw"]
    args = {
        "first": 0,
        "last": 1,
        "line": line,
        "code": "0001",
        "revision": 0,
        "itemOrder": q["itemOrder"],
    }
    with monkeypatch.context() as m:
        policy = studio_resources.Budget(probe=lambda: (0, 4))
        m.setattr(studio_resources, "budget", policy)
        m.setattr(studio_field, "RAW_EXTS", {".jpg"})
        m.setattr(studio_field, "describe", lambda _: pytest.fail("unexpected decode"))
        with pytest.raises(ValueError, match="RAW 解码前停止"):
            act(uid, "shotSegment", **args)
        assert policy._active == policy._large == 0
    original = studio_field.describe

    def replace(path):
        value = original(path)
        if path.name == "001.jpg":
            Image.new("RGB", (60, 60), "yellow").save(folder / "000.jpg")
        return value

    monkeypatch.setattr(studio_field, "describe", replace)
    with pytest.raises(ValueError, match="原片已变更"):
        act(uid, "shotSegment", **args)
    assert act(uid, "open")["revision"] == 0


def test_product_reference_resume_requires_same_subject_source_and_sample_not_prior_verdict(folder):
    from pixcull.studio_shots import preview

    rows = preview(
        {
            "kind": "product",
            "text": "SKU,色号,规格,角度,渠道\n0001,03,L,正面,目录\n0001,03,L,背面,目录",
        }
    )
    uid = studio.create("personal", folder)
    settings = {
        "itemOrder": act(uid, "open")["itemOrder"],
        "lines": [r["raw"] for r in rows["items"]],
        "light": "day",
        "material": "matte",
        "target": "grey",
        "radius": 0.08,
        "points": [[0.5, 0.5], [0.5, 0.5]],
        "indices": [1, 2],
        "revision": 0,
    }
    saved = act(uid, "productProof", **settings)
    key = saved["restoreKey"]
    act(uid, "edit", revision=0, indices=[2], value={"exposure": 1})
    settings.update(revision=1, restoreKey=key)
    current = act(uid, "productProof", **settings)
    assert current["restoreKey"] == key and current["stamp"] != saved["stamp"]
    assert current["difference"] is None
    for bad in (
        {"reference": saved["reference"]},
        {"target": "chart"},
        {"material": "glass"},
        {"light": "mixed"},
        {"points": [[0.1, 0.2], [0.5, 0.5]]},
        {"restoreKey": ""},
        {"indices": [3, 2]},
    ):
        with pytest.raises(ValueError, match="参考卡"):
            act(uid, "productProof", **(settings | bad))
    act(uid, "edit", revision=1, indices=[1], value={"exposure": 1})
    with pytest.raises(ValueError, match="参考卡"):
        act(uid, "productProof", **(settings | {"revision": 2}))


def test_product_white_background_vetoes_weak_silhouettes_and_preserves_corner_readings():
    import numpy as np

    from pixcull.studio_product import _product_edges

    clean = np.full((100, 130, 3), 255, dtype=np.uint8)
    clean[20:70, 20:80] = 64
    fixed = _product_edges(clean, "matte")
    assert fixed["box"] and fixed["corners"] == [255] * 4
    shadow = clean.copy()
    shadow[70:95, 20:90] = 193
    package = np.full_like(clean, 255)
    package[15:85, 15:115] = 229
    package[30:50, 40:70] = 30
    for image, material in [
        (package, "matte"),
        (shadow, "matte"),
        (clean, "glass"),
        (clean, "gloss"),
    ]:
        edge = _product_edges(image, material)
        assert edge["box"] is None and "人工核对" in edge["reason"]
        assert "area" not in edge and edge["corners"] == fixed["corners"]


@pytest.mark.parametrize("sharpen", [0, 32])
def test_product_detail_patch_uses_only_required_pixels_without_changing_native_result(
    tmp_path, monkeypatch, sharpen
):
    import base64
    import io

    import numpy as np

    from pixcull import studio_product as product

    path = tmp_path / "checker.png"
    image = np.random.default_rng(27).integers(0, 255, size=(620, 800, 3), dtype="uint8")
    Image.fromarray(image).save(path)
    recipe = {"exposure": 0.3, "saturation": 20, "temperature": 14, "sharpness": sharpen}
    full = product._adjust(product._decode(path), recipe)
    expected = np.asarray(product._eight(full[214:406, 304:496]))
    adjust = product._adjust
    shapes = []

    def measure(rgb, settings):
        shapes.append(rgb.shape[:2])
        return adjust(rgb, settings)

    monkeypatch.setattr(product, "_adjust", measure)
    proof = product.detail(path, recipe, [0.5, 0.5])
    with Image.open(io.BytesIO(base64.b64decode(proof["image"]))) as actual:
        assert np.array_equal(expected, np.asarray(actual))
    assert shapes == [(620, 800) if sharpen else (192, 192)]


def test_studio_template_ids_are_unique_across_closed_and_open_desks():
    from collections import Counter
    from html.parser import HTMLParser

    ids = Counter()

    class CollectIds(HTMLParser):
        def handle_starttag(self, tag, attrs):
            if value := dict(attrs).get("id"):
                ids[value] += 1

    page = CollectIds()
    page.feed((Path(studio.__file__).parent / "report/templates/studio.html").read_text("utf-8"))
    page.close()
    assert ids["motionRegionStatus"] == ids["motionStatus"] == 1
    assert not {name: n for name, n in ids.items() if n > 1}


def test_space_edition_tracks_renamed_removed_and_replaced_views(folder):
    from pixcull.studio_shots import preview

    uid = studio.create("personal", folder)

    def apply(rev, lines, ids, audience="A1", purpose="楼盘"):
        rows = preview(
            {"kind": "space", "text": "楼层,房间,机位,朝向,时段,用途\n" + "\n".join(lines)}
        )["items"]
        args = {
            "text": "\n".join(r["raw"] for r in rows),
            "links": [[i] for i in ids],
            "limit": len(ids),
            "revision": rev,
        }
        plan = act(uid, "briefPlan", **args)
        view = act(uid, "briefApply", **args, confirm=True, token=plan["token"])
        params = {
            "revision": view["revision"],
            "itemOrder": view["itemOrder"],
            "channels": [{"channel": purpose, "side": 64, "kind": "JPEG", "white": False}],
            "audience": audience,
            "purpose": purpose,
            "sequence": "room",
        }

        def send(action, **extra):
            return act(uid, "order" + action, **(params | extra))

        result = send("Preview")
        params["stamp"] = result["stamp"]
        return send, result

    rows = [
        "10F,书房,01,东,白天,楼盘",
        "2F,展厅,02,西,夜景,楼盘",
        "1F,车库,03,西,白天,楼盘",
        "2F,走廊,04,东,夜景,档案",
    ]
    send, first = apply(0, rows, [0, 1, 2, 3])
    assert [r["i"] for r in first["rows"]] == [2, 1, 0]
    assert not send("History")["history"]
    send("Start", confirm=True)
    for done in range(3):
        send("Step", done=done)
    audit = send("Verify")
    checks = [
        {
            "file": r["file"],
            "digest": r["digest"],
            "mirror": True,
            "number": True,
            "screen": True,
            "private": True,
        }
        for r in audit["rows"]
    ]
    valid = {"rect": [0.1, 0.2, 0.3, 0.4], "category": "mirror", "decision": "covered"}
    for bad in (
        valid | {"decision": "hold"},
        valid | {"category": "unknown"},
        valid | {"rect": [True, 0.1, 0.8, 0.9]},
        valid | {"rect": [0.8, 0.7, 0.3, 0.4]},
        valid | {"rect": [0, 0.2, 1.1, 0.5]},
        valid | {"note": "unsafe"},
    ):
        checks[0]["zones"] = [bad]
        with pytest.raises(ValueError, match="隐私"):
            send("Approve", confirm=True, audit=audit["audit"], checks=checks)
    checks[0]["zones"] = [valid]
    approved = send("Approve", confirm=True, audit=audit["audit"], checks=checks)
    assert approved["regions"][0]["zones"] == [valid]
    with pytest.raises(ValueError, match="不一致"):
        send(
            "Approve",
            confirm=True,
            audit=audit["audit"],
            checks=[checks[0] | {"zones": []}, *checks[1:]],
        )
    modified = [rows[0].replace("书房", "工作室"), rows[1], rows[3]]
    send, new = apply(1, modified, [0, 4, 3])
    assert not new["started"] and new["stamp"] != first["stamp"]
    (history,) = send("History")["history"]
    diff = history["changes"]
    assert any("房间" in r["changes"] for r in diff)
    assert any("原片替换或变动" in r["changes"] for r in diff)
    assert any("移出" in r["changes"] for r in diff)
    assert all(w not in str(history) for w in ("书房", "工作室", "楼盘", "A1", "rect", "covered"))
    for scope in (
        {"audience": "B1"},
        {
            "purpose": "档案",
            "channels": [{"channel": "档案", "side": 64, "kind": "PNG", "white": False}],
        },
    ):
        result = send("Preview", **scope)
        assert not send("History", **scope, stamp=result["stamp"])["history"]
    assert len(list(Path(approved["reviewedDirectory"]).glob("*.jpg"))) == 3


def test_space_rendered_loupe_uses_one_file_skips_hints_under_pressure_and_omits_metadata(
    tmp_path, monkeypatch
):
    import base64
    from io import BytesIO

    from PIL import ImageDraw

    from pixcull import studio_space_review as review

    src = tmp_path / "rendered.jpg"
    image = Image.new("RGB", (430, 320), "#dddddd")
    ImageDraw.Draw(image).rectangle((90, 90, 281, 175), fill="#15181c")
    exif = Image.Exif()
    exif[270] = "Private"
    image.save(src, quality=97, exif=exif)
    record = {"digest": review.digest(src), "size": [430, 320]}
    report = review.inspect_view(src, record, record["digest"], False)
    assert any(h["kind"] == "panel" for h in report["hints"])
    with Image.open(BytesIO(base64.b64decode(report["preview"]))) as rendered:
        assert not rendered.getexif()
    monkeypatch.setattr(review, "_candidates", lambda i: pytest.fail("analysis while busy"))
    assert review.inspect_view(src, record, record["digest"], True)["hints"] == []
    with pytest.raises(ValueError, match="重新回读"):
        review.inspect_view(src, record, "expired", False)


def _sync_draft(uid, revision):
    body = {
        "indices": [0, 1, 2],
        "anchor": 0,
        "revision": revision,
        "fields": ["exposure"],
        "value": {"exposure": 0.35},
    }
    draft = act(uid, "syncPlan", **body)
    return body | {"token": draft["token"]}


@pytest.mark.parametrize("fault", ["full", "short", "unplugged", "external"])
def test_sync_fault_never_rewrites_scores_or_sources(folder, monkeypatch, fault):
    import errno

    originals = {f: f.read_bytes() for f in folder.iterdir()}
    uid = studio.create("personal", folder)
    ready = run(uid)
    draft = _sync_draft(uid, ready["revision"])
    p = studio._project(uid)
    state, table = p / "state.json", p / "output/scores.csv"
    prior = state.read_bytes()
    before = table.read_bytes(), table.stat().st_ino, table.stat().st_mtime_ns
    stage = studio.tempfile.NamedTemporaryFile
    replaced = Path.replace

    def failed_replace(src, target):
        if target == state:
            raise OSError(errno.ENOSPC if fault == "full" else errno.EIO, "interrupted")
        return replaced(src, target)

    def short(*args, **kwargs):
        f = stage(*args, **kwargs)
        write = f.write
        f.write = lambda data: write(data[:8])
        return f

    if fault == "external":
        table.write_bytes(b"external")
    with monkeypatch.context() as patch:
        if fault == "short":
            patch.setattr(studio.tempfile, "NamedTemporaryFile", short)
        elif fault != "external":
            patch.setattr(Path, "replace", failed_replace)
        with pytest.raises(ValueError, match="空间不足|保存中断|外部改变"):
            act(uid, "syncApply", **draft)
    assert state.read_bytes() == prior and not list(p.glob("*.pending"))
    if fault == "external":
        assert table.read_bytes() == b"external"
        return
    result = act(uid, "syncApply", **draft)
    assert result["revision"] == ready["revision"] + 1
    assert result["rows"][2]["recipe"]["exposure"] == 0.35
    with pytest.raises(ValueError, match="其他窗口"):
        act(uid, "syncApply", **draft)
    assert (table.read_bytes(), table.stat().st_ino, table.stat().st_mtime_ns) == before
    assert {f: f.read_bytes() for f in folder.iterdir()} == originals


@pytest.mark.skipif(__import__("os").name != "posix", reason="POSIX project directory lock")
@pytest.mark.parametrize("committed", [False, True])
def test_sync_process_exit_before_and_after_atomic_replace(folder, committed):
    import json
    import subprocess
    import sys
    import time

    original = {f: f.read_bytes() for f in folder.iterdir()}
    uid = studio.create("personal", folder)
    draft = _sync_draft(uid, 0)
    p = studio._project(uid)
    spec = p.parent / "sync-test-request.json"
    spec.write_text(json.dumps(draft | {"id": uid, "action": "syncApply"}))
    # Interrupt only this disposable child, exactly at the state swap boundary.
    child = """
import json, os, sys, time
from pathlib import Path
from pixcull import studio
spec = Path(sys.argv[1])
studio._base = lambda: spec.parent
real = Path.replace
def swap(src, dst):
    if dst.name != 'state.json':
        return real(src, dst)
    if int(sys.argv[2]):
        real(src, dst)
    (spec.parent / 'entered').touch()
    for _ in range(600):
        if (spec.parent / 'finish').exists():
            os._exit(73)
        time.sleep(0.05)
    os._exit(74)
Path.replace = swap
studio.command(json.loads(spec.read_text()))
"""
    proc = subprocess.Popen([sys.executable, "-c", child, str(spec), str(int(committed))])
    try:
        end = time.monotonic() + 35
        while not (p.parent / "entered").exists():
            assert time.monotonic() < end and proc.poll() is None
            time.sleep(0.05)
        current = act(uid, "open")
        assert current["revision"] == int(committed)
        with pytest.raises(ValueError, match="另一个工作台"):
            act(uid, "syncApply", **draft)
    finally:
        (p.parent / "finish").touch()
        proc.wait(timeout=35)
    assert proc.returncode == 73
    reopened = act(uid, "open")
    assert bool(reopened.get("statePending")) != committed
    if not committed:
        assert all(not r["recipe"] for r in reopened["rows"])
        pending, = p.glob(".pixcull-state-*.pending")
        pending.write_bytes(b"bad partial file")
        assert act(uid, "open")["revision"] == 0
        act(uid, "syncApply", **draft)
    with pytest.raises(ValueError, match="其他窗口"):
        act(uid, "syncApply", **draft)
    assert act(uid, "open")["revision"] == 1
    assert len(json.loads((p / "state.json").read_text())["history"]) == 1
    assert all(not r["recipe"] for r in act(uid, "undo", revision=1)["rows"])
    assert {f: f.read_bytes() for f in folder.iterdir()} == original


def _trace_project(folder, offsets, *, rotated=None, sensor=False, temperature=16):
    import numpy as np

    for n, offset in enumerate(offsets):
        values = np.full((128, 192), 5, np.uint16)
        if offset is not None:
            values[64, 96 + offset] = 65000
        if sensor:
            import tifffile

            matrix = tuple(v for i in range(9) for v in (int(i % 4 == 0), 1))
            tifffile.imwrite(
                folder / f"{n:03}.dng",
                values,
                photometric=32803,
                metadata=None,
                extratags=[
                    (271, "s", 0, "PixCull", False),
                    (272, "s", 0, "Test", False),
                    (274, "H", 1, 1, False),
                    (50735, "s", 0, "sensor-private", False),
                    (33421, "H", 2, (2, 2), False),
                    (33422, "B", 4, (0, 1, 1, 2), False),
                    (33434, "2I", 1, (10, 1), False),
                    (34855, "H", 1, 800, False),
                    (37386, "2I", 1, (35, 1), False),
                    (36867, "s", 0, f"2025:03:06 20:01:{n * 12:02}", False),
                    (50706, "B", 4, (1, 4, 0, 0), False),
                    (50707, "B", 4, (1, 1, 0, 0), False),
                    (50708, "s", 0, "PixCull Test", False),
                    (50721, "2i", 9, matrix, False),
                    (50728, "2I", 3, (1, 1, 1, 1, 1, 1), False),
                    (50778, "H", 1, 21, False),
                ],
            )
        else:
            ex = Image.Exif()
            ex[42033] = "sensor-private"
            ex[274] = 3 if rotated == n else 1
            ex[33434] = 10
            ex[37386] = 35
            ex[34855] = 800
            ex[36867] = f"2025:03:06 20:01:{n * 12:02}"
            Image.fromarray((values // 257).astype("uint8")).save(
                folder / f"{n:03}.jpg", quality=100, exif=ex
            )
    uid = studio.create("personal", folder)
    job = act(uid, "open")
    indices = [
        i for i, row in enumerate(job["rows"]) if row["name"].endswith(".dng" if sensor else ".jpg")
    ][: len(offsets)]
    config = {"revision": 0, "itemOrder": job["itemOrder"], "indices": indices}
    settings = {
        str(i): {
            "role": "dark" if n >= 3 else "light",
            "tracker": "off",
            "temperature": temperature if n >= 3 else 16,
        }
        for n, i in enumerate(indices)
    }
    checked = act(uid, "nightPreview", **config, mode="point", interval=12, settings=settings)
    refs = [
        {"check": row["traceCheck"], "settings": settings[str(row["i"])]} for row in checked["rows"]
    ]
    return uid, {**config, "point": [0.5, 0.5], "records": refs}


@pytest.mark.parametrize(
    "offsets,expected,temperature,hits",
    [
        ([0, 0, 0, 0], "fixed", 18, 1),
        ([0, 0, 0, 0], "fixed", 19, 0),
        ([0, 0, 0, None], "fixed", 16, 0),
        ([0, 2, 5, 0], "moving", 16, 0),
        ([0, 4, 2], "uncertain", 16, 0),
        ([0, None, 2], "uncertain", 16, 0),
    ],
)
def test_night_trace_dark_evidence_and_direction(folder, offsets, expected, temperature, hits):
    uid, params = _trace_project(folder, offsets, temperature=temperature)
    report = act(uid, "nightTrace", **params)
    assert (report["verdict"], report["darkHits"]) == (expected, hits)
    assert not report["sensor"] and "sensor-private" not in str(report)
    if temperature > 18:
        assert not report["darkMatches"]
    assert act(uid, "open")["revision"] == 0


def test_night_trace_bayer_accepts_known_geometry_and_halts_on_pressure(folder, monkeypatch):
    uid, params = _trace_project(folder, [0, 0, 0, 0], sensor=True)
    monkeypatch.setattr(studio, "_analysis_pause", lambda _: "pressure")
    with pytest.raises(ValueError, match="紧张"):
        act(uid, "nightTrace", **params)
    monkeypatch.setattr(studio, "_analysis_pause", lambda _: None)
    report = act(uid, "nightTrace", **params)
    assert report["sensor"] and report["darkHits"] == 1
    assert all(row["peak"] == [96, 64] for row in report["rows"])


def test_night_trace_cross_rotation_and_forged_receipt_fail_closed(folder, monkeypatch):
    from pixcull import studio_night

    uid, params = _trace_project(folder, [0, 0, 0, 0], rotated=1)
    monkeypatch.setattr(
        studio_night, "_trace_crop", lambda *_: pytest.fail("sampled wrong coordinates")
    )
    for bad in (
        {"point": [0.5, False]},
        {"indices": [0, 1, 2, 2]},
        {"records": params["records"][::-1]},
        {"revision": 1},
        {"records": [{}, *params["records"][1:]]},
    ):
        with pytest.raises(ValueError):
            act(uid, "nightTrace", **(params | bad))
    with pytest.raises(ValueError, match="方向"):
        act(uid, "nightTrace", **params)
    params["records"][0]["settings"]["temperature"] = 0
    with pytest.raises(ValueError, match="已变化"):
        act(uid, "nightTrace", **params)


def test_night_trace_rechecks_every_original_before_returning(folder, monkeypatch):
    import os

    from pixcull import studio_night

    uid, request = _trace_project(folder, [0, 0, 0, 0])
    original = studio_night._trace_crop

    def substitute(path, meta, point):
        sample = original(path, meta, point)
        if path.name == "003.jpg":
            first = folder / "000.jpg"
            stamp = first.stat()
            incoming = folder / "incoming"
            incoming.write_bytes(first.read_bytes())
            os.utime(incoming, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            incoming.replace(first)
        return sample

    monkeypatch.setattr(studio_night, "_trace_crop", substitute)
    with pytest.raises(ValueError, match="已变化"):
        act(uid, "nightTrace", **request)
    assert act(uid, "open")["revision"] == 0


@pytest.mark.parametrize("count,large", [(1, True), (8, False)])
def test_menu_history_load_guard_before_file_reads_and_explicit_retry(
    folder, monkeypatch, count, large
):
    from pixcull import studio_proof

    if large:
        with (folder / "000.jpg").open("ab") as stream:
            stream.truncate(64 * 1024**2)
    uid = studio.create("personal", folder)
    job = act(uid, "open")
    inputs = {
        "revision": 0,
        "indices": list(range(count)),
        "itemOrder": job["itemOrder"],
        "assignments": [
            {"frame": n, "dish": "梨", "menu": "冬", "role": "served"} for n in range(count)
        ],
    }
    proof = act(uid, "productSeries", **inputs)
    calls = []

    def fingerprint(path):
        calls.append(path.name)
        return f"{int(path.stem):064x}"

    monkeypatch.setattr(studio_proof, "digest", fingerprint)
    monkeypatch.setattr(studio, "_analysis_pause", lambda p: "pressure")
    with pytest.raises(ValueError, match="系统资源紧张"):
        act(uid, "productSeries", stamp=proof["stamp"], includeMenu=True, **inputs)
    assert not calls
    monkeypatch.setattr(studio, "_analysis_pause", lambda p: None)
    history = act(uid, "productSeries", stamp=proof["stamp"], includeMenu=True, **inputs)[
        "menuHistory"
    ]
    assert len(calls) == count
    params = inputs | {"version": 0, "history": history, "assignments": []}
    with pytest.raises(ValueError, match="图库顺序"):
        act(uid, "menuReconcile", **(params | {"itemOrder": "stale"}))
    monkeypatch.setattr(studio, "_analysis_pause", lambda p: "disk")
    with pytest.raises(ValueError, match="磁盘空间"):
        act(uid, "menuReconcile", **params)
    assert len(calls) == count and act(uid, "open")["revision"] == 0

def test_color_preview_reads_one_and_rechecks_every_source_when_saving(folder, monkeypatch):
    import os

    from PIL import ImageCms

    from pixcull import studio_color
    from tests.test_studio_color import SPEC

    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    for n in range(3):
        Image.new("RGB", (123, 100), (87 + n * 18, 71, 40)).save(
            folder / f"{n:03}.jpg", icc_profile=profile
        )
    uid = studio.create("personal", folder)
    seen = []
    check = studio_color._check

    def read_one(path, *args):
        seen.append(path.name)
        return check(path, *args)

    monkeypatch.setattr(studio_color, "_check", read_one)
    args = {
        "revision": 0,
        "indices": [0, 1, 2],
        "frame": 0,
        "samples": [SPEC] * 3,
        "target": "srgb",
    }
    proof = act(uid, "colorProof", **args)
    assert seen == ["000.jpg", "001.jpg", "002.jpg"]
    args.update(frame=1, stamp=proof["stamp"], binding=proof["binding"])
    second = act(uid, "colorView", **args)
    assert len(second["rows"]) == 1 and second["rows"][0]["i"] == 1
    assert "simulation" in second["rows"][0]
    assert seen == ["000.jpg", "001.jpg", "002.jpg", "001.jpg"]
    assert act(uid, "colorVerify", **args) == {"stamp": proof["stamp"], "binding": proof["binding"]}
    with pytest.raises(ValueError, match="取样或目标设备"):
        act(uid, "colorView", **(args | {"samples": [SPEC | {"point": [0.1, 0.1]}, SPEC, SPEC]}))
    with pytest.raises(ValueError, match="选区内"):
        act(uid, "colorView", **(args | {"frame": 8}))
    source = folder / "002.jpg"
    stamp = source.stat()
    replacement = folder / "new.jpg"
    replacement.write_bytes(source.read_bytes())
    os.utime(replacement, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    replacement.replace(source)
    for action in ("colorVerify", "colorView"):
        with pytest.raises(ValueError, match="已变化"):
            act(uid, action, **args)
    assert len(seen) == 4 and act(uid, "open")["revision"] == 0


def test_color_check_stops_at_pressure_before_next_decode_and_can_retry(folder, monkeypatch):
    from pixcull import studio_color
    from tests.test_studio_color import SPEC

    uid = studio.create("personal", folder)
    reads = []
    original = studio_color._check

    def read_one(path, *args):
        reads.append(path.name)
        return original(path, *args)

    monkeypatch.setattr(studio_color, "_check", read_one)
    monkeypatch.setattr(
        studio, "_analysis_pause", lambda p: "pressure" if len(reads) >= 2 else None
    )
    args = {
        "revision": 0,
        "indices": list(range(8)),
        "frame": 0,
        "samples": [SPEC] * 8,
        "target": "srgb",
    }
    with pytest.raises(ValueError, match="色彩校样"):
        act(uid, "colorProof", **args)
    assert reads == ["000.jpg", "001.jpg"]
    assert act(uid, "open")["revision"] == 0
    with pytest.raises(ValueError, match="系统资源紧张"):
        act(uid, "colorSuggest", revision=0, indices=list(range(8)), minutes=15)
    monkeypatch.setattr(studio, "_analysis_pause", lambda p: None)
    assert len(act(uid, "colorProof", **args)["rows"]) == 8
    assert len(reads) == 10 and act(uid, "open")["revision"] == 0


def test_broken_optional_face_import_is_checked_once_and_never_marks_people_clear(
    folder, monkeypatch
):
    from pixcull.detectors import face

    attempts = []

    def fail_font_inventory():
        attempts.append(1)
        raise KeyError("_items")

    model = folder / "000.jpg"
    monkeypatch.setattr(face, "FACE_DETECTOR_MODEL", model)
    monkeypatch.setattr(face, "FACE_LANDMARKER_MODEL", model)
    monkeypatch.setattr(face, "_import_mediapipe", fail_font_inventory)
    import importlib.util

    locate = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util,
        "find_spec",
        lambda name, *a, **kw: object() if name == "mediapipe" else locate(name, *a, **kw),
    )
    studio._detector.cache_clear()
    try:
        studio._prepare_detector()
        studio._prepare_detector()
        assert attempts == [1]
        for path in (model, folder / "001.jpg"):
            result = studio._measurement(path)["metrics"]
            assert result["face_error"] and result["people"] is None
            assert result["detail"] >= 0 and result["over"] >= 0
            assert "_items" not in str(result)
            checks = assess(result, DEFAULT, None)["checks"]
            assert checks["eyes"] == checks["blur"] == "unknown"
        assert attempts == [1]
    finally:
        studio._detector.cache_clear()


def test_open_thumbnail_does_not_require_editing_or_grouping(folder, monkeypatch):
    import sys

    for name in ("pixcull.studio_receipt", "pixcull.studio_edit", "pixcull.scoring.studio_groups"):
        parent, key = name.rsplit(".", 1)
        monkeypatch.delattr(sys.modules[parent], key, raising=False)
        monkeypatch.delitem(sys.modules, name, raising=False)
        if key != "studio_receipt":
            monkeypatch.setitem(sys.modules, name, None)
    uid = studio.create("personal", folder)
    state = act(uid, "open")
    assert len(state["rows"]) == 14 and not state["recentExport"]
    assert studio.image(uid, 0, False).startswith(b"\xff\xd8")
