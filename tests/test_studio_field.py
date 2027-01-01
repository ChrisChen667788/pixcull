"""Synthetic, unordered multi-camera observations and isolated card collections."""

import os
from random import Random

import pytest
from PIL import Image

from pixcull import studio
from pixcull import studio_field as field


def test_disordered_cards_reconnecting_sources():
    events = []
    for i in range(1000):
        events.append({"i": i, "state": "pending", "version": 1})
        events.append(
            {
                "i": i,
                "state": "ready",
                "version": 2,
                "name": f"CARD{i % 2}/{i}.jpg",
                "camera": i % 2 + 1,
                "digest": str(i // 2),
            }
        )
    events += events[:100]
    Random(183).shuffle(events)
    summary = field.reconcile(events, expected=[1, 2, 3])
    assert summary["observed"] == 1000 and len(summary["duplicates"]) == 500
    assert not summary["unresolved"] and summary["missing"] == [3]
    assert len(summary["cameras"][1]) == len(summary["cameras"][2]) == 500
    assert field.reconcile([{"i": 1, "state": "offline"}, {"i": 1, "state": "pending"}])[
        "unresolved"
    ] == {1: "conflict"}


def test_six_states_and_reminder_expiry():
    def status(confirmed=(), candidates=(), pending=False, inspected=False, **kw):
        return field.coverage(1, confirmed, candidates, pending=pending, inspected=inspected, **kw)

    assert status(pending=True, inspected=True)["state"] == "waiting"
    assert status()["state"] == "unknown"
    review = status(candidates=[1, 1, 2, 3, 4])
    assert review["state"] == "review" and review["evidence"] == [1, 2, 3]
    assert status([2])["state"] == "met"
    assert status(waiver="客户明确撤回")["state"] == "waived"
    gap = status(inspected=True)
    assert gap["state"] == "gap" and gap["alert"]
    assert not status(inspected=True, snooze=50, now=49)["alert"]
    assert status(inspected=True, snooze=50, now=51)["alert"]
    assert not status(inspected=True, closed=True)["alert"]


def test_drift_and_video_anchors():
    mapping = field.calibrate([(0, 100), (1000, 1101)])
    assert field.corrected(500, mapping) == pytest.approx(600.5)
    with pytest.raises(ValueError):
        field.calibrate([(1, 2), (500, 530), (1000, 1001)])
    with pytest.raises(ValueError):
        field.calibrate([(1, 5), (1, 6)])
    cues = field.subtitles(
        "1\n00:00:00,000 --> 00:00:02,000\n敬茶\n第二行\n\n2\n00:00:01,000 --> 00:00:04,000\n合影"
    )
    matches = field.match_subtitles(
        cues, [{"i": i, "at": 100 + i} for i in range(4)] + [{"i": 5, "at": None}], 100
    )
    assert [r["photos"] for r in matches] == [[0, 1], [1, 2, 3]]
    with pytest.raises(ValueError):
        field.subtitles("1\n00:00:03,000 --> 00:00:02,000\nerror")


def test_physical_manifest_timezones_and_subtitles(tmp_path, monkeypatch):
    monkeypatch.setattr(studio, "_base", lambda: tmp_path / "studio")
    folder = tmp_path / "input"
    folder.mkdir()
    for i in range(4):
        image = Image.new("RGB", (80, 60), (i * 25, 40, 100))
        ex = Image.Exif()
        ex[42033] = "private-body-" + str(i % 2)
        ex[36867] = f"2025:01:01 12:0{i // 2}:0{i % 2}"
        ex[36881] = "+08:00"
        p = folder / f"{i}.jpg"
        image.save(p, exif=ex)
        os.utime(p, (1700000000, 1700000000))
    uid = studio.create("personal", folder)

    def act(action, **req):
        return studio.command({"action": action, "id": uid, "revision": 0, **req})

    records = act("fieldScan")["records"]
    assert all(r["state"] == "ready" and r["zone"] == "+08:00" for r in records)
    assert all("private-body" not in str(r) for r in records)
    report = act(
        "fieldReview",
        records=records,
        pairs=[[0, 1], [2, 3]],
        videoStart=0,
        srt="1\n00:00:00,000 --> 00:00:02,000\n入场",
    )
    assert report["clock"]["offset"] == 1 and report["cues"][0]["photos"] == [0, 1]
    old = records[0]["digest"]
    (folder / "0.jpg").write_text("not an image")
    assert act("fieldScan")["records"][0]["state"] == "offline" and records[0]["digest"] == old
    assert (
        act("fieldStatus", text="合影 1张", feedback={"0": {"inspected": True}})["stages"][0][
            "state"
        ]
        == "waiting"
    )
    assert act("open")["revision"] == 0


def test_raw_companion_and_different_card_names():
    records = [
        {"i": i, "state": "ready", "digest": str(i), "name": name, "raw": name.endswith(".CR3")}
        for i, name in enumerate(["one/a.jpg", "one/a.CR3", "two/a.jpg"])
    ]
    result = field.reconcile(records)
    assert len(result["variants"]) == 1
    assert result["nameConflicts"] == ["a.jpg"]


def test_retry_rechecks_inventory_and_reads_only_changed_files(tmp_path, monkeypatch):
    folder = tmp_path / "cards"
    folder.mkdir()
    monkeypatch.setattr(studio, "_base", lambda: tmp_path / "app")
    paths = [folder / f"card-{i}.jpg" for i in range(4)]
    for i, path in enumerate(paths):
        Image.new("RGB", (90, 60), (60, 82, i * 44)).save(path)
        os.utime(path, (1712000000, 1712000000))
    uid = studio.create("personal", folder)
    request = {"action": "fieldScan", "id": uid, "revision": 0}
    away = tmp_path / "away"
    paths[1].rename(away)
    first = studio.command(request)["records"]
    assert first[1]["state"] == "offline"
    away.rename(paths[1])
    paths[2].rename(away)
    # Same name, bytes and mtime, different file identity.
    new = tmp_path / "new.jpg"
    new.write_bytes(paths[3].read_bytes())
    os.utime(new, (1712000000, 1712000000))
    new.replace(paths[3])
    reads = []
    digest = field.digest
    monkeypatch.setattr(field, "digest", lambda path: reads.append(path.name) or digest(path))
    result = studio.command(request | {"previous": [r.get("signature") for r in first]})
    assert [r["state"] for r in result["records"]] == ["unchanged", "ready", "offline", "ready"]
    assert result["records"][0]["signature"] == first[0]["signature"]
    assert reads == [paths[1].name, paths[3].name]
    with pytest.raises(ValueError, match="批次"):
        studio.command(request | {"action": "fieldReview", "records": result["records"]})
    for bad in ([None], ["bad"] * 4, {}, None):
        with pytest.raises(ValueError, match="重试"):
            studio.command(request | {"previous": bad})


def test_incomplete_jpeg_cannot_be_marked_ready(tmp_path):
    path = tmp_path / "truncated.jpg"
    Image.new("RGB", (1024, 1024), "tan").save(path)
    path.write_bytes(path.read_bytes()[:-60])
    os.utime(path, (1712000000, 1712000000))
    row = field.read(0, {"name": path.name}, lambda: path, 1712000000.5)
    assert row["state"] == "pending"
    row = field.read(0, {"name": path.name}, lambda: path, 1712000100)
    assert row["state"] == "unreadable" and "digest" not in row


def test_calibration_and_subtitle_match_stay_in_the_right_clock_domain():
    records = [
        {
            "i": i,
            "name": f"{i}.jpg",
            "state": "ready",
            "camera": camera,
            "digest": str(i),
            "local": local,
            "utc": utc,
        }
        for i, (camera, local, utc) in enumerate(
            [
                ("A", 1, None),
                ("B", 101, None),
                ("A", 21, None),
                ("B", 121, None),
                ("A", 101, 101),
                ("C", 101, None),
                (None, 101, None),
                ("B", 101, None),
                ("A", 1, None),
            ]
        )
    ]
    records[-1]["state"] = "offline"
    req = {"records": records, "srt": "1\n00:00:00,000 --> 00:00:01,000\n开始", "videoStart": 1}
    raw = field.review_field(req, records)
    assert raw["cues"][0]["photos"] == [1, 7]
    aligned = field.review_field(req | {"pairs": [[0, 1], [2, 3]]}, records)
    assert aligned["clockBasis"] == "local"
    assert aligned["timeline"][0]["adjusted"]
    assert aligned["timeline"][4]["at"] == 101 and not aligned["timeline"][4]["adjusted"]
    assert aligned["timeline"][8]["at"] is None
    assert aligned["cues"][0]["photos"] == [0, 1, 7]
    unknown = field.review_field(req | {"videoStart": 6}, records)
    assert unknown["cues"][0]["photos"] == [6]
    with pytest.raises(ValueError, match="就绪"):
        field.review_field(req | {"pairs": [[8, 1], [2, 3]]}, records)
    with pytest.raises(ValueError, match="时区"):
        field.review_field(req | {"pairs": [[4, 1], [2, 3]]}, records)


def test_milestone_suspends_offline_confirmation_and_suppresses_false_gap():
    rows = [{"name": "敬茶.jpg"}, {"name": "敬茶2.jpg"}]
    request = {
        "text": "敬茶 1张",
        "transferred": True,
        "feedback": {"0": {"inspected": True, "confirmed": [0]}},
    }
    blocked = field.milestones(request | {"unavailable": [0]}, rows)["stages"][0]
    assert blocked["state"] == "waiting" and blocked["held"] == [0] and blocked["evidence"] == [1]
    assert not blocked["alert"] and blocked["remaining"] == 1
    assert field.milestones(request, rows)["stages"][0]["state"] == "met"
    with pytest.raises(ValueError, match="超出"):
        field.milestones(request | {"unavailable": [True]}, rows)


def test_field_cr3_preview_without_complete_media_cannot_prove_transfer(tmp_path):
    import io

    def box(kind, data):
        return (8 + len(data)).to_bytes(4, "big") + kind + data

    buf = io.BytesIO()
    Image.new("RGB", (900, 600), "navy").save(buf, "JPEG")
    jpeg = buf.getvalue()
    header = (
        box(b"ftyp", b"crx ")
        + box(b"CMT1", Image.Exif().tobytes()[6:])
        + box(b"PRVW", bytes(12) + len(jpeg).to_bytes(4, "big") + jpeg)
    )
    path = tmp_path / "frame.CR3"
    media = box(b"mdat", bytes(80))
    wide = (1).to_bytes(4, "big") + b"mdat" + (96).to_bytes(8, "big") + bytes(80)

    def read(data):
        path.write_bytes(data)
        os.utime(path, (1720000000, 1720000000))
        return field.read(0, {"name": path.name}, lambda: path, 1720000009)

    for tail in (
        b"",
        media[:-1],
        wide[:12],
        wide[:-1],
        bytes(4) + b"mdat" + bytes(80),
        box(b"mdat", b""),
        media + b"x",
        wide + media[:-1],
        box(b"free", b"") * 4096 + media,
    ):
        row = read(header + tail)
        assert row["state"] == "unverified" and "digest" not in row
        assert field.reconcile([row])["unresolved"] == {0: "unverified"}
    assert field.describe(path)["raw"]
    assert read(header.replace(b"crx ", b"isom") + media)["state"] == "unverified"
    for payload in (media, wide, wide + media + box(b"free", b"")):
        row = read(header + payload)
        assert row["state"] == "ready" and row["digest"] and row["raw"]


def test_expected_bodies_and_reshoot_deadline_never_create_false_alert(monkeypatch):
    now = [110]
    monkeypatch.setattr(field.time, "time", lambda: now[0])
    rows = [{"name": "test.jpg"}, {"name": "other.jpg"}]
    info = {"inspected": True, "until": 120}
    roster = {"expected": 2, "known": 1}
    request = {"text": "敬茶 1张", "transferred": True, "feedback": {"0": info}, "roster": roster}

    def status():
        return field.milestones(request, rows)["stages"][0]

    assert status()["state"] == "waiting" and not status()["alert"]
    roster["known"] = 2
    assert status()["alert"]
    now[0] = 120
    assert status()["expired"] and status()["state"] == "gap" and not status()["alert"]
    request["unavailable"] = [0]
    assert status()["state"] == "waiting" and status()["expired"]
    request["unavailable"] = []
    info["confirmed"] = [1]
    assert status()["state"] == "met" and not status()["alert"]
    roster["known"] = 1
    assert status()["state"] == "waiting" and status()["counted"] == [1]
    roster["known"] = 2
    request["unavailable"] = [0]
    assert status()["state"] == "waiting" and status()["counted"] == [1]
    request["unavailable"] = []
    for invalid in (float("inf"), -1, True, "tomorrow", []):
        info["until"] = invalid
        with pytest.raises(ValueError, match="补拍提醒时间"):
            status()
    info["until"] = 220
    for invalid in (0, 1.2, True, -1, 1000):
        roster["expected"] = invalid
        with pytest.raises(ValueError, match="机身数"):
            status()


def test_same_content_cannot_fill_two_required_slots():
    rows = [{"name": name} for name in ("合影_A.jpg", "合影_copy.jpg", "合影_B.jpg")]
    req = {"text": "合影 2张", "transferred": True, "duplicates": [[0, 1]]}
    info = {"confirmed": [1, 0], "inspected": True}
    stage = field.milestones(req | {"feedback": {"0": info}}, rows)["stages"][0]
    assert stage["counted"] == [1] and stage["remaining"] == 1
    assert stage["evidence"] == [2] and stage["state"] == "review"
    assert field.milestones(req, rows)["stages"][0]["evidence"] == [0, 2]
    assert field.milestones(req | {"unavailable": [0]}, rows)["stages"][0]["evidence"] == [1, 2]
    for bad in (False, [1], [[0]], [[0, 4]], [[0, 1], [1, 2]], [[True, 2]]):
        with pytest.raises(ValueError, match="重复内容组"):
            field.milestones(req | {"duplicates": bad}, rows)


def test_stage_hints_use_only_inventory_clocks_and_explicit_manual_links():
    rows = [
        {"name": "001.jpg", "tag": "父亲", "label": "父亲", "subject": 1},
        {"name": "父亲.jpg"},
        {"name": "003.jpg"},
        {"name": "004.jpg"},
    ]
    request = {"text": "23:58-00:02 父亲 1张", "transferred": True}
    saved = {
        "items": [
            {"raw": request["text"], "indices": [0, 2, 3], "forbidden": False},
            {"raw": "禁发 后台", "indices": [3], "forbidden": True},
        ],
        "cancelled": [2],
    }
    result = field.milestones(request, rows, brief=saved)["stages"][0]
    assert result["evidence"] == [1] and result["reasons"] == [["name"]]
    req = request | {"includeLinks": True}
    stage = field.milestones(req, rows, brief=saved)["stages"][0]
    assert stage["evidence"] == [0, 1] and stage["reasons"] == [["link"], ["name"]]
    assert stage["state"] == "review" and not stage["counted"]
    # Duplicate lines and a changed quantity cannot inherit this manual association.
    for new in (request["text"] + "\n" + request["text"], "23:58-00:02 父亲 2张"):
        stage = field.milestones(req | {"text": new}, rows, brief=saved)["stages"][0]
        assert stage["evidence"] == [1]
    req = request | {"captureTimes": [None, 60, 86340, 720]}
    stage = field.milestones(req, rows)["stages"][0]
    assert stage["evidence"] == [1, 2]
    assert stage["reasons"] == [["name", "time"], ["time"]]
    for bad in (False, [0], [None, 0, True, 1], [float("nan")] * 4):
        with pytest.raises(ValueError, match="拍摄时间"):
            field.milestones(request | {"captureTimes": bad}, rows)
    with pytest.raises(ValueError, match="清单"):
        field.milestones(request | {"includeLinks": True}, rows)
    with pytest.raises(ValueError, match="清单"):
        field.milestones(request | {"includeLinks": "false"}, rows, brief=saved)


def test_stage_optional_and_held_items_never_appear_as_completed_shots():
    import json

    from pixcull.studio_shots import PREFIX

    lines = ["备选 全家福", "禁发 后台", "入场 1张"]
    for state in ("暂缓", "豁免"):
        lines.append(
            PREFIX
            + json.dumps(
                ["space", "楼上", "房间", "机位", "西", "白天", "全景", state, "", "待定"],
                ensure_ascii=False,
            )
        )
    result = field.milestones({"text": "\n".join(lines), "transferred": True}, [])
    assert result["excluded"] == 4 and len(result["stages"]) == 1
    assert result["stages"][0]["index"] == 2 and result["stages"][0]["state"] == "unknown"
    assert not result["stages"][0]["alert"]


def test_field_status_uses_no_face_measurements_and_rejects_stale_reply(tmp_path, monkeypatch):
    monkeypatch.setattr(studio, "_base", lambda: tmp_path / "studio")
    folder = tmp_path / "in"
    folder.mkdir()
    for i in range(2):
        photo = folder / f"image-{i}.jpg"
        Image.new("RGB", (96, 80), "gray").save(photo)
        os.utime(photo, (1700000000, 1700000000))
    uid = studio.create("personal", folder)
    args = {"id": uid, "revision": 0, "action": "fieldScan", "start": 1}
    assert len(studio.command(args | {"start": 0, "count": 1})["records"]) == 1
    for count in (0, -1, True, 1.1, 17):
        with pytest.raises(ValueError, match="每批"):
            studio.command(args | {"count": count})
    monkeypatch.setattr(studio, "_rows", lambda *a: pytest.fail("unexpected measurement read"))
    request = args | {"action": "fieldStatus", "text": "入场 1张", "transferred": True}
    assert studio.command(request)["stages"][0]["state"] == "unknown"
    with pytest.raises(ValueError, match="关联"):
        studio.command(request | {"includeLinks": True})
    old = field.milestones

    def stale(*a, **kw):
        result = old(*a, **kw)
        root = studio._project(uid)
        saved = studio._load(root / "state.json")
        saved["revision"] += 1
        studio._save(root, saved)
        return result

    monkeypatch.setattr(field, "milestones", stale)
    with pytest.raises(ValueError, match="项目已变更"):
        studio.command(request)


def test_equal_body_count_cannot_replace_a_pinned_camera():
    a, b, c = ("a" * 16, "b" * 16, "c" * 16)
    rows = [{"name": "a.jpg"}, {"name": "b.jpg"}]
    request = {
        "text": "敬茶 1张",
        "transferred": True,
        "feedback": {"0": {"inspected": True}},
        "roster": {"expected": 2, "known": 2, "required": [a, b], "observed": [a, c]},
    }
    roster = request["roster"]
    blocked = field.milestones(request, rows)["stages"][0]
    assert not blocked["alert"] and blocked["state"] == "waiting"
    roster["observed"] = [b, a]
    assert field.milestones(request, rows)["stages"][0]["alert"]
    for bad in ([a, a], [a], [a, None], "x", [a, "bad"], None):
        roster["observed"] = bad
        with pytest.raises(ValueError, match="机身"):
            field.milestones(request, rows)


def test_field_handoff_is_private_order_independent_and_revision_bound(tmp_path, monkeypatch):
    import json

    monkeypatch.setattr(studio, "_base", lambda: tmp_path / "studio")
    folder = tmp_path / "input"
    folder.mkdir()
    for i in range(2):
        path = folder / f"private-{i}.jpg"
        Image.new("RGB", (80, 60), (i * 60, 30, 50)).save(path)
        os.utime(path, (1700000000, 1700000000))
    uid = studio.create("personal", folder)
    base = {"id": uid, "revision": 0}
    files = studio.command(base | {"action": "fieldScan"})["records"]
    packet = {"files": [[r["digest"], r["signature"]] for r in files]}
    data = {
        "action": "fieldStatus",
        "text": "敬茶 1张\n入场 1张",
        "feedback": {"0": {"confirmed": [0]}, "1": {"waiver": "private-client"}},
        "transferred": True,
    }

    def check(**overrides):
        return studio.command(base | data | {"handoff": packet} | overrides)["handoff"]

    snap = check()["snapshot"]
    raw = json.dumps(snap, ensure_ascii=False)
    for text in (
        "private",
        "敬茶",
        "入场",
        uid,
        str(folder),
        files[0]["digest"],
        files[0]["signature"],
    ):
        assert text not in raw
    packet["peer"] = raw
    assert check(
        text="入场 1张\n敬茶 1张", feedback={"0": data["feedback"]["1"], "1": {"confirmed": [0]}}
    ) == {"conditionsChanged": False, "differences": []}
    diff = check(feedback={"0": {"confirmed": [1]}, "1": data["feedback"]["1"]})
    (change,) = diff["differences"]
    assert change["index"] == 0 and change["fields"] == ["evidence"]
    assert change["local"] == change["peer"] == "met"
    assert change["localCount"] == change["peerCount"] == 1
    assert change["localCue"] == change["peerCue"] == "silent"
    assert check(roster={"expected": 2})["conditionsChanged"]
    with pytest.raises(ValueError, match="重名"):
        check(text="敬茶 1张\n敬茶 1张")
    with pytest.raises(ValueError, match="阶段不同"):
        check(text="敬茶 1张\n送客 1张")
    for field_name, reason in (("batch", "批次"), ("project", "版本")):
        packet["peer"] = json.dumps(snap | {field_name: "e" * 64})
        with pytest.raises(ValueError, match=reason):
            check()
    for invalid in (
        1,
        "",
        "[]",
        "[" * 2000,
        "x" * 65537,
        raw.replace("{", '{"schema":0,', 1),
        json.dumps(snap | {"extra": "private-client"}),
        json.dumps(snap | {"stages": {}}),
    ):
        packet["peer"] = invalid
        with pytest.raises(ValueError, match="摘要无效"):
            check()
    del packet["peer"]
    (folder / "private-0.jpg").rename(tmp_path / "away.jpg")
    with pytest.raises(ValueError, match="离线"):
        check()
    assert studio.command(base | {"action": "open"})["revision"] == 0


def _clip_rows():
    return [
        {
            "i": i,
            "name": f"{i}.jpg",
            "state": "ready",
            "digest": str(i),
            "camera": "A",
            "local": 1_771_500_000 + i * 1.001,
        }
        for i in range(18)
    ]


def test_video_nonzero_clock_drift_overlapping_long_burst_and_manual_clip():
    rows = _clip_rows()
    cue = "00:01:00,000 --> 00:01:15,000"
    req = {
        "records": rows,
        "srt": "\n\n".join(f"{i}\n{cue}\n会場 {i}" for i in range(1, 108)),
        "videoStart": 1,
        "videoAt": 61,
        "videoEnd": 17,
        "videoUntil": 77,
        "clip": [60.999, 62],
    }
    result = field.review_field(req, rows)
    assert len(result["cues"]) == 108
    manual, *cues = result["cues"]
    assert manual["photos"] == [1]
    assert result["video"]["ppm"] == pytest.approx(1000, abs=0.1)
    assert result["video"]["skipped"] == 0
    for item in cues:
        assert item["count"] == 15 and len(item["photos"]) == 12
        first = item["first"]
        assert result["video"]["order"][first : first + item["count"]] == list(range(15))
    assert result["timeline"][0]["at"] == rows[0]["local"]
    assert "stages" not in result
    result = field.review_field(
        {"records": rows, "clip": [61, 62], "videoStart": 1, "videoAt": 61}, rows
    )
    assert result["cues"][0]["photos"] == [1]
    assert result["video"]["ppm"] is None


@pytest.mark.parametrize(
    "invalid",
    [
        {"clip": [0]},
        {"clip": [1, 1]},
        {"clip": [True, 2]},
        {"clip": [0, float("inf")]},
        {"videoAt": "1"},
        {"videoAt": -1},
        {"videoStart": False},
        {"videoEnd": False},
        {"videoEnd": 1, "videoUntil": 2},
        {"videoEnd": 16, "videoUntil": 15},
        {"videoEnd": 16},
        {"videoUntil": 15},
        {"srt": []},
        {"srt": "1\n123:00:00,000 --> 123:00:01,000\nx"},
    ],
)
def test_video_invalid_reference_never_returns_partial_matches(invalid):
    rows = _clip_rows()
    with pytest.raises(ValueError):
        field.review_field({"records": rows, "videoStart": 0, "clip": [1, 3]} | invalid, rows)


def test_video_second_anchor_cannot_bridge_unknown_clocks():
    rows = _clip_rows()
    rows[17]["camera"] = "B"
    rows[16]["state"] = "offline"
    req = {"records": rows, "videoStart": 0, "clip": [0, 18]}
    result = field.review_field(req, rows)
    assert result["video"]["skipped"] == 2
    for i in (16, 17):
        with pytest.raises(ValueError, match="同一时间线"):
            field.review_field(req | {"videoEnd": i, "videoUntil": i}, rows)


def test_editing_cues_fractional_rate_vfr_and_manual_scope():
    rows = _clip_rows()
    req = {
        "records": rows,
        "videoStart": 0,
        "videoAt": 0,
        "fps": "29.97",
        "audioOffsetMs": 100,
        "clip": [1, 2],
        "srt": "1\n00:00:00,901 --> 00:00:01,901\n开始🎞️\n第二行\n\n"
        "2\n00:00:01,200 --> 00:00:01,400\n重叠\n\n"
        "3\n00:00:02,200 --> 00:00:03,000\n終わり",
    }
    data = field.review_field(req, rows)
    assert data["video"]["rate"] == [30000, 1001]
    manual, a, b, c = data["cues"]
    assert manual["start"] == 1 and manual["source"] == "clip"
    assert a["start"] == 1.001 and a["startFrame"] == 30 and a["endFrame"] == 60
    assert a["text"] == "开始🎞️\n第二行" and a["photos"] == [1]
    assert b["overlapMs"] == 200 and c["gapMs"] == 299
    variable = field.review_field(req | {"fps": "vfr"}, rows)
    assert variable["video"]["rate"] is None and "startFrame" not in variable["cues"][1]
    for invalid in [{"audioOffsetMs": -999}, {"fps": "29"}, {"audioOffsetMs": 0.5}, {"fps": False}]:
        with pytest.raises(ValueError):
            field.review_field(req | invalid, rows)


def _event_case(choices, *, sport=False, roster=None, same=False, excluded=(), flashes=""):
    from pixcull import studio_event as field_event

    def source(i):
        return {
            "digest": "same" if same else str(i),
            "utc": i,
            "camera": i % 2 + 1,
            "local": 86396 + (i // 2) * 30 + i % 2,
        }

    if not roster:
        roster = (
            "T1,预赛,甲,1,007,P1,1,已授权\nT2,重赛,甲,1,007,P2,1,已授权"
            if sport
            else "T1,合影,A,B,P1,妈妈,1,普通\nT2,誓言,A,B,P2,妈妈,1,不可重拍"
        )
    return field_event.review(
        {
            "kind": "sport" if sport else "wedding",
            "choices": choices,
            "roster": roster,
            "cap": 1,
            "flashes": flashes,
        },
        10,
        source,
        excluded,
    )


def test_event_wedding_role_coverage_conflict_withdrawal_and_unique_backup():
    choices = (
        "T1,1,A,LEAD,入选,闭眼,,,补拍\nT1,2,B,SIDE,入选,在场,,,\n"
        "T1,2,B,LEAD,驳回,在场,,,遮挡\nT2,3,B,SIDE,备选,背影,,,"
    )
    result = _event_case(choices)
    urgent, group = result["tasks"]
    assert result["gap"] == 2 and result["over"] == 1
    assert urgent["unique"] and urgent["identity"] == "P2" and urgent["missingCameras"] == ["A"]
    assert "未知" in str(urgent["candidates"][0]["issues"])
    assert group["identity"] == "P1" and "闭眼" in group["candidates"][0]["issues"]
    assert "不一致" in str(group["candidates"][1]["issues"])
    after = _event_case(choices + "\nT1,2,B,LEAD,撤回,在场,,,")
    assert after["gap"] == 1
    assert after["tasks"][1]["candidates"][1]["voices"] == [
        {"by": "SIDE", "vote": "入选", "note": ""}
    ]


def test_event_reused_bib_wrong_recipient_and_shared_image_are_isolated():
    lines = "T1,1,A,P,入选,已核号,冲线,P1,\nT2,2,A,P,入选,已核号,起跑,P2,"
    assert _event_case(lines, sport=True)["gap"] == 0
    assert _event_case(lines, sport=True, same=True)["gap"] == 2
    assert _event_case(lines, sport=True, excluded={1})["gap"] == 1
    wrong = _event_case(lines.replace("起跑,P2", "起跑,P1"), sport=True)
    assert "收件代号不符" in str(wrong) and wrong["gap"] == 1
    assert _event_case(lines.replace("T2,2", "T2,1"), sport=True)["gap"] == 2
    duplicate = _event_case(
        lines, sport=True, roster="T1,预赛,甲,1,007,P1,1,已授权\nT2,预赛,甲,2,007,P2,1,已授权"
    )
    assert duplicate["gap"] == 2 and "重号" in str(duplicate)


@pytest.mark.parametrize("policy", ["未成年", "禁发", "待确认"])
def test_event_restricted_group_never_counts_even_with_manual_number(policy):
    result = _event_case(
        "T1,1,A,P,入选,已核号,冲线,P1,", sport=True, roster=f"T1,预赛,甲,1,007,P1,1,{policy}"
    )
    assert result["gap"] == 1 and policy in str(result["tasks"][0]["candidates"][0]["issues"])


def test_event_flash_segments_cross_midnight_and_refuse_clock_jump():
    report = _event_case("", flashes="A,1,2\nA,3,4\nB,5,6\nB,7,8")
    assert report["segments"][0] == {
        "segment": "A",
        "pairs": 2,
        "offset": 1,
        "residual": 0,
        "midnight": True,
    }
    assert not report["segments"][1]["midnight"]
    with pytest.raises(ValueError, match="重置"):
        _event_case("", flashes="A,3,4\nA,1,2")
    with pytest.raises(ValueError, match="机身"):
        _event_case("", flashes="A,1,3\nA,5,7")
    with pytest.raises(ValueError, match="重复"):
        _event_case("", flashes="A,1,2\nB,1,4")


def test_event_sport_time_windows_use_first_frame_and_task_only():
    choices = "\n".join(f"T1,{i},A,P,入选,已核号,冲线,P1," for i in (1, 3, 5))
    case = _event_case(choices + "\nT2,6,B,P,入选,已核号,起跑,P2,", sport=True)
    assert [row["burst"]["group"] for row in case["tasks"][0]["candidates"]] == [1, 1, 2]
    assert case["tasks"][1]["candidates"][0]["burst"] == {"group": 1, "seconds": 0}


def test_field_companion_recheck_two_bodies_one_stem_late_and_disconnected():
    def event(i, ext, camera, stamp, **extra):
        return {
            "i": i,
            "state": "ready",
            "version": 1,
            "camera": camera,
            "name": "card/012." + ext,
            "digest": str(i),
            "raw": ext in ("CR3", "DNG"),
            "local": stamp,
            **extra,
        }

    raw = event(0, "CR3", "A", 1600)
    other = event(1, "JPG", "B", 1600)
    late = event(1, "JPG", "A", 1600.8, version=3)
    offline = {"i": 1, "state": "offline", "version": 2}
    for rows, why in [
        ([raw, other], "body"),
        ([raw, event(1, "JPEG", "A", 1602)], "local"),
        ([raw | {"utc": 900}, late | {"utc": 800}], "utc"),
        ([raw, late, event(2, "DNG", "A", 1600)], "ambiguous"),
    ]:
        report = field.reconcile(rows)
        assert not report["variants"]
        assert report["variantConflicts"][0]["reason"] == why
        assert report["observed"] == len(rows) and not report["duplicates"]
    result = field.reconcile([other, offline, raw])
    assert result["unresolved"] == {1: "offline"} and not result["variantConflicts"]
    for rows in [
        [late, other, offline, raw, late],
        [raw | {"utc": 600}, late | {"utc": 600, "local": 4200}],
    ]:
        result = field.reconcile(rows)
        assert not result["variantConflicts"] and not result["unresolved"]
        assert result["variants"] == [{"raw": [0], "jpeg": [1]}]
    separate = field.reconcile([raw, late | {"name": "Card/012.JPG"}])
    assert not separate["variants"] and not separate["variantConflicts"]


def test_field_long_session_replay_does_not_merge_ambiguous_transfers():
    events = []
    for i in range(10000):
        pair = i // 2
        events.append({"i": i, "state": "pending", "version": 1})
        if i % 4 == 0:
            events.append({"i": i, "state": "offline", "version": 2})
        ready = {
            "i": i,
            "state": "ready",
            "version": 3,
            "camera": "second" if pair % 10 == 0 and i % 2 else "main",
            "name": f"day-{pair // 1000}/{pair % 1000:04d}." + ("JPG" if i % 2 else "CR3"),
            "raw": i % 2 == 0,
            "digest": str(i),
            "utc": 1712000000 + pair * 8,
        }
        events.append(ready)
        if i % 9 == 0:
            events.append(ready.copy())
    Random(214).shuffle(events)
    result = field.reconcile(events, expected=["main", "second", "third"])
    assert result["observed"] == 10000 and result["missing"] == ["third"]
    assert not result["unresolved"] and not result["duplicates"]
    assert len(result["variants"]) == 4500
    assert len(result["variantConflicts"]) == 500
    assert sum(map(len, result["cameras"].values())) == 10000


def test_presented_frames_require_complete_observed_interval_and_exact_end():
    rows = _clip_rows()
    data = field.review_field({
        "records": rows, "videoStart": 0, "fps": "vfr", "clip": [1.000, 1.057],
        "frameTable": "70 1000000\n71 1040010\n72 1057000\nend 1100000",
        "srt": "1\n00:00:00,999 --> 00:00:01,070\nA\n\n"
               "2\n00:00:01,040 --> 00:00:01,100\nB\n\n"
               "3\n00:00:01,099 --> 00:00:01,101\nC",
    }, rows)
    manual, a, b, c = data["cues"]
    assert (manual["startFrame"], manual["endFrame"]) == (70, 72)
    assert (b["startFrame"], b["endFrame"]) == (71, 73)
    assert a["frameSource"] == c["frameSource"] == "outside"
    assert "startFrame" not in a and "endFrame" not in c
    assert data["video"]["frameCount"] == 3 and "frameTable" not in data["video"]


@pytest.mark.parametrize("extra", [
    {"frameTable": "1 0\n3 30000\nend 60000"}, {"frameTable": "0 0\n1 0\nend 2000"},
    {"frameTable": "0 0\n1 40000"}, {"frameTable": "1 123\nend 122"},
    {"frameTable": "1 0\nend 1000", "fps": "25"}, {"frameTable": []},
    {"videoAnchors": [[10, 10]]}, {"videoEnd": 10, "videoUntil": 10, "videoAnchors": [[17, 20]]},
    {"cueEdits": [[0, 1, 1]]}, {"cueEdits": [[0, -1, 2000]]},
    {"cueEdits": [[1, 0, 2]]}, {"cueEdits": [[0, 0, 1], [0, 1, 2]]},
    {"cueEdits": [[True, 1, 2]]}, {"cueEdits": [[0, 1.5, 2]]},
])
def test_video_invalid_edit_or_timestamps_fail_closed(extra):
    rows = _clip_rows()
    with pytest.raises(ValueError):
        field.review_field({"records": rows, "videoStart": 0, "clip": [0, 1], "fps": "vfr"} | extra, rows)


def test_long_recording_uses_local_drift_and_marks_extrapolation():
    rows = _clip_rows()
    for i, row in enumerate(rows):
        row["local"] = 1771500000 + i * 3600 + min(i, 16-i) * 3.6
    req = {"records": rows, "videoStart": 0, "videoEnd": 8, "videoUntil": 28800,
           "videoAnchors": [[16, 57600]], "clip": [43200, 43200.100],
           "srt": "1\n16:59:59,500 --> 17:00:01,000\n场记"}
    data = field.review_field(req, rows)
    assert data["video"]["segmentsPpm"] == pytest.approx([1000, -1000], abs=0.01)
    assert data["cues"][0]["photos"] == [12] and not data["cues"][0]["extrapolated"]
    assert data["cues"][1]["extrapolated"]
    rows[16]["camera"] = "B"
    with pytest.raises(ValueError, match="同一时间线"):
        field.review_field(req, rows)


def test_retrim_after_offset_reindexes_frames_photos_gaps_and_keeps_original():
    rows = _clip_rows()
    req = {"records": rows, "videoStart": 0, "fps": "25", "audioOffsetMs": 100,
           "clip": [0, 2], "cueEdits": [[1, 1001, 3003]],
           "srt": "7\n00:00:00,500 --> 00:00:01,000\n入场🎬\n扉\n\n"
                  "8\n00:00:02,000 --> 00:00:04,100\n2"}
    manual, a, b = field.review_field(req, rows)["cues"]
    assert a["originalMs"] == [500, 1000] and a["sourceIndex"] == 7
    assert a["photos"] == [1, 2] and (a["startFrame"], a["endFrame"]) == (26, 76)
    assert a["text"] == "入场🎬\n扉" and b["overlapMs"] == 903
    assert not manual["edited"] and a["edited"] and not b["edited"]
    req.pop("cueEdits")
    a, b = field.review_field(req, rows)["cues"][1:]
    assert a["photos"] == [1] and b["gapMs"] == 1000



def test_event_family_members_unconfirmed_never_merge_or_fill_a_group():
    roster = (
        "T1,全家福,A,B,F1+F2,母亲+母亲,1,重要\n"
        "T2,合影,A,B,?+?,亲友+亲友,1,普通\n"
        "T3,敬酒,A,B,?,亲友,1,普通"
    )
    choices = (
        "T1,1,A,L,入选,在场+闭眼,,,\nT1,2,B,R,入选,缺席+遮挡,,,\n"
        "T1,3,B,R,入选,在场+在场,,,\nT2,4,A,L,入选,在场+在场,,,"
    )
    family, unknown, guest = _event_case(choices, roster=roster)["tasks"]
    assert [m["id"] for m in family["members"]] == ["F1", "F2"]
    assert family["count"] == 1 and unknown["count"] == 0
    assert len({m["id"] for t in (unknown, guest) for m in t["members"]}) == 3
    assert "待确认" in str(unknown["issues"])
    first, second = family["candidates"][:2]
    assert first["issues"] == ["母亲 · F2 闭眼"]
    assert second["issues"] == ["母亲 · F1 缺席", "母亲 · F2 未知 · 遮挡"]
    with pytest.raises(ValueError, match="逐人"):
        _event_case("T1,1,A,L,入选,在场,,,", roster=roster)
    for invalid in ("F1+F1", "F1+", "F1+F2+F3"):
        with pytest.raises(ValueError, match="亲属"):
            _event_case("", roster=roster.replace("F1+F2", invalid))


def test_event_wedding_duplicate_content_conflict_and_over_cap():
    choices = (
        "T1,1,A,L,入选,在场,,,\nT1,2,A,L,入选,在场,,,\nT2,3,A,L,备选,在场,,,\nT2,4,B,R,备选,在场,,,"
    )
    result = _event_case(choices)
    assert result["selected"] == 2 and result["excess"] == 1
    urgent = result["tasks"][0]
    assert [r["onlyAngle"] for r in urgent["candidates"]] == [False, True]
    copies = _event_case(choices, same=True)["tasks"][0]
    assert copies["unique"] and not any(r["onlyAngle"] for r in copies["candidates"])
    conflict = _event_case(choices + "\nT2,4,A,L,驳回,背影,,,角度存疑")["tasks"][0]
    assert conflict["missingCameras"] == ["B"]
    assert not conflict["candidates"][1]["onlyAngle"]
    assert [v["camera"] for v in conflict["candidates"][1]["sources"]] == ["B", "A"]
    assert _event_case(choices + "\nT2,4,A,L,撤回,背影,,,")["tasks"][0] == urgent


def test_event_segment_mapping_drift_midnight_and_ambiguous_reset():
    from pixcull import studio_event

    def review(flashes):
        instants = [86370, 86372, 86470, 86472.1, 86420, 86422.2, 86499, 86400, 86402, 86480, 86482]
        return studio_event.review(
            {
                "kind": "wedding",
                "roster": "T,仪式,A,B,F,新人,1,普通",
                "choices": "T,5,A,L,入选,在场,,,\nT,6,B,R,备选,在场,,,\nT,7,A,L,入选,在场,,,",
                "flashes": flashes,
                "cap": 0,
            },
            11,
            lambda i: {
                "camera": 1 if i in (0, 2, 4, 6, 7, 9) else 2,
                "local": instants[i],
                "digest": str(i),
                "utc": None,
            },
            set(),
        )

    result = review("A,1,2\nA,3,4")
    assert result["timeline"][0]["ppm"] == pytest.approx(1000)
    assert result["segments"][0]["midnight"]
    a, outside, b = result["tasks"][0]["candidates"]
    assert a["clock"]["ms"] == 86422050 and b["clock"]["ms"] == 86422200
    assert outside["clock"] is None
    reset = review("A,1,2\nA,3,4\nB,8,9\nB,10,11")
    assert reset["timeline"][1]["reset"]
    assert all(r["clock"] is None for r in reset["tasks"][0]["candidates"])
    assert "camera" not in str(reset["timeline"])


@pytest.mark.parametrize("header", [True, False])
def test_event_roster_limit_counts_records_not_header(header):
    prefix = "任务,环节,主机,副机,亲属代号,称谓,最低,优先级\n" if header else ""
    roster = prefix + "".join(f"W{i},仪式,A,B,F{i},来宾,1,重要\n" for i in range(300))
    assert len(_event_case("", roster=roster)["tasks"]) == 300
    with pytest.raises(ValueError, match="最多 300"):
        _event_case("", roster=roster + "X,仪式,A,B,F301,来宾,1,重要")


def _race_review(roster, choices, **opts):
    from pixcull import studio_event

    def source(i):
        return {"digest": str(i), "utc": 100.0 + i, "camera": i % 2 + 1, "local": 100.0 + i}

    return studio_event.review(
        dict(kind="sport", cap=0, roster=roster, choices=choices, **opts), 12, source, set()
    )


def test_sport_relay_reissued_number_and_lane_need_specific_confirmation():
    roster = (
        "任务,场次,组别,道次,号码,选手代号,最低,权限,棒次,原号码\n"
        "A,决赛,甲,4,002,R1,1,已授权,1,\n"
        "B,决赛,甲,4,002,R2,1,已授权,2,\n"
        "C,决赛,甲,6,004,R3,1,已授权,,002\n"
        "D,重赛,甲,6,004,R4,1,已授权,,"
    )
    picks = "\n".join(f"{key},{i},侧,P,入选,已核号,交接,R{i}," for i, key in enumerate("ABCD", 1))
    review = _race_review(roster, picks)
    a, b, c, d = review["tasks"]
    assert a["leg"] == "1" and "接力" in str(a["issues"]) and "重号" in str(b["issues"])
    assert c["previous"] == "002" and "换号" in str(c["issues"])
    assert not d["issues"] and review["gap"] == 3
    confirmation = {"key": "B", "identity": "R2", "ticket": b["check"], "reason": "已核第二棒"}
    ok = _race_review(roster, picks, rosterChecks=[confirmation])
    assert ok["gap"] == 2 and ok["tasks"][1]["confirmed"] == "已核第二棒"
    assert ok["tasks"][0]["issues"] and ok["tasks"][2]["issues"]
    for change in ({"ticket": a["check"]}, {"identity": "R1"}, {"reason": ""}, {"key": "X"}):
        with pytest.raises(ValueError, match="名册复核"):
            _race_review(roster, picks, rosterChecks=[confirmation | change])
    with pytest.raises(ValueError, match="名册复核"):
        _race_review(roster.replace("决赛", "预赛"), picks, rosterChecks=[confirmation])


def test_sport_same_lane_changed_identity_and_restrictions_do_not_propagate_approvals():
    roster = (
        "A,早场,甲,1,07,X,1,已授权\nB,早场,甲,1,7,Y,1,已授权\n"
        "C,早场,甲,3,08,X,1,禁发\nD,晚场,甲,1,07,X,1,已授权"
    )
    picks = "A,1,主,P,入选,已核号,起跑,X,\nD,3,主,P,入选,已核号,起跑,X,"
    a, b, c, d = _race_review(roster, picks)["tasks"]
    assert "换号" in str(a["issues"]) and "同道" in str(b["issues"])
    assert a["scope"][2] == "07" and b["scope"][2] == "7"
    assert c["policy"] == "禁发" and d["count"] == 1
    valid = [{"key": "A", "identity": "X", "ticket": a["check"], "reason": "已核"}]
    after = _race_review(roster, picks, rosterChecks=valid)["tasks"][0]
    assert after["count"] == 0 and "限制" in str(after["issues"])


def test_sport_audit_includes_later_conflicts_unknown_people_and_replayed_files():
    roster = "A,决赛,甲,1,007,P1,1,已授权\nB,重赛,甲,1,007,P2,1,已授权"
    choices = (
        "A,1,主,ONE,入选,已核号,起跑,P1,\nA,2,主,ONE,备选,待核号,起跑,P1,\n"
        "A,2,主,TWO,入选,已核号,起跑,P2,\nA,3,副,TWO,入选,多人同框,冲线,P1,\n"
        "A,4,副,TWO,入选,逆光,腾空,P1,\nB,5,主,ONE,入选,侧身,冲线,P2,"
    )
    a, b = _race_review(roster, choices)["tasks"]
    conflict, shared, dark = a["candidates"][1], a["candidates"][-1], a["candidates"][2]
    assert conflict["attempt"] and "收件代号不符" in str(conflict["issues"])
    assert "多人同框" in str(shared["issues"])
    assert "未识别" in str(dark["issues"]) and "未识别" in str(b["candidates"][0]["issues"])
    assert a["count"] == 1 and a["held"] == 3 and b["held"] == 1
    assert "P2" in str(conflict["sources"])
    assert all(r["burst"] for r in a["candidates"])
    assert all("digest" not in r for t in (a, b) for r in t["candidates"])


def test_sport_burst_uses_common_flashes_without_extrapolating_or_merging_similar_bibs():
    from pixcull import studio_event

    clocks = [0, 100, 20, 120, 2, 103, 104, 125, 3]

    def source(i):
        return {
            "camera": "A" if i in (0, 2, 4, 8) else "B",
            "local": clocks[i],
            "utc": 0,
            "digest": str(i),
        }

    params = {
        "kind": "sport",
        "cap": 0,
        "window": 1,
        "flashes": "S,1,2\nS,3,4",
        "roster": "X,预赛,甲,1,072,R,1,已授权\nY,预赛,甲,2,72,Q,1,已授权",
        "choices": "X,5,A,P,入选,已核号,起跑,R,\nX,7,B,Q,备选,已核号,途中,R,\n"
        "X,8,B,Q,备选,待核号,冲线,R,\nY,9,A,P,入选,已核号,起跑,Q,",
    }
    first = studio_event.review(params, 9, source, set())["tasks"][0]
    assert first["similar"] == ["72"] and first["count"] == 0
    assert [r["burst"]["group"] if r["burst"] else None for r in first["candidates"]] == [
        1,
        2,
        None,
    ]
    params["choices"] += "\nX,6,B,Q,备选,待核号,起跑,R,"
    after, isolated = studio_event.review(params, 9, source, set())["tasks"]
    rows = after["candidates"]
    assert rows[1]["i"] == 5 and rows[1]["burst"] == {"group": 1, "seconds": 1}
    assert rows[2]["burst"]["group"] == 2 and rows[-1]["timeBase"] is None
    assert [r["i"] for r in isolated["candidates"]] == [8]
    assert not isolated["count"] and "前导零" in str(isolated["issues"])


def test_sport_phases_only_count_named_roles_never_drop_a_soft_peak():
    roster = "J,决赛,乙,3,072,F,1,已授权"
    rows = "J,1,A,P,入选,已核号,腾空,F,峰值偏糊\nJ,2,B,Q,备选,已核号,腾空,F,清晰备选"
    task = _race_review(roster, rows)["tasks"][0]
    assert task["count"] == 1 and [r["vote"] for r in task["candidates"]] == ["入选", "备选"]
    assert all(r["phase"] == "腾空" for r in task["candidates"])


def test_wild_source_crop_boundaries_orientation_and_invalid_inputs(tmp_path, monkeypatch):
    import base64
    import io

    monkeypatch.setattr(studio, "_base", lambda: tmp_path / "studio")
    folder = tmp_path / "input"
    folder.mkdir()
    exif = Image.Exif()
    exif[274] = 6
    exif[42033] = "camera-private"
    image = Image.new("RGB", (200, 320), "red")
    image.paste("blue", (0, 0, 200, 90))
    image.save(folder / "a.jpg", exif=exif)
    uid = studio.create("personal", folder)
    job = studio.command({"action":"open", "id":uid})
    req = {
        "action": "wildLoupe",
        "id": uid,
        "itemOrder": job["itemOrder"],
        "revision": 0,
        "indices": [0],
        "preview": [320, 200],
        "points": [[0, 0], [0.3, 0], [0, 0], [1, 1], [0.5, 0.5]],
    }
    data = studio.command(req)
    assert data["size"] == [320, 200] and data["span"] == 96 and data["distinct"]
    left, right, middle = data["crops"]
    assert left["edge"] and right["edge"] and not middle["edge"]
    assert (right["x"], right["y"]) == (319, 199)
    for item, channel in ((left, 0), (right, 2)):
        with Image.open(io.BytesIO(base64.b64decode(item["data"]))) as tile:
            assert (
                not tile.getexif()
                and tile.size == (96, 96)
                and tile.getpixel((48, 48))[channel] > 240
            )
            assert tile.getpixel((0, 0) if item is left else (95, 95))[-1] == 0
    assert "camera-private" not in str(data)
    tiny = studio.command(req | {"points": [[0, 0], [0.299, 0], [0, 0], [0.01, 0], [1, 1]]})
    assert tiny["span"] == 95 and not tiny["distinct"]
    for change in (
        {"points": req["points"][:-1]},
        {"points": [[True, 0]] * 5},
        {"points": [[0.1, float("nan")]] * 5},
        {"indices": [0, 0]},
        {"preview": [200, 320]},
        {"itemOrder": "stale"},
        {"revision": 1},
    ):
        with pytest.raises(ValueError):
            studio.command(req | change)


def test_wild_source_refuses_pressure_then_rechecks_identity_after_decode(tmp_path, monkeypatch):
    from pixcull import studio_edit

    monkeypatch.setattr(studio, "_base", lambda: tmp_path / "studio")
    folder = tmp_path / "input"
    folder.mkdir()
    src = folder / "a.jpg"
    Image.new("RGB", (256, 180), "green").save(src)
    uid = studio.create("personal", folder)
    studio.command(
        {"action": "edit", "id": uid, "revision": 0, "indices": [0], "value": {"rotate": 1}}
    )
    job = studio.command({"action": "open", "id": uid})
    req = {
        "action": "wildLoupe",
        "id": uid,
        "itemOrder": job["itemOrder"],
        "revision": 1,
        "indices": [0],
        "preview": [180, 256],
        "points": [[0, 0], [1, 1], [0.1, 0.2], [0.5, 0.4], [0.7, 0.8]],
    }
    monkeypatch.setattr(studio, "_analysis_pause", lambda _: "pressure")
    draw = studio_edit.render
    monkeypatch.setattr(studio_edit, "render", lambda *_: pytest.fail("decoded while paused"))
    with pytest.raises(ValueError, match="紧张"):
        studio.command(req)
    monkeypatch.setattr(studio, "_analysis_pause", lambda _: None)
    monkeypatch.setattr(studio_edit, "render", draw)
    result = studio.command(req)
    assert result["basis"] == "当前配方" and result["size"] == [180, 256]

    def swapped(*args):
        im = draw(*args)
        stamp = src.stat()
        other = tmp_path / "swap"
        other.write_bytes(src.read_bytes())
        os.utime(other, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        other.replace(src)
        return im

    monkeypatch.setattr(studio_edit, "render", swapped)
    with pytest.raises(ValueError, match="变化"):
        studio.command(req)


def test_stage_sync_rejects_false_precision_ambiguous_anchors_and_extrapolation():
    from pixcull.studio_event import stage_timeline

    rows = [
        {"camera": "AB"[n % 2], "local": t, "utc": t - 3600, "precisionMs": 1}
        for n, t in enumerate([95, 100, 105.04, 110, 115, 120, 117, 122])
    ]
    req = {"indices": list(range(8)), "windowMs": 50, "flashes": "T,1,2\nT,5,6"}
    data = stage_timeline(req, 8, rows.__getitem__)
    stamps = data["rows"]
    assert stamps[2]["ms"] - stamps[3]["ms"] == 40 and data["segments"][0]["fitOnly"]
    assert "ms" not in stamps[-1] and "ms" not in stamps[-2]
    assert stamps[0]["camera"] == stamps[2]["camera"] != stamps[1]["camera"]
    for invalid in (
        {"indices": [0, 1, 4]},
        {"indices": [0, 0]},
        {"windowMs": True},
        {"windowMs": 0},
        {"flashes": "T,1,2"},
        {"flashes": "T,1,2\nT,4,3"},
    ):
        with pytest.raises(ValueError):
            stage_timeline(req | invalid, 8, rows.__getitem__)
    ambiguous = stage_timeline(req | {"flashes": "T,1,2\nT,5,6\nU,3,4\nU,7,8"}, 8, rows.__getitem__)
    assert "唯一" in ambiguous["rows"][2]["reason"] and "ms" not in ambiguous["rows"][2]
    rows[0]["precisionMs"] = 1000
    with pytest.raises(ValueError, match="精度"):
        stage_timeline(req, 8, rows.__getitem__)
    rows[1]["camera"] = None
    rows[2]["utc"] = None
    uncalibrated = stage_timeline(req | {"flashes": ""}, 8, rows.__getitem__)["rows"]
    assert all(r.get("reason") for r in uncalibrated[:3]) and uncalibrated[3]["segment"] == "UTC"


def test_stage_sync_reads_local_metadata_once_without_digest_and_rechecks_first(
    tmp_path, monkeypatch
):
    from pixcull import studio_event

    monkeypatch.setattr(studio, "_base", lambda: tmp_path / "storage")
    folder = tmp_path / "images"
    folder.mkdir()
    for n in (0, 1):
        exif = Image.Exif()
        exif[42033] = f"device-private-{n}"
        exif[36867] = f"2026:01:0{n + 1} " + ("23:59:59" if not n else "00:00:00")
        exif[37521] = ("990", "010")[n]
        exif[36881] = "+08:00"
        Image.new("RGB", (120, 72), "blue").save(folder / f"{n}.jpg", exif=exif)
    uid = studio.create("personal", folder)
    order = studio.command({"action": "open", "id": uid})["itemOrder"]
    request = {
        "id": uid,
        "revision": 0,
        "action": "stageSync",
        "indices": [0, 1],
        "windowMs": 50,
        "itemOrder": order,
    }
    monkeypatch.setattr(studio_event, "digest", lambda *_: pytest.fail("unexpected file hash"))
    report = studio.command(request)
    a, b = report["rows"]
    assert "device-private" not in str(report) and b["ms"] - a["ms"] == 20
    describe = field.describe

    def replace(path):
        info = describe(path)
        if path.name == "1.jpg":
            first = folder / "0.jpg"
            stamp = first.stat()
            temp = tmp_path / "incoming"
            temp.write_bytes(first.read_bytes())
            os.utime(temp, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            temp.replace(first)
        return info

    monkeypatch.setattr(field, "describe", replace)
    with pytest.raises(ValueError, match="原片"):
        studio.command(request)
    with pytest.raises(ValueError, match="项目"):
        studio.command(request | {"revision": 1})


@pytest.mark.parametrize(
    "extra,reason",
    [
        ({"clockSource": "file"}, "fileTime"),
        ({"clockSource": "unknown"}, "unknownTime"),
        ({"clockIssue": "invalidZone"}, "invalidZone"),
        ({"clockIssue": "invalidFraction"}, "invalidFraction"),
    ],
)
def test_untrusted_capture_excluded_from_field_and_clip(extra, reason):
    rows = [
        {
            "i": i,
            "name": f"{i}.jpg",
            "state": "ready",
            "digest": str(i),
            "camera": "AB"[i % 2],
            "clockSource": "capture",
            "utc": (i // 2) * 30,
            "local": (i // 2) * 30,
        }
        for i in range(6)
    ]
    rows[0].update(extra)
    req = {"records": rows, "videoStart": 1, "clip": [0, 1]}
    data = field.review_field(req, rows)
    point = data["timeline"][0]
    assert point["issue"] == reason and point["at"] is None and not point["adjusted"]
    assert data["cues"][0]["photos"] == [1] and data["video"]["skipped"] == 1
    with pytest.raises(ValueError, match="拍摄时间"):
        field.review_field(req | {"videoStart": 0}, rows)
    with pytest.raises(ValueError, match="拍摄时间"):
        field.review_field(req | {"pairs": [[0, 1], [2, 3]]}, rows)
    rows[0].update(name="abc.cr3", raw=True)
    rows[1]["name"] = "abc.jpg"
    rows[1]["camera"] = "A"
    assert field.reconcile(rows)["variantConflicts"][0]["reason"] == reason


def test_clock_local_step_hidden_by_small_global_residual_and_outer_range():
    rows = []
    for a, b in [(0, 0), (1500, 1500), (1510, 1511), (3000, 3001)]:
        for body, stamp in (("A", a), ("B", b)):
            i = len(rows)
            rows.append(
                {
                    "i": i,
                    "name": str(i),
                    "state": "ready",
                    "digest": str(i),
                    "camera": body,
                    "clockSource": "capture",
                    "local": stamp,
                    "precisionMs": 1,
                }
            )
    req = {"records": rows, "pairs": [[0, 1], [2, 3], [4, 5], [6, 7]]}
    with pytest.raises(ValueError, match="跳变"):
        field.review_field(req, rows)
    rows[5]["local"] = 1510
    points = field.review_field(req | {"pairs": [[4, 5], [2, 3]]}, rows)["timeline"]
    assert [p["i"] for p in points if p.get("extrapolated")] == [0, 6]
    assert [p["i"] for p in points if p["adjusted"]] == [0, 2, 4, 6]
    assert rows[6]["local"] == 3000


def test_stage_never_uses_edit_date_as_utc_or_flash():
    from pixcull.studio_event import stage_timeline

    rows = [
        {"camera": "AB"[i % 2], "local": t, "utc": t, "precisionMs": 1, "clockSource": "capture"}
        for i, t in enumerate([0, 1, 8, 9, 20, 21])
    ]
    rows[2]["clockSource"] = "file"
    rows[3]["clockIssue"] = "invalidFraction"
    req = {"indices": list(range(6)), "windowMs": 50}
    for flashes in ("", "T,1,2\nT,5,6"):
        report = stage_timeline(req | {"flashes": flashes}, 6, rows.__getitem__)
        assert all("ms" not in p and "可信拍摄时间" in p["reason"] for p in report["rows"][2:4])
    with pytest.raises(ValueError, match="不能校准"):
        stage_timeline(req | {"flashes": "T,3,4\nT,5,6"}, 6, rows.__getitem__)


def test_transfer_rejects_missing_end_even_with_tolerant_decoder(tmp_path, monkeypatch):
    from PIL import ImageFile

    monkeypatch.setattr(ImageFile, "LOAD_TRUNCATED_IMAGES", True)
    path = tmp_path / "transfer.jpg"
    Image.new("RGB", (128, 64), "tan").save(path, comment=b"embedded\xff\xd9")
    complete = path.read_bytes()
    for payload, expected in [(complete[:-2], "unreadable"), (complete + b"trailer", "ready")]:
        path.write_bytes(payload)
        os.utime(path, (1712000000, 1712000000))
        row = field.read(0, {"name": path.name}, lambda: path, 1712000100)
        assert row["state"] == expected
        assert ("digest" in row) == (expected == "ready")
        assert ImageFile.LOAD_TRUNCATED_IMAGES


@pytest.mark.parametrize("links", [False, True])
def test_field_restrictions_cover_names_clocks_copies_and_prior_feedback(links):
    text = "00:00-00:10 入场 1张"
    rows = [{"name": name} for name in ("入场.jpg", "b.jpg", "c.jpg", "d.jpg", "e.jpg")]
    saved = {
        "items": [
            {"raw": text, "indices": [0, 1, 2, 3], "forbidden": False},
            {"raw": "禁发 胸牌", "indices": [0], "forbidden": True},
        ],
        "cancelled": [1],
    }
    req = {
        "text": text,
        "transferred": True,
        "captureTimes": [None, 30, 120, 180, 240],
        "duplicates": [[0, 2], [3, 1]],
        "includeLinks": links,
        "feedback": {"0": {"confirmed": [1, 2]}},
    }
    result = field.milestones(req, rows, brief=saved)
    stage = result["stages"][0]
    assert stage["state"] == "review" and not stage["counted"]
    assert stage["evidence"] == [4] and stage["reasons"] == [["time"]]
    assert result["restricted"] == [0, 1, 2, 3]
    assert stage["withheld"] == 2 and not stage["held"]
    # Missing transfer evidence still wins. A stale confirmation cannot waive it.
    offline = field.milestones(req | {"unavailable": [4]}, rows, brief=saved)["stages"][0]
    assert offline["state"] == "waiting" and not offline["alert"]
    assert req["feedback"]["0"]["confirmed"] == [1, 2]
    assert field.milestones(req | {"includeLinks": False}, rows)["stages"][0]["state"] == "met"


@pytest.mark.parametrize(("edits", "reason"), [
    ({"fraction": "123456781"}, "utc"),
    ({"fraction": "123456780"}, None),
    ({"fraction": None}, "precision"),
    ({"camera": None}, "unknownBody"),
    ({"clockSource": "file"}, "fileTime"),
])
def test_field_actual_capture_evidence_matches_card_precision(edits, reason):
    row = {
        "i": 0, "name": "shot.CR3", "raw": True, "state": "ready", "digest": "raw",
        "camera": "A", "clockSource": "capture", "utc": 1723000000.1234567,
        "clockSecond": 1723000000, "fraction": "12345678",
    }
    other = row | {"i": 1, "name": "shot.JPG", "raw": False, "digest": "jpeg"} | edits
    result = field.reconcile([other, row])
    if reason:
        assert not result["variants"]
        assert result["variantConflicts"][0]["reason"] == reason
    else:
        assert result["variants"] == [{"raw": [0], "jpeg": [1]}]


def test_offline_exclusion_cannot_mask_a_reconnected_copy():
    rows = [{"name": "敬茶_A.jpg"}, {"name": "敬茶_B.jpg"}]
    req = {"text": "敬茶 1张", "feedback": {"0": {"dismissed": [0], "inspected": True}},
           "duplicates": [[0, 1]], "transferred": True}
    held = field.milestones(req | {"unavailable": [0]}, rows)["stages"][0]
    assert held["heldDismissals"] == [0] and held["transferPending"]
    assert held["state"] == "waiting" and not held["alert"] and held["evidence"] == [1]
    restored = field.milestones(req, rows)["stages"][0]
    assert not restored["heldDismissals"] and not restored["transferPending"]
    assert restored["state"] == "gap" and restored["alert"] and not restored["evidence"]
    req.update(transferred=False, feedback={"0": {"confirmed": [0]}})
    stage = field.milestones(req, rows)["stages"][0]
    assert stage["state"] == "met" and stage["transferPending"] and not stage["alert"]
