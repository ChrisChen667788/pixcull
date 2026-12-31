import json
from pathlib import Path

import pytest

from pixcull.studio_trials import paired
from scripts.release_plan import targets
from scripts.studio_acceptance import replay, review


def test_paired_trials_preserve_failures_order_and_insufficient_samples():
    rows = [
        {
            "pair": i + 1,
            "scene": "macro",
            "order": "AB" if i % 2 == 0 else "BA",
            "A": {"seconds": 23, "misses": 0, "fatigue": 5},
            "B": {"seconds": 20 + i, "misses": 1, "fatigue": 4},
        }
        for i in range(6)
    ]
    assert paired(rows[:5])["scenes"]["macro"]["differences"]["fatigue"]["interval95"] is None
    rows.append(rows[0] | {"pair": 7, "B": {"failure": "timeout"}})
    report = paired(rows)["scenes"]["macro"]
    assert report["count"] == 6 and report["attempts"] == 7
    assert report["order"] == {"AB": 4, "BA": 3}
    assert report["failures"] == [{"pair": 7, "arm": "B", "reason": "timeout"}]
    assert report["differences"]["seconds"] == {"median": -0.5, "interval95": [-3, 2]}
    for invalid in (
        rows[0],
        rows[0] | {"pair": 8, "A": {"failure": "unknown"}},
        rows[0] | {"names": "hidden"},
    ):
        with pytest.raises(ValueError):
            paired(rows + [invalid])


def test_replay_checks_files_and_decisions_in_each_direction(tmp_path):
    folder = tmp_path.resolve() / "4"
    folder.mkdir()
    (folder / "fixture.json").write_text('{"authorized":true,"kind":"test"}')
    for key in ("baseline", "upgrade", "rollback", "offline"):
        directory = folder / key
        directory.mkdir()
        (directory / "decisions.json").write_text('{"sample":"keep"}')
        for group in ("sources", "outputs"):
            (directory / group).mkdir()
            (directory / group / "sample.jpg").write_bytes(b"synthetic")
    rows = replay(tmp_path.resolve())
    assert rows[0]["status"] == "match" and rows[-1]["status"] == "missing"
    (folder / "rollback/decisions.json").write_text('{"sample":"maybe"}')
    (folder / "upgrade/outputs/sample.jpg").write_bytes(b"modified")
    report = replay(tmp_path.resolve())[0]
    assert report["status"] == "changed"
    assert report["steps"]["rollback"]["choices"] == ["sample"]
    assert report["steps"]["upgrade"]["changed"] == ["outputs/sample.jpg"]
    file = folder / "offline/outputs/sample.jpg"
    file.unlink()
    file.symlink_to(folder / "baseline/outputs/sample.jpg")
    assert replay(tmp_path.resolve())[0]["status"] == "invalid"
    (folder / "fixture.json").write_text('{"authorized":false,"kind":"real"}')
    assert replay(tmp_path.resolve())[0]["status"] == "invalid"


def test_candidate_blocks_unaccepted_build_without_publishing(tmp_path):
    artifact = tmp_path.resolve() / "test.whl"
    artifact.write_bytes(b"synthetic")
    report = review(targets(), artifact)
    assert len(report["gaps"]) == sum(r.status != "已验收" for r in targets())
    assert not report["releaseAuthorized"] and report["state"] == "blocked"
    assert str(tmp_path) not in json.dumps(report)
    assert report["artifact"]["size"] == 9
    with pytest.raises(ValueError):
        review(targets()[:-1])
    with pytest.raises(ValueError):
        review(targets(), Path("bad.bin"))


def test_order_effect_and_failed_arms_are_not_erased_in_five_scenes():
    from pixcull.studio_trials import SCENES

    rows = []
    for scene in SCENES:
        for i in range(8):
            rows.append(
                {
                    "pair": i + 1,
                    "scene": scene,
                    "order": "BA" if i % 2 else "AB",
                    "A": {"seconds": 22, "misses": 0, "fatigue": 4},
                    "B": {"seconds": 25 if i % 2 else 19, "misses": 1, "fatigue": 3},
                }
            )
    report = paired(rows)
    assert len(report["scenes"]) == 5
    for scene in report["scenes"].values():
        assert scene["oppositeDirections"] == ["seconds"]
        assert scene["intervalStatus"] == "available"
        assert scene["orders"]["AB"]["median"]["seconds"] == -3
        assert scene["orders"]["BA"]["median"]["seconds"] == 3
        assert scene["differences"]["seconds"]["median"] == 0
    rows[1]["B"] = {"failure": "crash"}
    rows[1]["A"] = {"failure": "cancelled"}
    result = paired(rows)["scenes"][SCENES[0]]
    assert result["count"] == 7 and result["attempts"] == 8
    assert result["orders"]["BA"]["attempts"] == 4 and result["orders"]["BA"]["count"] == 3
    assert len(result["failures"]) == 2
    assert result["intervalStatus"] == "imbalanced"
    assert result["differences"]["seconds"]["interval95"] is None


@pytest.mark.parametrize("n", [1, 5, 6, 7, 10, 50, 300, 999, 1000])
def test_cached_sign_cutoff_agrees_with_exact_tail(n):
    from math import comb

    from pixcull.studio_trials import _cutoff

    mass = 0
    exact = None
    for k in range(n // 2):
        mass += comb(n, k)
        if mass * 40 > 2**n:
            break
        exact = k
    assert _cutoff(n) == exact


def test_replay_pixel_diagnostics_do_not_waive_a_byte_change_or_expose_payload(tmp_path):
    import hashlib

    from PIL import Image, ImageCms

    root = tmp_path.resolve()
    wheel = root / "local.whl"
    wheel.write_bytes(b"version")
    proof = {
        "kind": "test",
        "authorized": True,
        "to": "4.0.0.dev1",
        "artifactSha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
    }
    folder = root / "4"
    folder.mkdir()
    (folder / "fixture.json").write_text(json.dumps(proof))
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    for stage in ("baseline", "upgrade", "rollback", "offline"):
        path = folder / stage
        (path / "outputs").mkdir(parents=True)
        (path / "sources").mkdir()
        (path / "decisions.json").write_text('{"anon":"keep"}')
        (path / "sources/anon.jpg").write_bytes(b"fixture")
        current = bytearray(profile)
        if stage == "upgrade":
            current[35] = (current[35] + 1) % 60
        if stage == "offline":
            current[-1] ^= 1
        Image.new("RGB", (40, 40), "red" if stage == "rollback" else "blue").save(
            path / "outputs/anon.png", icc_profile=bytes(current)
        )
    first = replay(root, explain=True)[0]
    assert first["status"] == "changed"
    checks = {k: v["diagnostics"]["outputs/anon.png"] for k, v in first["steps"].items()}
    assert checks["upgrade"] == {
        "status": "compared",
        "samePixels": True,
        "profile": "creationFieldOnly",
    }
    assert checks["rollback"]["samePixels"] is False
    assert checks["offline"]["profile"] == "changed"
    result = review(targets(), wheel, replays=root)
    assert result["state"] == "blocked" and not result["releaseAuthorized"]
    assert sum(x["targets"] for x in result["generations"]) == 200
    assert result["generations"][0]["boundToArtifact"]
    assert result["generations"][0]["stages"]["rollback"]["changed"] == 1
    assert "anon.png" not in json.dumps(result)
    wheel.write_bytes(b"other")
    assert not review(targets(), wheel, replays=root)["generations"][0]["boundToArtifact"]
    (folder / "fixture.json").write_text(json.dumps(proof | {"to": "5.0.0"}))
    assert replay(root)[0]["status"] == "invalid"
    (folder / "fixture.json").write_text(json.dumps(proof))
    (folder / "baseline/decisions.json").write_text('{"anon":"keep","anon":"keep"}')
    assert replay(root)[0]["status"] == "invalid"
    (folder / "baseline/decisions.json").write_text('{"anon":"keep"}')
    (root / "copy").hardlink_to(folder / "baseline/outputs/anon.png")
    assert replay(root)[0]["status"] == "invalid"
    wheel.write_bytes(b"")
    with pytest.raises(ValueError):
        review(targets(), wheel)


def test_blind_trial_does_not_impute_legacy_rejections_or_mask_speed_tradeoffs():
    rows = [
        {
            "scene": "portrait",
            "order": "AB" if i % 2 == 0 else "BA",
            "pair": i + 1,
            "A": {"seconds": 37, "misses": 0, "fatigue": 4, "falseRejects": 1},
            "B": {"seconds": 29, "misses": 0, "fatigue": 3, "falseRejects": i},
        }
        for i in range(8)
    ]
    result = paired(rows)["scenes"]["portrait"]
    assert result["differences"]["falseRejects"] == {"median": 2.5, "interval95": [-1, 6]}
    assert result["middle50"]["falseRejects"] == [0.75, 4.25]
    assert [case["pair"] for case in result["tradeoffs"]] == list(range(3, 9))
    assert result["tradeoffs"][0]["faster"] == "B"
    for row in rows[-2:]:
        for arm in "AB":
            del row[arm]["falseRejects"]
    rows[-1]["A"].update(seconds=21, misses=1)
    result = paired(rows)["scenes"]["portrait"]
    assert result["falseRejectPairs"] == 6
    assert result["differences"]["falseRejects"] == {"median": 1.5, "interval95": None}
    assert result["differences"]["misses"]["interval95"] == [-1, 0]
    assert result["tradeoffs"][-1] == {
        "pair": 8,
        "order": "BA",
        "faster": "A",
        "secondsSaved": 8,
        "extra": {"misses": 1},
    }
    rows[0]["A"].pop("falseRejects")
    with pytest.raises(ValueError, match="两次"):
        paired(rows)
    for bad in [None, -1, True, 100001, 1.2, "2"]:
        rows[0]["A"]["falseRejects"] = bad
        with pytest.raises(ValueError, match="误剔"):
            paired(rows)
    rows[0]["A"] = {"failure": "cancelled"}
    result = paired(rows)["scenes"]["portrait"]
    assert result["count"] == 7 and result["falseRejectPairs"] == 5
