"""A synthetic microphone bank can exercise the capture path without paid inference."""

import json

import numpy as np
import pytest

from scripts import studio_spoken_replay as replay


def test_spoken_matrix_requires_distinct_examples_and_exact_control_pairs(tmp_path):
    rng = np.random.default_rng(33)
    sample = {
        lang: {k: replay._encode(rng.normal(0, 300, 8000)) for k in replay._FIELDS}
        for lang in replay._LANGS
    }
    path = tmp_path / "test.json"
    path.write_text(json.dumps(sample))
    matrix = replay.cases(path)
    assert len(matrix) == 3
    for lane in matrix.values():
        assert len(lane["tests"]) == 16
        cases = iter(lane["tests"])
        for first in cases:
            second = next(cases)
            assert not first["enrolled"] and second["enrolled"]
            assert first["pcm"] == second["pcm"] and first["target"] == second["target"]
    sample["en"]["stop159"] = sample["en"]["stop150"]
    path.write_text(json.dumps(sample))
    with pytest.raises(ValueError, match="合成"):
        replay.cases(path)


def test_summary_counts_misses_wrong_previews_and_failures_separately():
    base = {
        "enrolled": False,
        "failed": 0,
        "blocked": 0,
        "unchanged": True,
        "cuts": 1,
        "target": "correct",
        "preview": True,
        "corrected": True,
        "stopped": False,
    }
    missed = base | {"target": "stop159", "corrected": False, "preview": False, "unresolved": True}
    report = replay.summarize(
        {
            "en": [
                base,
                missed,
                missed | {"preview": True, "unresolved": False},
                base | {"failed": 1, "preview": False, "corrected": False, "stopped": True},
            ]
        }
    )
    assert report["transcription"] == {
        "stops": 2,
        "stopped": 0,
        "corrections": 2,
        "corrected": 1,
        "unresolved": 1,
        "falseStops": 1,
        "verificationTrials": 0,
        "verificationPreviews": 0,
        "skippedEnrollment": 0,
        "repeated": 0,
        "repeatCorrect": 0,
        "repeatWrong": 0,
        "repeatStops": 0,
        "recoveryOffered": 0,
        "manualPreviews": 0,
        "errors": 1,
        "wrongPreviews": 1,
    }
    assert "pcm" not in str(report) and "text" not in str(report)


def test_clean_repetition_is_independent_and_cannot_raise_first_pass_score(tmp_path):
    rng = np.random.default_rng(49)
    bank = {
        lang: {key: replay._encode(rng.normal(0, 300, 8000)) for key in (*replay._FIELDS, "retry")}
        for lang in replay._LANGS
    }
    path = tmp_path / "trial.json"
    path.write_text(json.dumps(bank))
    clean = replay.cases(path, retry=True)["ja"]["retry"]
    matched = replay.cases(path, retry_overlap=True)["ja"]["retry"]
    assert clean.keys() == matched.keys() == {0, 0.25, 0.5, 1}
    assert len(set(clean.values())) == 1 and len(set(matched.values())) == 4
    assert clean[0] == matched[0]
    bank["ja"]["retry"] = bank["ja"]["correct"]
    path.write_text(json.dumps(bank))
    with pytest.raises(ValueError):
        replay.cases(path, retry=True)
    miss = {
        "target": "correct",
        "enrolled": True,
        "cuts": 1,
        "failed": 0,
        "blocked": 0,
        "unchanged": True,
        "recovery": True,
        "stopped": False,
        "corrected": False,
        "preview": False,
    }
    report = replay.summarize(
        {
            "en": [
                miss | {"retry": miss | {"preview": True, "corrected": True}},
                miss | {"retry": miss | {"preview": True}},
                miss | {"retry": miss | {"failed": 1}, "manualPreview": True},
            ]
        }
    )["paired"]
    assert report["corrected"] == 0 and report["repeated"] == 3
    assert report["repeatCorrect"] == report["repeatWrong"] == 1
    assert report["manualPreviews"] == report["errors"] == 1


def test_invalid_enrollment_is_not_a_paired_trial_or_an_asr_miss():
    rows = [
        {"target": "correct", "enrolled": True, "enrollmentRejected": True},
        {"target": "stop159", "enrolled": True, "enrollmentRejected": True},
        {
            "target": "stop159",
            "enrolled": False,
            "cuts": 1,
            "failed": 0,
            "blocked": 0,
            "unchanged": True,
            "stopped": True,
            "corrected": False,
            "preview": False,
        },
    ]
    report = replay.summarize({"ja": rows})
    assert report["paired"]["skippedEnrollment"] == 2
    assert report["paired"]["stops"] == report["paired"]["corrections"] == 0
    assert report["transcription"]["stopped"] == 1
    assert report["transcription"]["skippedEnrollment"] == 0


def test_verification_control_requires_separate_audio_and_counts_misroutes(tmp_path):
    rng = np.random.default_rng(43)
    bank = {
        lang: {k: replay._encode(rng.normal(0, 300, 8000)) for k in (*replay._FIELDS, "verify")}
        for lang in replay._LANGS
    }
    path = tmp_path / "trial.json"
    path.write_text(json.dumps(bank))
    for lane in replay.cases(path, verification=True).values():
        assert len(lane["tests"]) == 24
        checks = [r for r in lane["tests"] if r["target"] == "verify"]
        assert len(checks) == 8
        for a, b in zip(checks[::2], checks[1::2], strict=True):
            assert a["enrolled"] is False and a | {"enrolled": True} == b
    bank["ja"]["verify"] = bank["zh"]["correct"]
    path.write_text(json.dumps(bank))
    with pytest.raises(ValueError):
        replay.cases(path, verification=True)
    del bank["ja"]["verify"]
    path.write_text(json.dumps(bank))
    with pytest.raises(ValueError):
        replay.cases(path, verification=True)
    assert len(replay.cases(path)["ja"]["tests"]) == 16

    success = {
        "target": "verify",
        "preview": True,
        "verifyPreview": True,
        "stopped": False,
        "enrolled": True,
        "cuts": 1,
        "failed": 0,
        "blocked": 0,
        "unchanged": True,
    }
    wrong = success | {"verifyPreview": False}
    missing = wrong | {"preview": False}
    report = replay.summarize({"zh": [success, wrong, missing, missing | {"stopped": True}]})
    paired = report["paired"]
    assert paired["verificationTrials"] == 4 and paired["verificationPreviews"] == 1
    assert paired["falseStops"] == paired["wrongPreviews"] == 1
    assert paired["stops"] == paired["corrections"] == paired["errors"] == 0
