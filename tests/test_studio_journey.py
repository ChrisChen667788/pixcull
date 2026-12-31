"""Independent local itinerary tests. Synthetic EXIF, no physical media required."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Event

import pytest
from PIL import Image
from PIL.TiffImagePlugin import IFDRational

from pixcull import studio
from pixcull import studio_journey as journey


@pytest.fixture
def tour(tmp_path, monkeypatch, request):
    monkeypatch.setattr(studio, "_base", lambda: tmp_path.resolve() / "studio")
    monkeypatch.setattr(journey, "_TOURS", {})
    photos = tmp_path.resolve() / "trip"
    photos.mkdir()
    for i in range(30):
        tags = Image.Exif()
        at = datetime(2026, 2, 1, 23, 59, 58) + timedelta(seconds=i)
        tags.update(
            {
                36867: at.strftime("%Y:%m:%d %H:%M:%S"),
                42033: "not-for-export",
                37386: 24,
                37380: IFDRational([-2, 0, 2][i % 3], 1),
            }
        )
        if i < 28:
            tags[36881] = "+09:00" if i < 25 else "-06:00"
        if getattr(request, "param", None) == "invalid":
            if i == 0:
                tags[306] = tags.pop(36867)
                tags[36880] = "+09:00"
            elif i == 1:
                tags[36881] = "+14:30"
            elif i == 2:
                tags[37521] = "0?"
        if i < 27:
            tags[34853] = {1: "N", 2: (22.0, 12.0, 1.0), 3: "E", 4: (33.0, 44.0, 55.0)}
        Image.new("RGB", (36, 36), (i, 50, 30)).save(photos / f"travel-{i:03}.jpg", exif=tags)
    uid = studio.create("personal", photos)
    view = studio.command({"action": "open", "id": uid})

    def call(verb, **params):
        return studio.command(
            {
                "id": uid,
                "revision": 0,
                "itemOrder": view["itemOrder"],
                "action": "journey" + verb,
                **(
                    {"indices": list(range(30)), "confirm": True, "levels": [-2, 0, 2], "gap": 5}
                    if verb in ("Begin", "Verify")
                    else {}
                ),
                **params,
            }
        )

    return call, photos, uid


def finish(call, **kw):
    ticket = call("Begin", **kw)["ticket"]
    start = 0
    while True:
        result = call("Next", ticket=ticket, start=start)
        assert result["done"] > start
        start = result["done"]
        if "groups" in result:
            return result
        assert result.keys() == {"done", "restMs"}


def test_trip_joins_cross_page_cycle_and_no_exif_leaks(tour, monkeypatch):
    call, photos, uid = tour
    monkeypatch.setattr(
        journey.budget, "status", lambda _: {"reason": "quiet", "batch": 2, "limit": 1}
    )
    report = finish(call, zone=0)
    assert report["done"] == 30 and report["zoneCount"] == 2 and report["unknownZone"] == 2
    assert report["groups"][0] == {
        "cover": 1,
        "members": [0, 1, 2],
        "place": "地点 1",
        "day": "2026-02-01",
        "period": "日间",
    }
    assert [i for row in report["groups"] for i in row["members"]] == list(range(30))
    assert all(len(row["members"]) == 1 for row in report["groups"] if row["cover"] >= 24)
    assert report["groups"][-1]["day"] == report["groups"][-1]["place"] == ""
    assert report["groups"][-1]["period"] == "未确定"
    assert report["groups"][-4]["day"] == "2026-02-02"
    for value in (
        "not-for-export",
        "travel-",
        "22.2",
        "33.7",
        "09:00",
        "06:00",
        "camera",
        "signature",
        "local",
        "model",
    ):
        assert value not in json.dumps(report)
    assert not journey._TOURS
    assert call("Verify", stamp=report["stamp"]) == {"stamp": report["stamp"]}
    (photos / "travel-004.jpg").write_bytes(b"changed")
    with pytest.raises(ValueError):
        call("Verify", stamp=report["stamp"])
    assert studio._load(studio._project(uid) / "state.json")["revision"] == 0


def test_trip_permission_boundaries_no_auto_resume_and_stale_inventory(tour, monkeypatch):
    call, photos, uid = tour
    for change in (
        {"zone": True},
        {"zone": 1},
        {"zone": -735},
        {"levels": [-2, False, 2]},
        {"confirm": 1},
        {"indices": [1, 1]},
        {"indices": [1, 0]},
        {"itemOrder": "stale"},
        {"revision": False},
        {"indices": list(range(1201))},
    ):
        with pytest.raises(ValueError):
            call("Begin", **change)
    ticket = call("Begin")["ticket"]
    first = call("Next", ticket=ticket, start=0)
    with pytest.raises(ValueError, match="进度"):
        call("Next", ticket=ticket, start=0)
    assert call("Cancel", ticket=ticket)["cancelled"]
    with pytest.raises(ValueError):
        call("Next", ticket=ticket, start=first["done"])
    ticket = call("Begin")["ticket"]
    journey._TOURS[ticket].seen -= 301
    with pytest.raises(ValueError, match="过期"):
        call("Next", ticket=ticket, start=0)
    ticket = call("Begin")["ticket"]
    first = call("Next", ticket=ticket, start=0)
    (photos / "travel-000.jpg").unlink()
    with pytest.raises(ValueError):
        while True:
            first = call("Next", ticket=ticket, start=first["done"])
    assert not journey._TOURS


def test_trip_abort_cancels_late_work_without_poisoning_the_next_tour(tour, monkeypatch):
    call, _, _ = tour
    entered, release = Event(), Event()
    original = journey._frame

    def held(*a):
        entered.set()
        assert release.wait(5)
        return original(*a)

    monkeypatch.setattr(journey, "_frame", held)
    ticket = call("Begin", indices=[0])["ticket"]
    with ThreadPoolExecutor(1) as workers:
        job = workers.submit(call, "Next", ticket=ticket, start=0)
        try:
            assert entered.wait(3)
            with pytest.raises(ValueError, match="进度"):
                call("Next", ticket=ticket, start=0)
            assert call("Cancel", ticket=ticket)["cancelled"]
        finally:
            release.set()
        with pytest.raises(ValueError, match="已停止"):
            job.result(timeout=5)
    assert finish(call, indices=[0, 1, 2])["groups"][0]["period"] == "夜间"


def test_trip_long_catalog_keeps_single_frames_and_scans_catalog_only_at_ends(tour, monkeypatch):
    call, _, _ = tour
    checks = []
    validate = journey._validate
    monkeypatch.setattr(journey, "_validate", lambda *a: checks.append(1) or validate(*a))
    finish(call)
    assert len(checks) == 2
    records = [
        {
            "i": i,
            "camera": "a",
            "focal": 35,
            "site": 1,
            "zone": None,
            "ev": 0,
            "local": i,
            "utc": None,
        }
        for i in range(1200)
    ]
    from types import SimpleNamespace

    result = journey._group(SimpleNamespace(records=records, gap=3, levels=(-2, 0, 2), zone=None))
    assert [r["members"] for r in result["groups"]] == [[i] for i in range(1200)]


def test_trip_pressure_stops_before_next_decode_and_releases_budget(tour, monkeypatch):
    from pixcull.studio_resources import Budget

    call, _, _ = tour
    # Exercise the RAW guard on a lightweight synthetic JPEG, without a RAW decoder.
    monkeypatch.setattr(journey, "RAW_EXTS", {".jpg"})
    clock = [0]
    pressure = [1]
    policy = Budget(probe=lambda: (0.0, pressure[0]), clock=lambda: clock[0])
    monkeypatch.setattr(journey, "budget", policy)
    read = journey._frame
    seen = []

    def decode(*args):
        seen.append(args[1])
        if len(seen) == 1:
            pressure[0] = 4
            clock[0] += 4
        return read(*args)

    monkeypatch.setattr(journey, "_frame", decode)
    ticket = call("Begin", indices=[0, 1, 2])["ticket"]
    assert call("Next", ticket=ticket, start=0) == {"done": 1, "paused": True}
    assert call("Next", ticket=ticket, start=1) == {"done": 1, "paused": True}
    assert seen == [0] and policy._active == policy._large == 0
    pressure[0] = 1
    clock[0] += 4
    recovered = call("Next", ticket=ticket, start=1)
    assert recovered["done"] == 3 and seen == [0, 1, 2]
    assert recovered["groups"][0]["members"] == seen
    assert ticket not in journey._TOURS


@pytest.mark.parametrize("tour", ["invalid"], indirect=True)
def test_trip_cannot_turn_edit_dates_or_damaged_zone_into_brackets(tour):
    call, _, _ = tour
    for zone in (None, 0):
        data = finish(call, zone=zone)
        assert data["unknownZone"] == 5
        assert [r["members"] for r in data["groups"][:3]] == [[0], [1], [2]]
        assert all(not r["day"] and r["period"] == "未确定" for r in data["groups"][:3])
