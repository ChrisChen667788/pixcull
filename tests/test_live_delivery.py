"""Exercise actual tether rows, retry budgets, live scoring and burst boundaries."""

import csv
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from pixcull import tether, tether_stream


def test_measurements_reach_live_csv(tmp_path, monkeypatch):
    from pixcull.pipeline import worker

    session = tether.TetherSession(tmp_path)
    monkeypatch.setattr(session, "_output_dir", lambda: tmp_path)
    path = tmp_path / "frame.jpg"
    path.touch()
    raw = {
        "scene": "portrait",
        "mean_luma": 122,
        "face_count": 1,
        "face_region_lap_var": 83,
        "face_max_smile": 0.55,
        "face_max_brow_down": 0.31,
        "face_min_ear": 0.2,
        "wedding_moment": "vows",
        "wedding_moment_confidence": 0.82,
    }
    monkeypatch.setattr(worker, "analyze_one", lambda p: raw)
    result = session._analyze_one_file(path)
    assert result and result["mtime"] == path.stat().st_mtime
    assert result["sharpness"] == result["score_sharpness"]
    session._append_row(result)
    with (tmp_path / "scores.csv").open() as f:
        saved = next(csv.DictReader(f))
    for k, v in raw.items():
        assert saved[k] == str(v)
    assert saved["face_max_blink"] == ""
    for k in ("exposure", "sharpness", "moment", "aesthetic", "composition"):
        assert 0 <= float(saved["score_" + k]) <= 1


def test_profile_requires_active_opt_in(tmp_path, monkeypatch):
    from pixcull.pipeline import worker
    from pixcull.scoring import decision, fusion, personal_learn, personalized

    monkeypatch.setattr(personalized, "load_profile", lambda p: None)
    assert not tether.TetherSession(tmp_path).status()["personalized"]
    with pytest.raises(ValueError, match="active"):
        tether.TetherSession(tmp_path, personalized=True)
    profile = SimpleNamespace(
        is_active=lambda: True, keep_threshold_shift=0.12, scene_exemptions={"dark": ["night"]}
    )
    monkeypatch.setattr(personalized, "load_profile", lambda p: profile)
    monkeypatch.setattr(personal_learn, "axis_weights", lambda p: {"moment": 0.4})
    session = tether.TetherSession(tmp_path, personalized=True)
    seen = {}

    def decide(*args, **kwargs):
        seen.update(kwargs)
        return decision.Decision.KEEP, []

    def fuse(*args, **kwargs):
        seen.update(kwargs)
        return dict.fromkeys(
            ("final", "moment", "sharpness", "composition", "aesthetic", "exposure"), 0.5
        )

    monkeypatch.setattr(worker, "analyze_one", lambda p: {"scene": "night"})
    monkeypatch.setattr(decision, "decide", decide)
    monkeypatch.setattr(fusion, "fuse_score", fuse)
    path = tmp_path / "live.jpg"
    path.touch()
    assert session._analyze_one_file(path)["decision"] == "keep"
    assert seen["personal_shift"] == 0.12 and seen["axis_pref"] == {"moment": 0.4}
    assert seen["personal_exemptions"] == profile.scene_exemptions


def test_settling_and_retry_budget(tmp_path):
    s = tether.TetherSession(tmp_path)
    p = tmp_path / "frame.jpg"
    p.touch()
    os.utime(p, (1, 1))
    assert not s._ready(p)
    p.write_bytes(b"data")
    os.utime(p, (1, 1))
    assert not s._ready(p)
    for _ in range(3):
        assert s._ready(p)
        s._finished(p, failed=True)
    assert p in s._seen
    assert s.status()["pending"] == 0 and s.status()["retries"] == 2 and s.n_failed == 1


def test_atomic_burst_crosses_window(tmp_path, monkeypatch):
    s = tether.TetherSession(tmp_path)
    p = tmp_path / "scores.csv"
    p.write_text(
        "filename,scene,score_final,mtime,is_burst_peak\n"
        + "".join(
            f"{i}.jpg,portrait,{int(i == 0)},{1 + i / 10},True\n"
            for i in range(tether_stream.WINDOW_SIZE + 3)
        )
    )
    original = p.read_bytes()
    with monkeypatch.context() as m:

        def reject(*args):
            raise OSError("disk")

        m.setattr(Path, "replace", reject)
        with pytest.raises(OSError):
            s._restream_burst_peaks(p)
        assert p.read_bytes() == original
    s._restream_burst_peaks(p)
    with p.open() as f:
        rows = list(csv.DictReader(f))
    assert [r["filename"] for r in rows if r["is_burst_peak"] == "True"] == ["0.jpg"]
    assert len(tether_stream.cluster_recent([{"mtime": 101}, {"mtime": 1}])) == 2
    monkeypatch.setattr(s, "_output_dir", lambda: tmp_path)
    p.write_text("filename,decision,mtime,is_burst_peak\n")
    s._append_row({"filename": "next.jpg", "decision": "keep", "mtime": 1})
    assert len(p.read_text().splitlines()[1].split(",")) == 4


def test_compare_keyboard_contract():
    js = (Path(__file__).parents[1] / "pixcull/report/templates/src/results.js").read_text()
    assert 'e.key === "ArrowRight" || e.key === "j"' in js
    assert 'e.key === "ArrowLeft" || e.key === "k"' in js
    assert js.count('e.key === "j" || e.key === "ArrowRight"') >= 2
