"""Regression tests for anonymous local command replays."""

import base64
import json
import struct

import pytest

from scripts.studio_intent_replay import catalog, load_bank, summary


def test_bank_requires_120_distinct_clips_and_never_echoes_input(tmp_path):
    commands = catalog()
    assert len(commands) == 40 and sum(pair for pair, _ in commands) == 6
    bank = {
        lang: {
            f"cmd{i}": base64.b64encode(
                struct.pack("<hhhh", 2400, 0, -2400, offset * 40 + i) * 800
            ).decode()
            for i in range(40)
        }
        for offset, lang in enumerate(("zh", "en", "ja"))
    }
    path = tmp_path / "fixture.json"
    path.write_text(json.dumps(bank))
    assert load_bank(path)["ja"][39] == bank["ja"]["cmd39"]
    link = tmp_path / "shortcut"
    link.symlink_to(path)
    with pytest.raises(ValueError, match="三语"):
        load_bank(link)
    del bank["ja"]["cmd39"]
    path.write_text(json.dumps(bank))
    with pytest.raises(ValueError, match="三语"):
        load_bank(path)
    for clip in ("sensitive", None, "AA==", "A" * 12000, bank["en"]["cmd2"]):
        bank["ja"]["cmd39"] = clip
        path.write_text(json.dumps(bank))
        with pytest.raises(ValueError, match="三语") as exc:
            load_bank(path)
        assert "sensitive" not in str(exc.value)
    with path.open("wb") as f:
        f.truncate((32 << 20) + 1)
    with pytest.raises(ValueError, match="三语"):
        load_bank(path)


def test_intent_gate_rejects_wrong_unsafe_missing_and_duplicated_trials():
    trials = [
        {
            "direct": n <= 36,
            "wrongPreview": False,
            "unsafe": False,
            "clarify": n > 36,
            "interrupted": False,
            "timedOut": n == 40,
            "number": n,
            "ms": n,
        }
        for n in range(1, 41)
    ]
    report = summary(trials)
    assert report["thresholdMet"] and report["p95Ms"] == 38
    assert report["p50Ms"] == 20 and report["clarifications"] == 4
    assert report["captionTimeouts"] == 1 and report["misses"] == [37, 38, 39, 40]
    for field in ("wrongPreview", "unsafe"):
        trials[-1][field] = True
        assert not summary(trials)["thresholdMet"]
        trials[-1][field] = False
    assert not summary(trials[:-1])["thresholdMet"]
    assert not summary(trials[:-1] + trials[:1])["thresholdMet"]
    assert not summary([])["thresholdMet"]
    trials[0]["direct"] = False
    assert not summary(trials)["thresholdMet"]


def test_detector_matrix_separates_held_out_stops_controls_and_reverse_order(monkeypatch):
    from scripts import studio_intent_replay as replay

    fixture = {
        "examples": ["slow", "fast"],
        "tests": [
            {"enrolled": active, "target": key, "pcm": key + str(gain), "gain": gain}
            for active in (True, False)
            for gain in (0, 0.25, 0.5, 1)
            for key in ("stop159", "verify", "correct")
        ],
    }
    bank = {lang: list(range(40)) for lang in ("zh", "en", "ja")}
    seen = []

    def measure(request):
        seen.append(request["learn"])
        assert request["trials"][:4] == ["stop1590", "stop1590.25", "stop1590.5", "stop1591"]
        assert len(request["trials"]) == 52
        return [128, 192, 256, None, 192] + [None] * 47

    monkeypatch.setattr(replay, "detect_trials", measure)
    matrix = dict.fromkeys(bank, fixture)
    results = replay.detector_matrix(bank, matrix)
    assert seen == [["slow", "fast"], ["fast", "slow"]] * 3
    for pair in results.values():
        for row in pair:
            assert row["missedGains"] == [1] and row["falseStops"] == 1
            assert row["controls"] == 48
    fixture["tests"].pop(0)
    with pytest.raises(ValueError):
        replay.detector_matrix(bank, matrix)
