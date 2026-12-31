"""Resource control must preserve cancellation, project isolation and recovery."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest

from pixcull import studio_recognizer, studio_resources, studio_thumbnails
from pixcull.studio_resources import Budget


def test_pressure_hold_and_manual_override(monkeypatch):
    monkeypatch.setattr(studio_resources.os, "cpu_count", lambda: 10)
    now = [0]
    metrics = [1.5, 1]
    gate = Budget(lambda: tuple(metrics), lambda: now[0])
    assert gate.status("a") == {"mode": "auto", "limit": 1, "batch": 2, "reason": "load"}
    metrics[:] = [0.3, 2]
    now[0] = 1
    assert gate.status("a")["reason"] == "load"
    now[0] = 4
    assert gate.status("b")["reason"] == "memory"
    metrics[:] = [0.2, 1]
    now[0] = 14
    assert gate.status("a")["limit"] == 1
    metrics[0] = 1.0
    now[0] = 28
    assert gate.status("b")["limit"] == 1
    metrics[:] = [0.5, None]
    now[0] = 33
    gate.configure("a", "quiet")
    assert gate.status("b")["limit"] == 4
    assert gate.status("a")["reason"] == "quiet"
    with pytest.raises(ValueError):
        gate.configure("a", True)
    gate.configure("a", "auto")
    assert gate.status("a")["batch"] == 12


def test_missing_probe(monkeypatch):
    monkeypatch.delattr(studio_resources.os, "getloadavg", raising=False)
    monkeypatch.setattr(studio_resources, "pressure", lambda: None)
    assert studio_resources.sample() == (None, None)


def test_pressure_shares_lanes_with_large_preview_and_discards_cancelled_job(monkeypatch):
    gate = Budget(lambda: (2, None))
    monkeypatch.setattr(studio_thumbnails, "budget", gate)
    pool = studio_thumbnails.ThumbnailPool(timeout=3)
    attempted = Event()
    calls = []

    class SignalledSet(set):
        def add(self, key):
            super().add(key)
            attempted.set()

    pool.active = SignalledSet()
    with ThreadPoolExecutor(1) as threads:
        with gate.slot("one", large=True):
            job = threads.submit(pool.get, "two", 1, lambda: calls.append(1))
            assert attempted.wait(2)
            pool.control("two", {"action": "thumbCancel"})
        with pytest.raises(ValueError, match="取消"):
            job.result(2)
    assert not calls
    assert pool.get("two", 1, lambda: b"safe") == b"safe"
    with gate.slot("one", large=True):
        assert pool.get("two", 1, lambda: pytest.fail("cache miss")) == b"safe"


def test_failed_preview_releases_slot():
    gate = Budget(lambda: (0, None))
    with pytest.raises(RuntimeError), gate.slot("one", large=True):
        raise RuntimeError
    with (
        gate.slot("two", large=True),
        pytest.raises(ValueError, match="超时"),
        gate.slot("one", large=True, deadline=0),
    ):
        pytest.fail("double decode")


def test_repeated_restarts_are_limited_without_replaying_audio(monkeypatch):
    now = [0]
    monkeypatch.setattr(studio_recognizer, "time", SimpleNamespace(monotonic=lambda: now[0]))
    model = studio_recognizer.LocalRecognizer()
    launches = []

    def fail():
        launches.append(now[0])
        raise TimeoutError

    monkeypatch.setattr(model, "_start", fail)
    for now[0] in (2, 15, 35):
        with pytest.raises(studio_recognizer.RecognitionInterruptedError, match="已丢弃"):
            model.transcribe(None)
    for now[0] in (38, 55, 94):
        with pytest.raises(studio_recognizer.RecognitionInterruptedError, match="暂停加载"):
            model.transcribe([2], on_ready=lambda: pytest.fail("no request should start"))
    stop = Event()
    stop.set()
    with pytest.raises(studio_recognizer.RecognitionCancelledError):
        model.transcribe([3], cancel_event=stop)
    now[0] = 96
    with pytest.raises(studio_recognizer.RecognitionInterruptedError, match="已丢弃"):
        model.transcribe([4])
    assert launches == [2, 15, 35, 96]


def test_delay_reacts_to_load_without_delaying_normal_or_manual_stop():
    assert studio_resources.rest_ms(None, 90000) == 0
    assert studio_resources.rest_ms("load", 25) == 35
    assert studio_resources.rest_ms("load", 1200) == 600
    assert studio_resources.rest_ms("quiet", 25) == 160
    assert studio_resources.rest_ms("memory", 90000) == 2000


def test_preview_drops_waiting_and_late_epochs(tmp_path, monkeypatch):
    from contextlib import contextmanager

    from pixcull import studio, studio_edit

    waiting, finish = Event(), Event()
    rendered = []

    @contextmanager
    def hold_first(*args, **kwargs):
        if not waiting.is_set():
            waiting.set()
            assert finish.wait(3)
        yield

    monkeypatch.setattr(studio.budget, "slot", hold_first)
    monkeypatch.setattr(studio, "_project", lambda uid: tmp_path)
    monkeypatch.setattr(studio, "source_for", lambda *a: "image")
    monkeypatch.setattr(studio_edit, "jpeg", lambda path, recipe, side: rendered.append(recipe))

    def render(epoch, client="a"):
        return studio.render_preview(
            {
                "id": "test",
                "indices": [0],
                "value": epoch,
                "previewClient": client * 32,
                "previewEpoch": epoch,
            }
        )

    with ThreadPoolExecutor(1) as pool:
        old = pool.submit(render, 1)
        assert waiting.wait(3)
        try:
            render(3)
            render(1, "b")
            with pytest.raises(ValueError, match="更新"):
                render(2)
            with pytest.raises(ValueError, match="序号"):
                render(True)
        finally:
            finish.set()
        with pytest.raises(ValueError, match="更新"):
            old.result(3)
    assert rendered == [3, 1]


def test_critical_load_ignores_idle_time_and_releases_on_recovery():
    now = [0]
    stats = [4, None]
    gate = Budget(lambda: tuple(stats), lambda: now[0])
    for t in (0, 4, 600, 604, 610, 614):
        now[0] = t
        assert not gate.suspend_analysis("A")
    now[0] = 618
    assert gate.suspend_analysis("B")
    stats[:] = [1, None]
    now[0] += 4
    assert not gate.suspend_analysis("A")
    stats[:] = [None, 4]
    now[0] += 4
    assert gate.suspend_analysis("A")
    with gate.slot("A", large=True):
        assert gate.status("A")["limit"] == 1


@pytest.mark.parametrize(
    ("cause", "at"), [("pressure", 2), ("disk", 2), ("pressure", 1), (None, 12)]
)
def test_measurement_reports_partial_work_without_a_selection(monkeypatch, cause, at):
    from pixcull import studio
    from scripts.studio_resource_trial import trial

    measured = []
    original = studio._measurement

    def measure(path):
        result = original(path)
        measured.append(path.name)
        return result

    monkeypatch.setattr(studio, "_measurement", measure)

    def after_frames(_path):
        return len(measured) >= at

    monkeypatch.setattr(studio, "disk_low", after_frames if cause == "disk" else lambda _: False)
    monkeypatch.setattr(
        studio.budget,
        "suspend_analysis",
        after_frames if cause == "pressure" else lambda _: False,
    )
    monkeypatch.setattr(studio, "rest_ms", lambda *args: 0)
    result = trial(12, "quiet")
    assert result["pauseReason"] == cause
    assert result["requested"] == 12
    assert result["measured"] == len(measured) == at
    assert result["selected"] == (None if cause else 6)


def test_gallery_cancel_interrupts_global_wait_before_a_source_read(monkeypatch):
    gate = Budget(lambda: (2, None))
    monkeypatch.setattr(studio_thumbnails, "budget", gate)
    pool = studio_thumbnails.ThumbnailPool(timeout=8)
    entered = Event()
    real = gate.slot

    def slot(*args, **kwargs):
        entered.set()
        return real(*args, **kwargs)

    monkeypatch.setattr(gate, "slot", slot)
    with ThreadPoolExecutor(1) as worker, real("other", large=True):
        queued = worker.submit(pool.get, "job", 1, lambda: pytest.fail("unexpected I/O"))
        assert entered.wait(2)
        pool.control("job", {"action": "thumbCancel"})
        with pytest.raises(ValueError, match="取消"):
            queued.result(2)
        assert not pool.active and not pool.waiting


def test_cache_reorders_by_creation_after_recent_access_and_rejects_oversize():
    pool = studio_thumbnails.ThumbnailPool(timeout=2)
    options = {"action": "thumbPolicy", "parallel": 1, "mib": 4, "order": "recent"}
    pool.control("p", options)
    for i in (0, 1, 2, 0):
        pool.get("p", i, lambda: bytes(450 * 1024))
    pool.control("p", {**options, "mib": 1, "order": "oldest"})
    assert set(pool.entries) == {("p", 1), ("p", 2)}
    pool.control("p", {**options, "mib": 1})
    assert pool.get("p", 1, lambda: pytest.fail("missed"))
    pool.get("p", 3, lambda: bytes(450 * 1024))
    assert set(pool.entries) == {("p", 1), ("p", 3)}
    pool.get("p", 4, lambda: bytes(1024 * 1024 + 1))
    assert set(pool.entries) == {("p", 1), ("p", 3)}


@pytest.fixture
def preview_project(tmp_path, monkeypatch):
    from PIL import Image

    from pixcull import studio

    folder = tmp_path.resolve() / "network"
    folder.mkdir()
    for n in range(4):
        Image.new("RGB", (192, 128), (20 * n, 40, 50)).save(folder / f"{n}.jpg")
    monkeypatch.setattr(studio, "_base", lambda: tmp_path.resolve() / "work")
    uid = studio.create("personal", folder)
    root = studio._project(uid)
    pool = studio_thumbnails.ThumbnailPool()
    policy = Budget(probe=lambda: (0, 1))
    monkeypatch.setattr(studio_thumbnails, "pool", pool)
    monkeypatch.setattr(studio_thumbnails, "budget", policy)
    pool.control(root, {"action": "thumbPolicy", "mib": 1, "parallel": 1, "order": "recent"})
    return studio, uid, folder, pool, root


def test_project_bandwidth_precedes_stat_and_spans_all_gallery_modes(preview_project, monkeypatch):
    studio, uid, _, pool, root = preview_project
    entered, release, reads = Event(), Event(), []
    source = studio.source_for

    def network(uid, i):
        reads.append(i)
        if len(reads) == 1:
            entered.set()
            assert release.wait(5)
        return source(uid, i)

    monkeypatch.setattr(studio, "source_for", network)
    queued = Event()
    real_wait = pool.condition.wait

    def observe_wait(*args):
        if len(pool.waiting) == 5:
            queued.set()
        return real_wait(*args)

    monkeypatch.setattr(pool.condition, "wait", observe_wait)
    with ThreadPoolExecutor(6) as workers:
        first = workers.submit(studio.image, uid, 0, False)
        assert entered.wait(2)
        waiting = [workers.submit(studio.image, uid, 1, kind) for kind in ("full", True, "original")]
        waiting += [
            workers.submit(studio.metadata, uid, 2),
            workers.submit(studio.render_preview, {"id": uid, "indices": [3], "value": {}}),
        ]
        try:
            assert queued.wait(2)
            result = pool.control(root, {"action": "thumbStatus"})
            assert result["waiting"] == 5 and result["active"] == 1
            assert reads == [0]
            pool.control(root, {"action": "thumbCancel"})
            for job in waiting:
                with pytest.raises(ValueError, match="取消"):
                    job.result(2)
        finally:
            release.set()
        with pytest.raises(ValueError, match="取消"):
            first.result(2)
    assert reads == [0] and not pool.entries
    assert not pool.waiting and not pool.active
    assert studio.image(uid, 0, False)


def test_preview_cache_revalidates_recipe_and_does_not_mask_media_loss(preview_project):
    studio, uid, folder, pool, root = preview_project
    raw = {p: p.read_bytes() for p in folder.iterdir()}
    first = studio.image(uid, 0, True)
    assert studio.image(uid, 0, "large") == first and pool.hits == 1
    assert studio.image(uid, 0, False)
    info = pool.control(root, {"action": "thumbStatus"})
    assert info["count"] == 2 and info["largeCount"] == 1 and info["largeBytes"] == len(first)
    studio.command({"action": "edit", "id": uid, "revision": 0, "indices": [0], "value": {"rotate": 1}})
    assert studio.image(uid, 0, "large") != first and pool.hits == 1
    assert studio.image(uid, 0, "full")
    assert len(pool.entries) == 2
    state = (root / "state.json").read_bytes()
    hidden = folder.rename(folder.parent / "elsewhere")
    with pytest.raises(ValueError, match="原片缺失"):
        studio.image(uid, 0, True)
    hidden.rename(folder)
    pool.control(root, {"action": "thumbClear", "confirm": True})
    assert not pool.entries
    assert state == (root / "state.json").read_bytes()
    assert raw == {p: p.read_bytes() for p in folder.iterdir()}


def test_slow_probe_timeout_then_retry_skips_decode_and_clears_pending(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(studio_thumbnails, "monotonic", lambda: clock[0])
    monkeypatch.setattr(studio_thumbnails, "budget", Budget(lambda: (0, 1), lambda: clock[0]))
    pool = studio_thumbnails.ThumbnailPool(timeout=2)

    def slow():
        clock[0] += 3
        return "initial"

    with pytest.raises(ValueError, match="超时"):
        pool.get("p", 1, lambda: pytest.fail("decoded expired request"), probe=slow)
    assert not pool.entries and not pool.active and not pool.waiting
    assert pool.get("p", 1, lambda: b"reconnected", probe=lambda: "new") == b"reconnected"
    assert len(pool.entries) == 1


def test_same_large_image_renders_once_and_clear_drops_active_work(preview_project, monkeypatch):
    studio, uid, _, pool, root = preview_project
    entered, release = Event(), Event()
    calls = []
    original = studio._image

    def render(src, side):
        calls.append(src)
        entered.set()
        assert release.wait(5)
        return original(src, side)

    monkeypatch.setattr(studio, "_image", render)
    with ThreadPoolExecutor(4) as workers:
        jobs = [workers.submit(studio.image, uid, 2, "large") for _ in range(4)]
        assert entered.wait(2)
        release.set()
        assert len({job.result(3) for job in jobs}) == 1
        assert len(calls) == 1 and pool.hits == 3
        entered.clear()
        release.clear()
        late = workers.submit(studio.image, uid, 3, "large")
        assert entered.wait(2)
        pool.control(root, {"action": "thumbClear", "confirm": True})
        release.set()
        with pytest.raises(ValueError, match="取消"):
            late.result(2)
    assert not pool.entries and not pool.active and not pool.waiting

def test_home_server_import_does_not_start_csv_or_table_engine(tmp_path):
    import subprocess
    import sys
    from pathlib import Path

    script = """
import sys
sys.path.insert(0,sys.argv[1])
from pixcull.report import serve_app
import pixcull.report as report
assert "export_csv" in dir(report)
assert not hasattr(report, "export_html")
assert "peopleSheet" in serve_app._read_template("studio.html")
assert not {"pixcull.report.csv","pandas","pyarrow","numpy"}.intersection(sys.modules)
"""
    root = Path(__file__).resolve().parents[1]
    subprocess.run(
        [sys.executable, "-I", "-c", script, str(root)], cwd=tmp_path, check=True, timeout=30
    )


def test_csv_resolves_public_function_and_preserves_source(tmp_path):
    import csv

    import pandas as pd

    import pixcull.report as report
    from pixcull.report import export_csv
    from pixcull.report.csv import export_csv as direct

    assert export_csv is direct is report.export_csv
    data = pd.DataFrame(
        {"name": ["图,1"], "mask": [b"mask"], "embedding": [[0.7]], "tags": [["a", "b"]]}
    )
    out = tmp_path / "scores" / "review.csv"
    assert export_csv(data, out) == out
    with out.open(encoding="utf-8", newline="") as stream:
        assert list(csv.DictReader(stream)) == [{"name": "图,1", "tags": "['a', 'b']"}]
    assert data["tags"][0] == ["a", "b"] and data["mask"][0] == b"mask"


def test_startup_still_warns_for_the_numpy_package_actually_on_path(tmp_path):
    import subprocess
    import sys
    from pathlib import Path

    fake = tmp_path / "numpy"
    fake.mkdir()
    (fake / "__init__.py").write_text('__version__ = "2.6.0"')
    root = Path(__file__).resolve().parents[1]
    script = "import sys; sys.path[:0]=sys.argv[1:]; import pixcull"
    result = subprocess.run(
        [sys.executable, "-I", "-c", script, str(tmp_path), str(root)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    assert "numpy 2.6.0 is outside" in result.stderr
    assert "numpy>=2.0,<2.5" in result.stderr

def _sample_request(studio, uid):
    plan = studio.command(
        {
            "action": "syncPlan",
            "id": uid,
            "indices": [0, 1],
            "revision": 0,
            "fields": ["exposure"],
            "value": {"exposure": 0.6},
            "anchor": 0,
        }
    )
    second = next(s for s in plan["samples"] if s["i"] == 1)
    return {
        "id": uid,
        "indices": [1],
        "revision": 0,
        "value": second["after"],
        "syncStamp": second["syncStamp"],
    }


def test_pair_preview_decodes_once_reuses_bounded_cache_and_rejects_stale_inputs(
    preview_project, monkeypatch
):
    from pixcull import studio_edit

    studio, uid, folder, pool, root = preview_project
    request = _sample_request(studio, uid)
    calls = []
    original = studio_edit._decode

    def observe(path):
        calls.append(path)
        return original(path)

    monkeypatch.setattr(studio_edit, "_decode", observe)
    data = studio.render_preview(request)
    assert calls == [folder / "1.jpg"]
    assert studio.render_preview(request) == data and pool.hits == 1 and len(calls) == 1
    for changes in (
        {"value": {"exposure": 1}},
        {"revision": 1},
        {"syncStamp": None},
        {"indices": [0, 1]},
        {"indices": [0]},
        {"revision": False},
    ):
        with pytest.raises(ValueError):
            studio.render_preview(request | changes)
    assert len(calls) == 1
    pool.control(root, {"action": "thumbClear", "confirm": True})
    assert not pool.entries
    assert studio.render_preview(request) == data and len(calls) == 2
    studio.command({"action": "manual", "id": uid, "indices": [1], "revision": 0, "value": "keep"})
    with pytest.raises(ValueError, match="变化"):
        studio.render_preview(request)
    assert len(calls) == 2


@pytest.mark.parametrize(
    "after",
    [
        {"contrast": 25},
        {"rotate": 1, "aspect": "4:5", "straighten": 2},
        {"mirror": True, "x": 10, "aspect": "1:1"},
        {},
    ],
)
def test_one_read_comparison_matches_two_independent_renders(tmp_path, after):
    import numpy as np
    from PIL import Image

    from pixcull import studio_edit

    before = {
        "exposure": -0.7,
        "masks": [
            {"tool": "skin", "x": 0.5, "y": 0.4, "rx": 0.2, "ry": 0.2, "feather": 0.4, "amount": 25}
        ],
    }
    path = tmp_path / "gradient.png"
    Image.fromarray(np.arange(109 * 73 * 3, dtype="uint8").reshape((73, 109, 3))).save(path)
    for side in (64, 1600):
        payload = studio_edit.jpeg_pair(path, before, after, side)
        n, m = (int.from_bytes(payload[k : k + 4], "big") for k in (0, 4))
        assert len(payload) == n + m + 8
        assert payload[8 : 8 + n] == studio_edit.jpeg(path, before, side, cache=False)
        assert payload[8 + n :] == studio_edit.jpeg(path, after, side, cache=False)


def test_pair_preview_stops_when_source_replaced_during_decode(preview_project, monkeypatch):
    import os

    from pixcull import studio_edit

    studio, uid, folder, pool, root = preview_project
    request = _sample_request(studio, uid)
    original = studio_edit._decode

    def replace(path):
        image = original(path)
        st = path.stat()
        tmp = path.with_suffix(".other")
        tmp.write_bytes(path.read_bytes())
        os.utime(tmp, ns=(st.st_atime_ns, st.st_mtime_ns))
        tmp.replace(path)
        return image

    monkeypatch.setattr(studio_edit, "_decode", replace)
    with pytest.raises(ValueError, match="变化"):
        studio.render_preview(request)
    assert not pool.entries and not pool.active
    assert studio.command({"id": uid, "action": "open"})["revision"] == 0


@pytest.fixture
def analysis_run(preview_project, monkeypatch):
    from pixcull import license

    studio, uid, _, _, root = preview_project
    gate = Budget(probe=lambda: (0, 1))
    charges, measured = [], []

    def measure(path):
        measured.append(path.name)
        return {"metrics": {"over": 0, "under": 0, "detail": 8, "people": []}}

    def call(action, **fields):
        return studio.command({"action": action, "id": uid, **fields})

    monkeypatch.setattr(studio, "budget", gate)
    monkeypatch.setattr(studio, "_measurement", measure)
    monkeypatch.setattr(license, "increment_usage", charges.append)
    monkeypatch.setattr(license, "check_quota", lambda _: (True, ""))
    start = call("start", revision=0, settings=studio.DEFAULT | {"count": 2})
    return studio, call, root, start, measured, charges


@pytest.mark.parametrize("at", [0, 1, 4])
def test_analysis_interrupt_saves_only_finished_photos_and_resumes_once(
    analysis_run, monkeypatch, at
):
    studio, call, root, start, measured, charges = analysis_run
    assert not call("pauseRequest", **(start | {"revision": 0}))["requested"]
    assert not call("pauseRequest", **(start | {"task": "a" * 32}))["requested"]
    entered, allow = Event(), Event()
    original = studio._measurement

    def hold(path):
        result = original(path)
        if len(measured) == at:
            entered.set()
            assert allow.wait(8)
        return result

    monkeypatch.setattr(studio, "_measurement", hold)
    with ThreadPoolExecutor(max_workers=2) as workers:
        try:
            if at:
                step = workers.submit(call, "step", **start, adaptive=True)
                assert entered.wait(3)
            for _ in range(2):
                signal = workers.submit(call, "pauseRequest", **start)
                assert signal.result(timeout=2)["requested"]
            if not at:
                step = workers.submit(call, "step", **start, adaptive=True)
        finally:
            allow.set()
        paused = step.result(timeout=5)
    assert not paused["task"] and not paused["applied"] and paused["draft"]["count"] == 2
    assert call("open")["done"] == paused["done"] == len(measured) == at
    assert len(list((root / "measurements").glob("*.json"))) == at
    assert charges == ([4] if at else [])
    resume = call("start", revision=paused["revision"], settings=paused["draft"])
    assert not call("pauseRequest", **start)["requested"]
    result = call("step", **resume, adaptive=True)
    assert result["done"] == 4 and result["summary"]["selected"] == 2
    assert charges == [4] and len(measured) == len(set(measured)) == 4


def test_analysis_interrupt_leaves_busy_lane_without_touching_source(analysis_run, monkeypatch):
    studio, call, root, start, measured, charges = analysis_run
    gate = studio.budget
    gate.configure(root, "quiet")
    queued, slot = Event(), gate.slot

    def waiting(*args, **kwargs):
        queued.set()
        return slot(*args, **kwargs)

    with ThreadPoolExecutor(max_workers=2) as workers, slot(root):
        monkeypatch.setattr(gate, "slot", waiting)
        monkeypatch.setattr(studio, "_source", lambda *_: pytest.fail("unexpected read"))
        step = workers.submit(call, "step", **start, adaptive=True)
        assert queued.wait(3)
        assert workers.submit(call, "pauseRequest", **start).result(timeout=2)["requested"]
        paused = step.result(timeout=2)
        assert paused["done"] == 0 and paused["draft"] and not paused["task"]
        assert not measured and not charges and not list((root / "measurements").iterdir())


@pytest.mark.parametrize("reason", ["pressure", "disk"])
def test_analysis_interrupt_resource_change_during_batch(analysis_run, monkeypatch, reason):
    studio, call, _, start, measured, charges = analysis_run
    monkeypatch.setattr(studio, "_analysis_pause", lambda p: reason if measured else None)
    paused = call("step", **start, adaptive=True)
    assert paused["pauseReason"] == reason and paused["done"] == 1
    assert not paused["task"] and paused["draft"]["count"] == 2
    assert len(measured) == 1 and charges == [4]


@pytest.mark.parametrize("action", ["syncScan", "syncPlan"])
def test_header_stop_wakes_queued_and_abandons_stale_reads(preview_project, monkeypatch, action):
    from pixcull import studio_sync

    studio, uid, _, _, root = preview_project
    gate = Budget(lambda: (0, 1))
    gate.configure(root, "quiet")
    monkeypatch.setattr(studio, "budget", gate)
    reads, waiting, entered, release = [], Event(), Event(), Event()
    slot, original = gate.slot, studio._source
    req = {
        "id": uid,
        "action": action,
        "revision": 0,
        "indices": list(range(4)),
        "anchor": 0,
        "fields": ["exposure"],
        "value": {"exposure": 0.2},
        "readId": "b" * 32,
        "adaptive": True,
    }

    def cancel(token):
        return studio.command({"id": uid, "action": "syncCancel", "readId": token})["cancelled"]

    def reserved(*a, **kw):
        waiting.set()
        return slot(*a, **kw)

    def read(*args):
        reads.append(args[-1]["name"])
        if len(reads) == 1:
            entered.set()
            assert release.wait(8)
        return original(*args)

    monkeypatch.setattr(studio, "_source", read)
    monkeypatch.setattr(gate, "slot", reserved)
    with ThreadPoolExecutor(max_workers=3) as workers:
        with slot(root):
            task = workers.submit(studio.command, req)
            assert waiting.wait(2)
            assert workers.submit(cancel, req["readId"]).result(timeout=2)
            with pytest.raises(ValueError, match="取消"):
                task.result(timeout=2)
            assert not reads
        assert not cancel("c" * 32)
        with pytest.raises(ValueError, match="取消"):
            studio.command(req | {"readId": "c" * 32})
        task = workers.submit(studio.command, req | {"readId": "d" * 32})
        try:
            assert entered.wait(3)
            assert not cancel("e" * 32)
            assert workers.submit(cancel, "d" * 32).result(timeout=2)
        finally:
            release.set()
        with pytest.raises(ValueError, match="取消"):
            task.result(timeout=2)
    assert len(reads) == 1 and not studio_sync._active_reads
    assert studio.command({"id": uid, "action": "open"})["revision"] == 0
    retry = studio.command(req | {"readId": "f" * 32})
    assert retry.get("checked") == 4 if action == "syncScan" else len(retry["changing"]) == 4


def test_header_plan_aborts_on_concurrent_edit_without_blocking_writer(
    preview_project, monkeypatch
):
    studio, uid, _, _, _ = preview_project
    entered, release = Event(), Event()
    original = studio._source

    def read(*args):
        entered.set()
        assert release.wait(8)
        return original(*args)

    monkeypatch.setattr(studio, "_source", read)
    req = {
        "id": uid,
        "action": "syncPlan",
        "revision": 0,
        "indices": list(range(4)),
        "anchor": 0,
        "fields": ["exposure"],
        "value": {"exposure": 0.2},
        "readId": "1" * 32,
    }
    with ThreadPoolExecutor(max_workers=2) as workers:
        task = workers.submit(studio.command, req)
        try:
            assert entered.wait(3)
            write = workers.submit(
                studio.command,
                {
                    "id": uid,
                    "action": "manual",
                    "revision": 0,
                    "indices": [1],
                    "value": "keep",
                    "incremental": True,
                },
            )
            assert write.result(timeout=2)["revision"] == 1
        finally:
            release.set()
        with pytest.raises(ValueError, match="变更"):
            task.result(timeout=3)
    assert studio.command({"id": uid, "action": "open"})["rows"][1]["manual"] == "keep"


def test_header_windows_reuse_inventory_but_reopen_after_replace(preview_project, monkeypatch):
    import os

    from PIL import Image

    studio, _, folder, _, _ = preview_project
    for i in range(4, 21):
        Image.new("RGB", (80, 50)).save(folder / f"more-{i}.jpg")
    uid = studio.create("personal", folder, fresh=True)
    root = studio._project(uid)
    inv = root / "inventory.json"
    loads, reads = [], []
    gate = Budget(lambda: (0, 1))
    gate.configure(root, "quiet")
    monkeypatch.setattr(studio, "budget", gate)
    original, source = studio._load, studio._source

    def count(file):
        if file == inv:
            loads.append(file)
        return original(file)

    def trace(p, s, item):
        reads.append(item["name"])
        return source(p, s, item)

    monkeypatch.setattr(studio, "_load", count)
    monkeypatch.setattr(studio, "_source", trace)
    request = {"action": "syncScan", "id": uid, "revision": 0, "readId": "e" * 32, "adaptive": True}
    offset = 0
    for size in [6, 6, 6, 3]:
        result = studio.command(request | {"indices": list(range(offset, 21))})
        assert result["checked"] == size and result["reason"] == "quiet"
        assert 160 <= result["restMs"] <= 2000
        offset += result["checked"]
    assert len(loads) == 1 and len(set(reads)) == len(reads) == 21
    before = inv.stat()
    clone = inv.with_suffix(".tmp")
    clone.write_bytes(inv.read_bytes())
    os.utime(clone, ns=(before.st_atime_ns, before.st_mtime_ns))
    clone.replace(inv)
    studio.command(request | {"indices": [0]})
    assert len(loads) == 2
    monkeypatch.setattr(gate, "suspend_analysis", lambda _: True)
    with pytest.raises(ValueError, match="系统负载"):
        studio.command(request | {"indices": [0]})
    assert len(reads) == 22
    with pytest.raises(ValueError, match="编号"):
        studio.command({"action": "syncCancel", "id": uid, "readId": "not-valid"})


@pytest.mark.parametrize("when", ["before", "during", "publish", "io", "queue"])
def test_analysis_reconnect_keeps_settings_marks_and_only_valid_measurements(
    analysis_run, monkeypatch, when
):
    import errno
    from contextlib import contextmanager
    from pathlib import Path

    studio, call, root, start, measured, charges = analysis_run

    folder = Path(studio._load(root / "state.json")["root"])
    removed = folder.with_name("unavailable")
    original, slot = studio._measurement, studio.budget.slot

    def measure(source):
        result = original(source)
        if when == "io" and len(measured) == 2:
            raise OSError(errno.EIO, "temporary disk error")
        if when == "during" and len(measured) == 2:
            folder.rename(removed)
        if when == "publish" and len(measured) == 4:
            (folder / "0.jpg").rename(folder / "gone")
        return result

    @contextmanager
    def timeout(*a, **kw):
        assert kw["deadline"] > 0
        raise studio_resources.SlotTimeoutError("timeout")
        yield

    monkeypatch.setattr(studio, "_measurement", measure)
    if when == "before":
        folder.rename(removed)
    elif when == "queue":
        monkeypatch.setattr(studio.budget, "slot", timeout)
    paused = call("step", **start, adaptive=True)
    expected = {"queue": 0, "before": 0, "during": 1, "io": 1, "publish": 4}[when]
    assert paused["pauseReason"] == ("queue" if when == "queue" else "source")
    assert not paused["task"] and not paused["applied"] and paused["draft"]["count"] == 2
    assert paused["done"] == expected == len(list((root / "measurements").glob("*.json")))
    assert len(charges) == int(expected > 0)
    assert not (root / "output/scores.csv").exists()
    assert all("_inputStamp" not in row for row in paused["rows"])
    assert call("open")["pauseReason"] == paused["pauseReason"]
    monkeypatch.setattr(studio.budget, "slot", slot)

    def check():
        return call("analysisCheck", revision=paused["revision"])

    if removed.exists():
        assert not check()["available"]
        removed.rename(folder)
    if when == "publish":
        import shutil

        assert not check()["available"]
        shutil.copy2(folder / "gone", folder / "0.jpg")
        # A replacement at the original name is still a different file.
        assert not check()["available"]
        assert not (root / "output/scores.csv").exists()
        return
    if when != "queue":
        assert check()["available"]
        assert check()["index"] == expected
    assert call("open")["revision"] == paused["revision"]
    marked = call("manual", indices=[3], value="keep", revision=paused["revision"])
    with pytest.raises(ValueError):
        check()
    launch = call("start", revision=marked["revision"], settings=marked["draft"])
    resumed = call("step", **launch, adaptive=True)
    assert resumed["done"] == 4 and resumed["applied"] and not resumed.get("pauseReason")
    assert resumed["rows"][3]["manual"] == "keep" and resumed["rows"][3]["selected"]
    assert charges == [4] and measured.count("0.jpg") == 1


@pytest.mark.parametrize("phase", ["mid-decode", "previously-saved"])
def test_analysis_reconnect_never_reuses_replaced_same_size_file(analysis_run, monkeypatch, phase):
    import os

    studio, call, root, start, measured, charges = analysis_run
    original = studio._measurement
    paths = []

    def measure(source):
        paths.append(source)
        result = original(source)
        if len(paths) == (1 if phase == "mid-decode" else 4):
            p = paths[0]
            st = p.stat()
            copy = p.with_suffix(".tmp")
            data = p.read_bytes()
            copy.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
            os.utime(copy, ns=(st.st_atime_ns, st.st_mtime_ns))
            copy.replace(p)
        return result

    monkeypatch.setattr(studio, "_measurement", measure)
    paused = call("step", **start, adaptive=True)
    assert paused["pauseReason"] == "source" and paused["pauseIndex"] == 0
    assert paused["done"] == (0 if phase == "mid-decode" else 4)
    assert not call("analysisCheck", revision=paused["revision"])["available"]
    resume = call("start", revision=paused["revision"], settings=paused["draft"])
    blocked = call("step", **resume, adaptive=True)
    assert blocked["pauseReason"] == "source" and blocked["pauseIndex"] == 0
    assert measured.count("0.jpg") == 1 and charges == [4]
    assert not (root / "output/scores.csv").exists()


def test_analysis_reconnect_rejects_concurrent_checks_and_stale_results(analysis_run, monkeypatch):
    from pathlib import Path

    studio, call, root, start, measured, charges = analysis_run
    folder = Path(studio._load(root / "state.json")["root"])
    path = folder / "0.jpg"
    moved = folder / "gone"
    path.rename(moved)
    paused = call("step", **start, adaptive=True)
    moved.rename(path)
    revision = paused["revision"]
    entered, release = Event(), Event()
    original = studio._analysis_file
    reads = []

    def stalled(*args, **kwargs):
        reads.append(True)
        entered.set()
        assert release.wait(5)
        return original(*args, **kwargs)

    monkeypatch.setattr(studio, "_analysis_file", stalled)
    with ThreadPoolExecutor(max_workers=2) as workers:
        future = workers.submit(call, "analysisCheck", revision=revision)
        try:
            assert entered.wait(3)
            with pytest.raises(ValueError, match="仍在等待"):
                call("analysisCheck", revision=revision)
            with pytest.raises(ValueError, match="仍在核对"):
                call("start", revision=revision, settings=paused["draft"])
            changed = call("manual", indices=[2], value="keep", revision=revision)
        finally:
            release.set()
        with pytest.raises(ValueError, match="已变更"):
            future.result(timeout=3)
    assert len(reads) == 1 and not measured and not charges
    assert call("analysisCheck", revision=changed["revision"])["available"]
    assert root not in studio._source_checks and not call("open")["task"]


def test_analysis_reconnect_interrupts_a_blocked_retry(analysis_run, monkeypatch):
    from pathlib import Path

    studio, call, root, start, measured, charges = analysis_run
    folder = Path(studio._load(root / "state.json")["root"])
    path = folder / "0.jpg"
    removed = folder / "gone"
    path.rename(removed)
    paused = call("step", **start, adaptive=True)
    removed.rename(path)
    retry = call("start", revision=paused["revision"], settings=paused["draft"])
    gate = studio.budget
    gate.configure(root, "quiet")
    original, entered = gate.slot, Event()

    def queued(*args, **kwargs):
        entered.set()
        return original(*args, **kwargs)

    with ThreadPoolExecutor(max_workers=1) as workers, original(root):
        monkeypatch.setattr(gate, "slot", queued)
        future = workers.submit(call, "step", **retry, adaptive=True)
        assert entered.wait(2)
        assert call("pauseRequest", **retry)["requested"]
        result = future.result(timeout=2)
    assert result["draft"]["count"] == 2 and result["done"] == 0 and not result["task"]
    assert not charges and not measured


def test_analysis_reconnect_only_prechecks_interrupted_frame_once_per_resume(
    analysis_run, monkeypatch
):
    from pathlib import Path

    studio, call, root, start, measured, charges = analysis_run
    folder = Path(studio._load(root / "state.json")["root"])
    file = folder / "0.jpg"
    file.rename(folder / "gone")
    paused = call("step", **start, adaptive=True)
    (folder / "gone").rename(file)
    original = studio._verify_interrupted_source
    checks = []

    def count(*args):
        checks.append(1)
        return original(*args)

    monkeypatch.setattr(studio, "_verify_interrupted_source", count)
    studio.budget.configure(root, "quiet")
    launched = call("start", revision=paused["revision"], settings=paused["draft"])
    assert call("step", **launched, adaptive=True)["done"] == 2
    assert call("step", **launched, adaptive=True)["done"] == 4
    assert len(checks) == 1 and len(measured) == 4 and charges == [4]
    assert "analysisCheck" not in studio._load(root / "state.json")


@pytest.mark.parametrize("fault", ["jpeg", "cr3", "corrupt"])
def test_analysis_real_decoder_distinguishes_io_from_invalid_pixels(
    preview_project, monkeypatch, fault
):
    import errno
    from pathlib import Path

    from PIL import Image

    from pixcull import license
    from pixcull.io import loader

    studio, _, folder, _, _ = preview_project
    first = folder / "0.jpg"
    if fault == "cr3":
        first = first.rename(folder / "0.CR3")
    if fault == "corrupt":
        first.write_bytes(b"not a jpeg")
    uid = studio.create("personal", folder, fresh=True)
    root = studio._project(uid)
    monkeypatch.setattr(studio, "budget", Budget(lambda: (0, 1)))
    monkeypatch.setattr(license, "check_quota", lambda n: (True, ""))
    monkeypatch.setattr(license, "increment_usage", lambda n: n)
    monkeypatch.setattr(
        studio, "_detector", lambda: SimpleNamespace(analyze=lambda _: SimpleNamespace(metrics={}))
    )

    def call(action, **kw):
        return studio.command({"id": uid, "action": action, **kw})

    start = call("start", revision=0, settings=studio.DEFAULT | {"count": 2})
    image_open, path_open = Image.open, Path.open

    def jpeg(file, *a, **kw):
        if file == first:
            raise OSError(errno.EIO, "busy")
        return image_open(file, *a, **kw)

    def cr3(file, *a, **kw):
        if file == first:
            raise PermissionError(errno.EACCES, "permission revoked")
        return path_open(file, *a, **kw)

    if fault == "jpeg":
        monkeypatch.setattr(Image, "open", jpeg)
        assert loader.load_image(first) is None
    elif fault == "cr3":
        monkeypatch.setattr(Path, "open", cr3)
        monkeypatch.setattr(
            loader.rawpy, "imread", lambda *_: pytest.fail("retried with RAW after device failure")
        )
    report = call("step", **start, adaptive=True)
    if fault == "corrupt":
        assert report["applied"] and report["done"] == 4 and report["summary"]["unreadable"] == 1
    else:
        assert report["pauseReason"] == "source" and report["pauseIndex"] == 0
        assert report["done"] == 0 and not (root / "measurements/0.json").exists()


def _swap_jpeg_metadata(path):
    """Preserve the two inventory fields checked by legacy directory projects."""
    import os

    before = path.stat()
    other = path.with_suffix(".swap")
    source = path.read_bytes()
    other.write_bytes(source[:-1] + bytes([source[-1] ^ 1]))
    os.utime(other, ns=(before.st_atime_ns, before.st_mtime_ns))
    other.replace(path)


@pytest.mark.parametrize("adaptive", [False, True])
@pytest.mark.parametrize("operation", ["manual", "repeat"])
def test_verdict_rejects_metadata_twin_without_changing_previous_table(
    analysis_run, adaptive, operation
):
    studio, call, root, start, measured, charges = analysis_run
    review = call("step", **start, adaptive=adaptive)
    rev = review["revision"]
    initial = (root / "output/scores.csv").read_bytes()
    directory = studio._load(root / "state.json")["root"]
    _swap_jpeg_metadata(Path(directory) / "1.jpg")
    if operation == "manual":
        with pytest.raises(ValueError, match=r"第 2 张.*1\.jpg"):
            call("manual", revision=rev, indices=[0], value="keep", incremental=True)
        assert call("open") == review
    else:
        retry = call("start", revision=rev, settings=studio.DEFAULT | {"count": 1})
        with pytest.raises(ValueError, match=r"第 2 张.*1\.jpg"):
            call("step", **retry)
        after = call("open")
        assert not after["task"] and after["rows"] == review["rows"]
    assert (root / "output/scores.csv").read_bytes() == initial
    assert len(measured) == 4 and charges == [4]


def test_verdict_allows_digest_verified_link_and_checks_its_new_identity(analysis_run, tmp_path):
    import shutil

    studio, call, root, start, _, charges = analysis_run
    review = call("step", **start, adaptive=True)
    rev = review["revision"]
    issued = call("exchangeIssue", revision=rev, indices=[0], role="assistant")
    origin = Path(studio._load(root / "state.json")["root"])
    target = tmp_path.resolve() / "approved"
    target.mkdir()
    shutil.copy2(origin / "0.jpg", target / "0.jpg")
    link = {"batch": issued["batch"], "folder": str(target), "revision": rev}
    plan = call("relinkPreview", **link)
    refs = [r["ref"] for r in plan["rows"] if r["status"] == "match"]
    assert len(refs) == 1
    linked = call("relinkApply", **link, token=plan["token"], confirm=True, accept=refs)
    again = call("start", revision=linked["revision"], settings=studio.DEFAULT | {"count": 1})
    refreshed = call("step", **again, adaptive=True)
    assert not refreshed.get("draft") and refreshed["summary"]["selected"] == 1
    assert str(target / "0.jpg") in (root / "output/scores.csv").read_text()
    _swap_jpeg_metadata(target / "0.jpg")
    blocked = call("manual", revision=refreshed["revision"], indices=[1], value="keep")
    assert blocked["scoresOffline"] and not (root / "output/scores.csv").exists()
    assert charges == [4]


@pytest.mark.parametrize(
    ("action", "details"),
    [
        ("export", {"kind": "PNG", "side": 144}),
        ("exchangeIssue", {"role": "assistant"}),
        ("sidecarPreview", {}),
        ("archiveSave", {"confirm": True, "rights": "仅测试"}),
    ],
)
def test_verdict_blocks_changed_photo_before_handoff(analysis_run, action, details, tmp_path):
    studio, call, root, start, _, _ = analysis_run
    review = call("step", **start, adaptive=True)
    previous = {f.relative_to(root) for f in root.rglob("*")}
    source = Path(studio._load(root / "state.json")["root"])
    _swap_jpeg_metadata(source / "1.jpg")
    output = tmp_path.resolve() / "snapshot"
    output.mkdir()
    with pytest.raises(studio.AnalysisSourceError, match="第 2 张"):
        call(action, revision=review["revision"], indices=[1], destination=str(output), **details)
    assert not list(output.iterdir())
    assert previous == {f.relative_to(root) for f in root.rglob("*")}
    assert call("open") == review


def test_verdict_legacy_measurement_stays_editable_without_inventing_stamp(analysis_run):
    studio, call, root, start, _, _ = analysis_run
    review = call("step", **start, adaptive=True)
    record = root / "measurements/0.json"
    past = studio._load(record)
    del past["_inputStamp"]
    record.write_bytes(studio._json(past))
    marked = call("manual", revision=review["revision"], indices=[0], value="keep")
    assert marked["rows"][0]["manual"] == "keep"
    assert studio._load(record) == past
    assert "_inputStamp" not in str(marked)


@pytest.mark.parametrize(
    ("mode", "level", "expected"),
    [("auto", (3.1, 1), 5), ("quiet", (None, 4), 0), ("auto", (None, None), None)],
)
def test_observe_host_status_never_starts_or_charges(mode, level, expected, monkeypatch):
    from pixcull import license, studio
    from scripts.studio_resource_trial import observe

    now = [0]
    gate, pool = studio.budget, studio_thumbnails.pool
    monkeypatch.setattr(studio, "disk_low", lambda _: False)
    monkeypatch.setattr(studio, "_measurement", lambda *_: pytest.fail("unexpected decode"))
    monkeypatch.setattr(license, "increment_usage", lambda *_: pytest.fail("unexpected charge"))

    def sleep(seconds):
        now[0] += seconds

    result = observe(mode, probe=lambda: level, clock=lambda: now[0], sleep=sleep)
    assert studio.budget is gate and studio_thumbnails.pool is pool
    assert result["observeOnly"] and result["mode"] == mode
    samples = result["samples"]
    assert [s["seconds"] for s in samples] == list(range(0, 19, 3))
    assert all((s["loadPerCore"], s["memoryPressure"]) == level for s in samples)
    assert [i for i, row in enumerate(samples) if row["pauseReason"] == "pressure"] == (
        list(range(expected, 7)) if expected is not None else []
    )
    assert samples[-1]["pauseReason"] == result["pauseReason"]
    assert "probe.jpg" not in str(result) and "studio/" not in str(result)



@pytest.mark.parametrize("length", [3200, 8000, 192000])
def test_speech_ipc_preserves_float32_samples_without_importing_numpy_on_receive(
    length, monkeypatch
):
    import pickle
    from array import array

    import numpy as np

    pcm = np.linspace(-1.0, 1.0, num=length, dtype=np.float32)
    pcm[0] = -0.0
    sent = []
    responses = iter(["ready", "", "ready", "停止收音"])
    worker = studio_recognizer.LocalRecognizer(cpu_only=True)
    worker.pipe = SimpleNamespace(
        poll=lambda _: True, recv=lambda: next(responses), send=sent.append
    )
    ready = []
    assert worker.transcribe(pcm, on_ready=lambda: ready.append(True)) == {"text": "停止收音"}
    assert ready == [True] and sent[0] == (None, {})
    payload, options = sent[1]
    assert options == {} and isinstance(payload, array) and payload.typecode == "f"
    assert len(payload) == length and payload.tobytes() == pcm.tobytes()
    # A real multiprocessing connection serializes its messages. Do not send
    # an array reconstructor that imports NumPy inside the worker's recv().
    packet = pickle.dumps(sent[1])
    assert b"numpy" not in packet
    messages = iter([sent[0], pickle.loads(packet)])
    replies, decoded = [], []

    def receive():
        try:
            return next(messages)
        except StopIteration:
            raise EOFError from None

    def decode(samples, opts, cpu):
        assert cpu and not opts
        if samples is None:
            return ""
        decoded.append(samples)
        return "停止收音"

    # Keep the worker's offline audit hook and stream redirection out of pytest.
    monkeypatch.setattr(
        studio_recognizer, "sys", SimpleNamespace(addaudithook=lambda _: None, stderr=None)
    )
    monkeypatch.setattr(studio_recognizer, "os", SimpleNamespace(environ={}))
    pipe = SimpleNamespace(recv=receive, send=replies.append, close=lambda: None)
    studio_recognizer._serve(pipe, True, decode=decode)
    assert replies == ["ready", "", "ready", "停止收音", "ready"]
    assert len(decoded) == 1 and decoded[0].shape == pcm.shape and decoded[0].dtype == pcm.dtype
    assert decoded[0].tobytes() == pcm.tobytes()
    decoded[0][0] = 0.5
    assert np.signbit(pcm[0])


def test_preparation_does_not_consume_a_frame_charge_or_hold_the_decoder(analysis_run, monkeypatch):
    studio, call, root, start, measured, charges = analysis_run
    preparation = studio._DetectionPreparation()
    began, release = Event(), Event()
    attempts = []

    def load():
        attempts.append(True)
        began.set()
        release.wait(30)

    monkeypatch.setattr(studio, "_detection_preparation", preparation)
    monkeypatch.setattr(studio, "_prepare_detector", load)
    try:
        for _ in range(2):
            waiting = call("step", **start, adaptive=True, prepare=True)
            assert waiting["preparing"] and waiting["done"] == 0 and waiting["restMs"] >= 1000
        assert began.wait(5) and attempts == [True]
        assert not measured and not charges and not list((root / "measurements").glob("*.json"))
        paused = call("pause", **start)
        assert paused["draft"]["count"] == 2 and paused["done"] == 0 and not paused["task"]
        with pytest.raises(ValueError, match="暂停"):
            call("step", **start, adaptive=True, prepare=True)
        assert not measured and not charges
    finally:
        release.set()
        assert preparation.finished.wait(5)
    resumed = call("start", revision=paused["revision"], settings=paused["draft"])
    result = call("step", **resumed, adaptive=True, prepare=True)
    assert result["applied"] and len(set(measured)) == len(measured) == 4
    assert charges == [4] and attempts == [True]


def test_optional_import_failure_does_not_leave_preparation_polling(analysis_run, monkeypatch):
    studio, call, _, start, measured, charges = analysis_run
    preparation = studio._DetectionPreparation()

    def unavailable():
        raise ImportError("optional backend not installed")

    monkeypatch.setattr(studio, "_prepare_detector", unavailable)
    monkeypatch.setattr(studio, "_detection_preparation", preparation)
    result = call("step", **start, adaptive=True, prepare=True)
    assert preparation.finished.wait(5)
    if result.get("preparing"):
        result = call("step", **start, adaptive=True, prepare=True)
    assert result["applied"] and len(measured) == 4 and charges == [4]


def test_pair_render_budget_preserves_admission_staleness_and_cancellation(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(studio_thumbnails, "monotonic", lambda: clock[0])
    monkeypatch.setattr(studio_thumbnails, "budget", Budget(lambda: (0, 1), lambda: clock[0]))
    pool = studio_thumbnails.ThumbnailPool(timeout=25)
    renders = []

    def render(delay=34):
        clock[0] += delay
        renders.append(delay)
        return b"pair"

    def slow_probe():
        clock[0] += 26
        return 1

    with pytest.raises(ValueError, match="超时"):
        pool.get("p", "late", render, probe=slow_probe, render_timeout=75)
    assert not renders
    with pytest.raises(ValueError, match="超时"):
        pool.get("p", "ordinary", render, probe=lambda: 1)
    with pytest.raises(ValueError, match="超时"):
        pool.get("p", "long", lambda: render(76), probe=lambda: 1, render_timeout=75)
    stamps = iter((1, 2))
    with pytest.raises(ValueError, match="变化"):
        pool.get("p", "stale", render, probe=lambda: next(stamps), render_timeout=75)

    def cancel():
        data = render()
        pool.control("p", {"action": "thumbClear", "confirm": True})
        return data

    with pytest.raises(ValueError, match="取消"):
        pool.get("p", "cancel", cancel, probe=lambda: 1, render_timeout=75)
    assert not pool.entries and not pool.active and not pool.waiting
    for _ in range(2):
        assert pool.get("p", "good", render, probe=lambda: 1, render_timeout=75) == b"pair"
    assert renders == [34, 76, 34, 34, 34] and pool.hits == 1
