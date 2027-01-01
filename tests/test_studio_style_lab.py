from datetime import datetime

import pytest

from pixcull import studio_preference, studio_taste
from pixcull import studio_style_lab as lab


def test_personal_timeline_technical_correction_role_isolation_and_replay():
    individual = {
        "seq": 1,
        "action": "pair",
        "winner": 1,
        "indices": [0, 1],
        "role": "photographer",
        "scene": "food",
        "choice": "preferred",
    }
    s = {
        "settings": {"scene": "food"},
        "tasteLog": [
            individual,
            individual | {"seq": 2, "role": "client"},
            individual | {"seq": 3, "scene": "sports"},
        ],
        "history": [{"_taste": 1}],
    }
    weights = {"detail": 3, "area": 1, "laugh": -3, "frontal": -1}
    packet = {"weights": weights, "schema": "pixcull.personal.weights.1"}

    def change(mode, **kw):
        lab.change(s, dict(mode=mode, confirm=True, **kw))

    change("save", packet=packet)
    version = lab.read(s)["versions"][0]
    assert lab.export(s, {"version": version}) == packet
    with pytest.raises(ValueError):
        change("import", packet=packet | {"private": "people"})
    rows = [{"score": 0.6, "metrics": {"detail": 1}}, {"score": 0.59, "metrics": {"detail": 400}}]
    req = {"base": "base", "trial": version}
    trial = lab.compare(s, rows, [0, 1], req)
    assert trial["base"] == [0, 1] and trial["trial"] == [1, 0]
    assert trial["recent"] == 1 and trial["wins"] == [0, 1]
    assert len(trial["factors"]) == 1 and trial["factors"][0]["field"] == "detail"
    change("technical", seq=1)
    assert lab.compare(s, rows, [0, 1], req)["recent"] == 0
    with pytest.raises(ValueError):
        change("forget", seq=2)
    change("composition", seq=1)
    assert lab.compare(s, rows, [0, 1], req)["recent"] == 1
    change("forget", seq=1)
    assert len(s["tasteLog"]) == 2 and s["history"] == [{}]
    assert lab.compare(s, rows, [0, 1], req)["recent"] == 0
    change("remove", version=version)
    assert not lab.read(s)["versions"]
    change("import", packet=packet)
    assert lab.read(s)["versions"] == [version]
    s["tasteRole"] = "client"
    with pytest.raises(ValueError):
        lab.export(s, {"version": version})
    studio_preference.configure(s, {"action": "forgetTaste", "confirm": True})
    assert "tasteVersions" not in s


def test_quiet_and_cross_midnight_limit_without_affecting_ranking():
    s = {"collectTaste": True, "tasteRole": "photographer"}
    settings = {"from": 22 * 60, "until": 7 * 60, "cap": 1, "quiet": False}
    lab.change(s, {"mode": "quiet", "confirm": True, "settings": settings})
    for hour, count in [(22, 0), (0, 0), (6, 0), (7, 1), (21, 1)]:
        assert lab.can_ask(s, datetime(2026, 1, 2, hour, 0)) == count
    lab.change(s, {"mode": "quiet", "confirm": True, "settings": settings | {"quiet": True}})
    group = {"rows": [{"score": 0.7}, {"score": 0.71}]}
    result = studio_taste.preview(
        s, group, {"scope": "group", "weights": studio_taste.DEFAULTS}, [0, 1]
    )
    assert not result["clarify"]
    assert result["groups"][0]["ranked"] == [1, 0] and not result["groups"][0]["factors"]


@pytest.fixture
def two_sessions(tmp_path, monkeypatch):
    from PIL import Image

    from pixcull import studio

    monkeypatch.setattr(studio, "_base", lambda: tmp_path / "workspace")
    folder = tmp_path / "private-photos"
    folder.mkdir()
    for i in range(18):
        Image.new("RGB", (50, 40), "teal").save(folder / f"private-{i:02}.jpg")
    projects = [studio._project(studio.create("personal", folder, fresh=True)) for _ in range(2)]
    for p in projects:
        s = studio._load(p / "state.json")
        s.update(applied=True, collectTaste=True, tasteRole="photographer")
        for i in range(18):
            person = {"frontal": bool(i % 2), "name": "PRIVATE", "box": [10, 10]}
            metrics = {"people": [person], "detail": 100}
            studio._write(p / "measurements" / f"{i}.json", studio._json({"metrics": metrics}))
        if p == projects[0]:
            event = {
                "origin": "human",
                "action": "pair",
                "scene": "general",
                "role": "photographer",
                "choice": "preferred",
                "indices": [0, 1],
                "winner": 1,
            }
            events = [
                event | {"seq": i + 1, "indices": [2 * i, 2 * i + 1], "winner": 2 * i + 1}
                for i in range(8)
            ]
            events.extend(
                event | {"seq": i + 9, "winner": 0} | change
                for i, change in enumerate(
                    [
                        {"role": "lead"},
                        {"role": "delivery"},
                        {"role": "client"},
                        {"origin": "assistant"},
                        {"scene": "family"},
                        {"intent": "technical"},
                        {},
                    ]
                )
            )
            events.append({"seq": 16, "undo": 15})
            s.update(tasteLog=events, manual={"0": "keep"}, revision=16)
            s["tasteVersions"] = {"v1": studio_taste.DEFAULTS | {"frontal": 2}}
        studio._save(p, s)

    def call(i, action="tasteHistory", **kw):
        p = projects[i]
        current = studio._load(p / "state.json")
        return studio.command(
            {"action": action, "id": p.name, "revision": current["revision"]} | kw
        )

    return projects, call


def test_replay_scores_measured_photos_with_gallery_ranker(two_sessions):
    projects, call = two_sessions
    before = (projects[0] / "state.json").read_bytes()
    result = call(0, "tasteReplay", indices=[2, 3], base="base", trial="v1")
    assert result["recent"] == 3 and result["wins"] == [0, 3]
    assert result["base"] == [2, 3] and result["trial"] == [3, 2]
    assert (projects[0] / "state.json").read_bytes() == before


def test_old_session_export_is_read_only_and_separate_from_local_history(two_sessions):
    import json

    from pixcull import studio

    paths, call = two_sessions
    before = (paths[0] / "state.json").read_bytes()
    result = call(0, mode="export")
    raw = json.dumps(result["packet"])
    assert not any(x in raw for x in ("PRIVATE", "box", "private-", paths[0].name, "client"))
    assert result["skipped"] == 0
    request = {
        "mode": "inspect",
        "base": "base",
        "trial": "base",
        "snapshot": raw,
        "indices": [2, 3],
    }
    with pytest.raises(ValueError, match="本项目"):
        call(0, **request)
    target = paths[1] / "state.json"
    original = target.read_bytes()
    trial = call(1, **request)
    assert original == target.read_bytes()
    assert trial["groups"] == 8 and trial["photos"] == 16 and not trial["saved"]
    assert trial["earlier"]["positions"] == [3, 4, 5]
    assert trial["latest"]["positions"] == [6, 7, 8]
    assert trial["model"]["validation"] == {
        "baseWins": 0,
        "candidateWins": 3,
        "checked": 3,
        "regressions": 0,
    }
    assert trial["before"] == [2, 3] and trial["after"] == [3, 2]
    source = trial["source"]
    write = {
        "mode": "migrate",
        "confirm": True,
        "review": trial["review"],
        "snapshot": raw,
        "source": source,
    }
    with pytest.raises(ValueError, match="先重新回放"):
        call(1, "tasteChange", **(write | {"review": "x"}))
    with pytest.raises(ValueError, match="确认"):
        call(1, "tasteChange", **(write | {"confirm": False}))
    call(1, "tasteChange", **write)
    assert call(1, "open")["taste"]["hasRules"]
    assert call(1, "tasteReport")["events"] == []
    assert call(1, "tasteVersions")["sources"][0]["groups"] == 8
    with pytest.raises(ValueError, match="重新回放"):
        call(1, "tasteChange", **write)
    del request["snapshot"]
    again = call(1, source=source, **request)
    assert again["saved"] and again["after"] == trial["after"]
    with pytest.raises(ValueError, match="已保存"):
        call(1, "tasteChange", **(write | {"review": again["review"]}))
    call(1, "tasteChange", mode="removeSource", source=source, confirm=True)
    with pytest.raises(ValueError, match="来源"):
        call(1, source=source, **request)
    assert before == (paths[0] / "state.json").read_bytes()
    assert json.loads(original) | {"revision": 2} == studio._load(target)

    call(0, "tasteChange", mode="forget", seq=1, confirm=True)
    fresh = call(0, mode="export")["packet"]
    assert len(fresh["points"]) == 14
    fewer = call(1, snapshot=json.dumps(fresh), **request)
    assert fewer["model"]["reason"] == "insufficient"
    assert fewer["after"] == fewer["before"]
    call(1, "tasteChange", **(write | {"review": fewer["review"], "snapshot": json.dumps(fresh)}))
    call(1, "forgetTaste", confirm=True)
    assert "tasteSources" not in studio._load(target)


def test_personal_history_untrusted_import_and_role_guards(two_sessions):
    import copy
    import json

    paths, call = two_sessions
    doc = call(0, mode="export")["packet"]
    params = {"mode": "inspect", "base": "base", "trial": "base"}
    target = paths[1] / "state.json"
    before = target.read_bytes()
    cases = [
        doc | {"address": "/private"},
        doc | {"source": "../"},
        doc | {"scene": "school"},
        doc | {"groups": [[0, 1, 2]]},
        doc | {"groups": [[0, 0, 0]]},
        doc | {"points": doc["points"] + [doc["points"][0]]},
        doc | {"groups": [None]},
        doc | {"groups": doc["groups"] * 100},
        doc | {"groups": [[False, 0, 1]]},
    ]
    for value in (True, None, {}, "private", float("nan"), 1e240):
        bad = copy.deepcopy(doc)
        bad["points"][0][0] = value
        cases.append(bad)
    for raw in ["{", "x" * 524289, '{"schema":1,' + json.dumps(doc)[1:], *map(json.dumps, cases)]:
        with pytest.raises(ValueError):
            call(1, snapshot=raw, **params)
    assert target.read_bytes() == before
    call(1, "setTaste", enabled=True, role="client")
    with pytest.raises(ValueError, match="摄影师"):
        call(1, snapshot=json.dumps(doc), **params)
    with pytest.raises(ValueError, match="摄影师"):
        call(1, mode="export")


def test_shoot_style_reversal_excludes_reused_frames_and_respects_locks(two_sessions):
    import json

    from pixcull import studio

    paths, call = two_sessions
    doc = call(0, mode="export")["packet"]
    doc["groups"].insert(1, doc["groups"][-1])
    for group in doc["groups"][-3:]:
        group[0] = group[1]
    req = {"mode": "inspect", "base": "base", "trial": "base", "indices": [0, 1]}
    changed = call(1, snapshot=json.dumps(doc), **req)
    assert changed["model"]["reason"] in ("drift", "insufficient", "overlap")
    assert changed["latest"]["hits"] == [3, 3]
    assert changed["before"] == changed["after"]
    state = studio._load(paths[1] / "state.json")
    state["manual"]["0"] = "keep"
    studio._save(paths[1], state)
    result = call(1, snapshot=json.dumps(call(0, mode="export")["packet"]), **req)
    assert result["model"]["reason"] == "candidate"
    assert result["before"] == result["after"] == [0, 1]


def test_history_short_reads_and_skips_missing_scores(two_sessions, monkeypatch):
    from pixcull import studio

    paths, call = two_sessions
    read = studio._load
    names = []

    def count(path):
        if path.parent.name == "measurements":
            names.append(path.stem)
        return read(path)

    monkeypatch.setattr(studio, "_load", count)
    call(0, "tasteReplay", indices=[12, 13], base="base", trial="v1")
    assert len(names) == 6 and set(names) == {str(i) for i in range(10, 16)}
    (paths[0] / "measurements" / "13.json").unlink()
    result = call(0, mode="export")
    assert result["skipped"] == 1 and len(result["packet"]["points"]) == 14
    assert not studio._PREVIEWS


def test_history_export_pauses_before_large_read_and_leaves_no_partial_copy(
    two_sessions, monkeypatch
):
    from pixcull import studio

    paths, call = two_sessions
    p = paths[0]
    inventory = studio._load(p / "inventory.json")
    state = studio._load(p / "state.json")
    state["tasteLog"] = [
        state["tasteLog"][0] | {"indices": [2 * i, 2 * i + 1], "seq": i + 1, "winner": 2 * i + 1}
        for i in range(65)
    ]
    state.update(total=130, revision=65)
    studio._save(p, state)
    studio._write(
        p / "inventory.json",
        studio._json(inventory + [inventory[0] | {"name": f"extra-{i}.jpg"} for i in range(112)]),
    )
    before = (p / "state.json").read_bytes()
    monkeypatch.setattr(studio.budget, "suspend_analysis", lambda p: True)
    with pytest.raises(ValueError, match="系统持续繁忙"):
        call(0, mode="export")
    assert (p / "state.json").read_bytes() == before and not studio._PREVIEWS
    monkeypatch.setattr(studio.budget, "suspend_analysis", lambda p: False)
    result = call(0, mode="export")
    assert len(result["packet"]["groups"]) == 9
    assert result["skipped"] == 65 - 9


def test_two_saved_histories_independent_after_forgetting_one(two_sessions):
    import json

    _, call = two_sessions
    doc = call(0, mode="export")["packet"]
    different = doc | {"source": "a" * 24, "groups": [[v[1], *v[1:]] for v in doc["groups"]]}
    args = {"mode": "inspect", "base": "base", "trial": "base", "indices": [0, 1]}
    for item in [doc, different]:
        raw = json.dumps(item)
        result = call(1, snapshot=raw, **args)
        call(
            1,
            "tasteChange",
            mode="migrate",
            snapshot=raw,
            source=item["source"],
            confirm=True,
            review=result["review"],
        )
    before = call(1, source=doc["source"], **args)
    assert before["after"] == [1, 0]
    assert call(1, source=different["source"], **args)["after"] == [0, 1]
    call(1, "tasteChange", mode="removeSource", source=different["source"], confirm=True)
    after = call(1, source=doc["source"], **args)
    assert after["model"] == before["model"] and after["after"] == before["after"]
    assert len(call(1, "tasteVersions")["sources"]) == 1
    assert call(1, "tasteReport")["events"] == []


def test_invalid_observations_and_lost_subject_never_explain_a_preference():
    from pixcull import studio_taste as taste

    ref = {"frontal": True, "area": 0.3, "laugh": 0.9}
    lost = {"score": 0.5, "subject": 1, "metrics": {"people": [ref]}}
    assert taste.evidence(lost) == {}
    for value in (None, "unknown", -1, float("inf"), float("nan"), 10**500):
        broken = {"frontal": value, "area": value, "laugh": value}
        bad = {"score": 0.5, "metrics": {"detail": value, "people": [broken]}}
        assert taste.evidence(bad) == {}
        clean = {"score": 0.5, "metrics": {"detail": 44, "people": [ref]}}
        assert lab.factors([clean, bad], [0, 1], [0, 1], dict.fromkeys(taste.AXES, 2)) == []
    mixed = {"metrics": {"detail": 0, "people": [None, {"area": "bad"}, ref]}}
    assert taste.evidence(mixed) == {"detail": 0.0, "frontal": 1.0, "area": 0.3, "laugh": 0.9}


def test_three_rank_factors_are_real_and_shared_by_the_entire_comparison():
    rows = [
        {"score": 0.5, "metrics": {"detail": 200, "people": [
            {"frontal": True, "area": 0.8, "laugh": 0.5}
        ]}},
        {"score": 0.5, "metrics": {"detail": 199, "people": [
            {"frontal": False, "area": 0.3, "laugh": 0.8}
        ]}},
    ]
    factors = lab.factors(rows, [0, 1], [0, 1], dict.fromkeys(["frontal", "detail", "area", "laugh"], 1))
    assert [f["field"] for f in factors] == ["frontal", "area", "laugh"]
    assert [f["effect"] for f in factors] == pytest.approx([0.04, 0.02, -0.012])
    assert factors[0]["values"] == [1.0, 0.0]
    rows.append({"score": 0.5, "metrics": {}})
    assert not lab.factors(rows, [0, 1, 2], [0, 1, 2], {"detail": 1, "area": 2})
