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
    assert report["directions"]["seconds"] == {"lowerA": 2, "equal": 1, "lowerB": 3}
    assert report["directions"]["misses"] == {"lowerA": 6, "equal": 0, "lowerB": 0}
    assert "falseRejects" not in report["directions"]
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
    assert report["offlineVsUpgrade"]["changed"] == ["outputs/sample.jpg"]
    (folder / "offline/outputs/sample.jpg").write_bytes(b"modified")
    result = replay(tmp_path.resolve())[0]
    assert not result["offlineVsUpgrade"]["changed"] and result["status"] == "changed"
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


def test_paired_import_atomic_duplicate_fields_and_attribution():
    from pixcull.studio_trials import import_pairs

    good = {"seconds": 34, "misses": 1, "fatigue": 3}
    failed = {"failure": "timeout"}
    row = {"pair": 1, "order": "BA", "scene": "still", "A": good, "B": failed}
    base = [row]
    other = [row | {"pair": 2, "A": failed, "B": good}, row | {"pair": 3, "A": failed}]
    result = import_pairs(json.dumps(other), base)
    scene = result["report"]["scenes"]["still"]
    assert result["pairs"] == base + other and scene["count"] == 0
    assert scene["incomplete"] == {"onlyA": 1, "onlyB": 1, "neither": 1}
    with pytest.raises(ValueError, match="重复字段"):
        import_pairs(json.dumps(other).replace('"misses":', '"misses":4,"misses":'), base)
    for raw in ("[]", "[] " * 200000, "{", "null", json.dumps([row])):
        with pytest.raises(ValueError):
            import_pairs(raw, base)
    assert base == [row]


@pytest.mark.parametrize("change", ["choice", "extra", "source", "consent", "candidate"])
def test_candidate_rechecks_early_evidence_after_reading_final_stage(tmp_path, monkeypatch, change):
    from scripts import studio_acceptance as audit

    root = tmp_path.resolve()
    build = root / "local.whl"
    build.write_bytes(b"build-a")
    folder = root / "4"
    for stage in ("baseline", "upgrade", "rollback", "offline"):
        p = folder / stage
        (p / "outputs").mkdir(parents=True)
        (p / "sources").mkdir()
        (p / "decisions.json").write_text('{"item":"keep"}')
        (p / "sources/item.jpg").write_bytes(b"example")
        (p / "outputs/item.jpg").write_bytes(b"copy")
    (folder / "fixture.json").write_text('{"kind":"test","authorized":true}')
    original = audit.digest

    def during_read(path):
        value = original(path)
        if path == folder / "offline/outputs/item.jpg":
            if change == "choice":
                (folder / "baseline/decisions.json").write_text('{"item":"cull"}')
            elif change == "extra":
                (folder / "upgrade/outputs/new.jpg").write_bytes(b"x")
            elif change == "source":
                (folder / "baseline/sources/item.jpg").write_bytes(b"changed")
            elif change == "consent":
                (folder / "fixture.json").write_text('{"kind":"test","authorized":false}')
            else:
                build.write_bytes(b"build-b")
        return value

    monkeypatch.setattr(audit, "digest", during_read)
    if change == "candidate":
        with pytest.raises(ValueError, match="候选包发生变化"):
            review(targets(), build, replays=root)
    else:
        assert replay(root)[0] == {"generation": 4, "status": "invalid"}


def test_candidate_rejects_substitute_scope_and_strict_cli_prints_blockers(monkeypatch, capsys):
    import sys
    from dataclasses import replace

    from scripts import studio_acceptance as audit

    rows = targets()
    for first in (replace(rows[0], acceptance=""), replace(rows[0], status="待开发")):
        with pytest.raises(ValueError, match="工作树"):
            review([first, *rows[1:]])
    monkeypatch.setattr(sys, "argv", ["audit", "candidate", "--require-ready"])
    with pytest.raises(SystemExit) as error:
        audit.main()
    assert error.value.code == 1
    output = json.loads(capsys.readouterr().out)
    assert len(output["generations"]) == 12 and output["state"] == "blocked"
    assert output["gaps"] and not output["releaseAuthorized"]
    assert output["queueDigest"] == review(rows)["queueDigest"]


def test_paired_faster_but_fatiguing_keeps_order_ties_failures_and_quality_independent():
    base = {"seconds": 10, "fatigue": 3, "misses": 0}
    rows = [
        {"pair": i, "scene": "macro", "order": order, "A": a, "B": b}
        for i, (order, a, b) in enumerate([
            ("AB", base, dict(base, seconds=9, fatigue=7)),
            ("BA", dict(base, seconds=7, fatigue=6, misses=1), base),
            ("AB", base, dict(base, fatigue=9)),
            ("BA", {"failure": "timeout"}, base),
            ("BA", base, dict(base, seconds=8, fatigue=2)),
        ], 1)
    ]
    result = paired(rows)["scenes"]["macro"]
    assert [(item["pair"], item["faster"], item["order"], item["extra"]["fatigue"])
            for item in result["fatigueTradeoffs"]] == [(1, "B", "AB", 4), (2, "A", "BA", 3)]
    assert [item["pair"] for item in result["tradeoffs"]] == [2]
    assert result["count"] == 4 and result["attempts"] == 5


def test_anonymous_summary_separates_missing_files_from_replacements_and_new_outputs(tmp_path):
    root = tmp_path.resolve()
    folder = root / "4"
    folder.mkdir()
    (folder / "fixture.json").write_text('{"authorized":true,"kind":"test"}')
    for step in ("baseline", "upgrade", "rollback", "offline"):
        path = folder / step
        (path / "sources").mkdir(parents=True)
        (path / "outputs").mkdir()
        (path / "decisions.json").write_text('{"anonymous":"keep","other":"keep"}')
        for stem in ("anonymous", "other"):
            (path / "sources" / (stem + ".jpg")).write_bytes(b"image")
            (path / "outputs" / (stem + ".jpg")).write_bytes(b"export")
    (folder / "rollback/sources/anonymous.jpg").write_bytes(b"wrong original")
    (folder / "upgrade/outputs/other.jpg").rename(folder / "upgrade/outputs/other.png")
    (folder / "offline/outputs/anonymous.jpg").write_bytes(b"different")
    result = review(targets(), replays=root)["generations"][0]
    assert result["fileDelta"]["rollback"]["sources"]["modified"] == 1
    assert result["fileDelta"]["upgrade"]["outputs"] == {"added": 1, "missing": 1, "modified": 0}
    assert result["fileDelta"]["offlineVsUpgrade"]["outputs"] == {"added": 1, "missing": 1, "modified": 1}
    assert set(result["risks"]) == {
        "originals", "missing-output", "added-output", "modified-output", "rollback", "offline-repeat",
    }
    assert "anonymous" not in json.dumps(result) and result["replay"] == "changed"
