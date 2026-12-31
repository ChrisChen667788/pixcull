"""Regression coverage for the offline stop-phrase trial using generated tones."""

import json
import shutil
import wave

import numpy as np
import pytest

from scripts import studio_stop_trial as trial


def save(path, samples, rate=16000):
    with wave.open(str(path), "wb") as writer:
        writer.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        writer.writeframes(samples.astype("<i2").tobytes())


def test_overlap_trial_counts_early_hits_as_false_stops():
    assert trial._classify(500, True, 448) == "falseStop"
    assert trial._classify(500, True, 512) == "hit"
    assert trial._classify(500, False, 704) == "falseStop"
    assert trial._classify(500, False, None) == "quiet"
    assert trial._classify(500, True, None) == "miss"


def test_stereo_or_wrong_rate_or_empty_audio_cannot_be_a_passing_trial(tmp_path):
    path = tmp_path / "private-name.wav"
    data = np.arange(4000)
    save(path, data, rate=8000)
    with pytest.raises(ValueError, match="PCM16") as bad:
        trial._take(path)
    assert path.name not in str(bad)
    with wave.open(str(path), "wb") as writer:
        writer.setparams((2, 2, 16000, 0, "NONE", "not compressed"))
        writer.writeframes(np.repeat(data, 2).astype("<i2").tobytes())
    with pytest.raises(ValueError):
        trial._take(path)
    save(path, np.zeros(16000))
    with pytest.raises(ValueError):
        trial._take(path)
    save(path, data)
    path.write_bytes(path.read_bytes()[:-24])
    with pytest.raises(ValueError):
        trial._take(path)


def test_reusing_training_clip_is_rejected(tmp_path):
    for index, name in enumerate(trial._NAMES):
        save(tmp_path / (name + ".wav"), np.arange(7000) + (0 if name == "stop" else index))
    with pytest.raises(ValueError, match="不同"):
        trial.run(tmp_path)


@pytest.mark.skipif(not shutil.which("node"), reason="requires local Node")
def test_offline_detector_rehearsal_uses_disjoint_takes_and_anonymous_results(tmp_path):
    hz = np.repeat([240, 570, 1330, 412, 2850, 750, 498, 1820, 334, 1580], 1024)
    time = np.arange(len(hz)) * 2 * np.pi / 16000
    signal = np.sin(hz * time) * 11000 + np.sin(2 * hz * time) * 4000
    inputs = (
        signal,
        signal * 0.8,
        signal * 0.95,
        signal[::-1],
        np.sin(time * 970) * 6600,
        np.sin(time * 437) * 3200,
    )
    for name, samples in zip(trial._NAMES, inputs, strict=True):
        save(tmp_path / (name + ".wav"), samples)
    before = {path: path.read_bytes() for path in tmp_path.iterdir()}
    report = trial.run(tmp_path)
    rows = report["trials"]
    assert report["syntheticMix"] and len(rows) == 39
    assert sum(r["wanted"] for r in rows) == 18
    assert {r["mode"] for r in rows} == {"single", "crowd", "echo"}
    assert any(r["result"] == "hit" for r in rows)
    assert all(r["result"] == "quiet" for r in rows if not r["wanted"])
    assert str(tmp_path) not in json.dumps(report)
    assert {path: path.read_bytes() for path in tmp_path.iterdir()} == before


@pytest.mark.skipif(
    not all(shutil.which(tool) for tool in ("node", "ffmpeg", "ffprobe")),
    reason="offline audio tools unavailable",
)
def test_background_replay_pairs_distinct_local_files_and_discloses_only_counts(tmp_path):
    import base64
    import subprocess
    from pathlib import Path

    hz = np.repeat(
        [240, 570, 1330, 412, 2850, 750, 498, 1820, 334, 1580, 415, 1220, 350, 1910], 1024
    )
    t = np.arange(len(hz)) * 2 * np.pi / 16000
    signal = (np.sin(t * hz) * 11000 + np.sin(2 * t * hz) * 4000).astype("<i2")
    bank = tmp_path / "bank.json"
    voice = {f"stop{k}": base64.b64encode(signal).decode() for k in [150, 200, 159, 185]}
    voice.update(
        {f"cmd{k}": base64.b64encode(signal[::-1].tobytes()).decode() for k in range(1, 24)}
    )
    voice["cmd7"] = base64.b64encode(np.tile(signal[::-1], 4).tobytes()).decode()
    bank.write_text(json.dumps(dict.fromkeys(("zh", "ja", "en"), voice)))
    for i, hz in enumerate((435, 980)):
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency={hz}:duration=6",
                "-ar",
                "16000",
                str(tmp_path / f"private-note-{i}.m4a"),
            ],
            check=True,
        )
    (tmp_path / "._private.m4a").write_bytes(b"ignored")
    (tmp_path / "linked.m4a").symlink_to(tmp_path / "private-note-0.m4a")
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    runner = Path(__file__).resolve().parents[1] / "scripts" / "studio_stop_interference.cjs"
    report = subprocess.run(
        ["node", str(runner), str(bank), str(tmp_path), "paired"], check=True, capture_output=True
    )
    result = json.loads(report.stdout)
    assert result["total"] == result["used"] == 2 and result["unpaired"] == 0
    for row in result["results"].values():
        assert row["shiftedControls"] == 1
        assert not row["backgroundTriggers"]
        assert all(
            not level["controlTriggers"] and level["trials"] == 1
            for level in row["levels"].values()
        )
    assert b"private" not in report.stdout and not report.stderr
    assert before == {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    single = tmp_path / "incomplete"
    single.mkdir()
    (single / "one.m4a").write_bytes(before["private-note-0.m4a"])
    empty = subprocess.run(
        ["node", str(runner), str(bank), str(single), "paired"], capture_output=True
    )
    assert empty.returncode == 1 and json.loads(empty.stdout)["unpaired"] == 1
