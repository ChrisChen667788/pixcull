"""Local account, role and scope isolation using invented projects and measured features."""

import json

import pytest
from PIL import Image

from pixcull import studio
from pixcull import studio_taste as taste


@pytest.fixture
def projects(tmp_path, monkeypatch):
    monkeypatch.setattr(studio, "_base", lambda: tmp_path / "workspace")
    folder = tmp_path / "photos"
    folder.mkdir()
    for i in range(5):
        Image.new("RGB", (55, 80), (i * 10, 0, 0)).save(folder / f"{i}.jpg")
    return [studio.create("personal", folder, fresh=True) for _ in range(2)]


@pytest.mark.parametrize("scope", ["group", "project", "team", "purpose", "personal"])
def test_rule_scope_and_conflicts(projects, scope):
    first, second = projects

    def req(**data):
        return studio.command(
            {
                "action": "tasteRules",
                "id": first,
                "revision": 0,
                "scope": scope,
                "op": "read",
                "context": "交付",
                "indices": [1, 2],
                "version": "",
                **data,
            }
        )

    weights = taste.DEFAULTS | {"detail": 2}
    assert req()["weights"] == taste.DEFAULTS
    if scope in taste.SHARED:
        with pytest.raises(ValueError, match="跨项目"):
            req(op="save", weights=weights)
    saved = req(op="save", weights=weights, confirmFuture=True)
    assert req(indices=[2, 1])["weights"] == weights
    assert req(id=second)["weights"] == (weights if scope in taste.SHARED else taste.DEFAULTS)
    if scope == "group":
        assert req(indices=[0, 1])["weights"] == taste.DEFAULTS
    if scope in ("team", "purpose"):
        assert req(context="杂志")["weights"] == taste.DEFAULTS
    with pytest.raises(ValueError, match="变更"):
        req(op="save", weights=weights, confirmFuture=True)
    restored = req(op="undo", version=saved["version"], confirmFuture=True)
    assert restored["weights"] == taste.DEFAULTS
    assert not req(op="clear", confirm=True, version=restored["version"], confirmFuture=True)[
        "version"
    ]
    saved = req(op="save", weights=weights, confirmFuture=True)
    studio.command(
        {"action": "setTaste", "role": "client", "enabled": True, "revision": 0, "id": first}
    )
    assert req(revision=1)["weights"] == taste.DEFAULTS
    assert "jpg" not in json.dumps(saved)


def samples(n=12):
    rows = [
        {"metrics": {"detail": 5, "people": [{"frontal": i % 2 == 1}]}, "score": 0.5}
        for i in range(2 * n)
    ]
    pairs = [{"indices": [i, i + 1], "winner": i + 1} for i in range(0, 2 * n, 2)]
    return rows, pairs


def test_rare_votes_drift_and_lock_preservation():
    rows, pairs = samples()
    allowed = set(range(len(rows)))
    assert taste.learn(rows, pairs[:4] * 5, allowed)["reason"] == "insufficient"
    result = taste.learn(rows, pairs, allowed)
    assert result["reason"] == "candidate"
    assert taste.order(rows, [0, 1], result["weights"]) == ([0, 1], [1, 0])
    rows[0]["manual"] = "keep"
    assert taste.order(rows, [0, 1], result["weights"])[1] == [0, 1]
    for pair in pairs[-3:]:
        pair["winner"] -= 1
    assert taste.learn(rows, pairs, allowed)["reason"] == "drift"


def test_holdout_and_clarification():
    rows, pairs = samples()
    doc = {"rows": rows, "keep": [1], "limit": 1, "critical": [1], "comparisons": pairs}
    docs = [doc | {"shoot": "a", "photographer": 1}, doc | {"shoot": "b", "photographer": 1}]
    assert taste.evaluate(docs, "photographer")[0]["evidence"] == 0
    hold = taste.evaluate(docs, "shoot")[0]
    assert hold["candidate"]["f1"] == hold["candidate"]["winRate"] == 1
    assert hold["candidate"]["criticalMisses"] == 0
    assert hold["base"]["criticalMisses"] == 1
    state = {
        "collectTaste": True,
        "tasteRole": "lead",
        "tasteLog": [
            {"seq": 1, "role": "lead", "choice": "preferred", "winner": 1, "indices": [0, 1]}
        ],
    }
    view = {"rows": rows, "groups": [{"kind": "burst", "indices": p["indices"]} for p in pairs]}
    result = taste.preview(
        state,
        view,
        {"scope": "project", "weights": taste.DEFAULTS, "learn": True},
        list(range(len(rows))),
    )
    assert not result["learn"] and len(result["clarify"]) == 3
    assert [0, 1] not in result["clarify"]


def test_one_clarification_session_per_role_across_reopen(projects, monkeypatch):
    uid = projects[0]
    rows, _ = samples(2)
    view = {"rows": rows, "groups": [{"kind": "burst", "indices": [0, 1]}]}
    monkeypatch.setattr(studio, "_view", lambda p, s, items: view)
    req = {"id": uid, "indices": [0, 1], "scope": "group", "weights": taste.DEFAULTS, "learn": True}
    studio.command(
        {"id": uid, "revision": 0, "action": "setTaste", "enabled": True, "role": "lead"}
    )

    def preview(rev):
        return studio.command(req | {"revision": rev, "action": "tastePreview"})["clarify"]

    assert preview(1) == [[0, 1]]
    ack = req | {"revision": 1, "action": "tasteAsked", "pairs": preview(1)}
    studio.command(ack)
    assert preview(1) == []
    with pytest.raises(ValueError):
        studio.command(ack)
    studio.command(
        {"id": uid, "revision": 1, "action": "setTaste", "enabled": True, "role": "client"}
    )
    assert preview(2) == [[0, 1]]
    studio.command({"id": uid, "revision": 2, "action": "forgetTaste", "confirm": True})
    assert "tasteAsked" not in json.loads((studio._project(uid) / "state.json").read_bytes())


def test_holdout_quarantines_shared_assets_and_recalculates():
    from pixcull.studio_holdout import audit

    rows, pairs = samples()

    def session(n):
        return {
            "genre": "portrait",
            "source": "synthetic",
            "status": "complete",
            "disputed": False,
            "consent": True,
            "photographer": f"anon_{n}",
            "shoot": f"s{n}",
            "assets": [f"{n * 100 + i:064x}" for i in range(len(rows))],
            "limit": 1,
            "keep": [1],
            "critical": [1],
            "comparisons": pairs,
            "rows": [
                dict(r, baseline=r["score"], manual="keep" if i == 1 else None)
                for i, r in enumerate(rows)
            ],
        }

    docs = [
        session(1),
        session(2),
        session(3) | {"status": "pending"},
        session(4) | {"disputed": True},
        session(5) | {"consent": False},
    ]
    snap = {"schema": "pixcull.holdout.v1", "sessions": docs}
    result = audit(snap)
    assert result["excluded"] == {"notCleared": 3}
    assert "anon_" not in json.dumps(result) and not result["activation"]
    report = result["genres"]["portrait"]["photographer"]
    assert report["status"] == "inspect" and report["base_f1"] == 0
    result = audit(snap | {"withdrawn": ["s1"]})
    assert result["genres"]["portrait"]["photographer"]["status"] == "insufficient"
    assert result["excluded"]["withdrawn"] == 1
    docs[2]["assets"][0] = docs[0]["assets"][2]
    assert audit(snap)["excluded"]["sharedAssets"] == 1
    docs[0]["assets"][2] = "f" * 64
    docs[1]["source"] = "photographer"
    with pytest.raises(ValueError, match="混合"):
        audit(snap)


def test_named_rule_discovery_does_not_leak_other_roles_or_scopes(projects):
    first, second = projects

    def call(project, revision, op, scope="purpose", **kw):
        return studio.command(
            dict(
                action="tasteRules",
                id=project,
                revision=revision,
                op=op,
                scope=scope,
                indices=[0, 1],
                **kw,
            )
        )

    def save(project, revision, name, scope):
        return call(
            project,
            revision,
            "save",
            scope,
            weights=taste.DEFAULTS,
            context=name,
            confirmFuture=True,
            version="",
        )

    assert not call(first, 0, "list")["names"]
    save(first, 0, "图册｜精选", "purpose")
    save(first, 0, "客片 A", "team")
    assert call(second, 0, "list")["names"] == ["图册｜精选"]
    assert call(second, 0, "list", "team")["names"] == ["客片 A"]
    with pytest.raises(ValueError):
        call(second, 0, "list", "personal")
    with pytest.raises(ValueError):
        call(second, 0, "read", context=123)
    studio.command(
        {"id": second, "action": "setTaste", "revision": 0, "role": "delivery", "enabled": False}
    )
    assert not call(second, 1, "list")["names"]
    save(second, 1, "仅审核", "purpose")
    assert call(second, 1, "list")["names"] == ["仅审核"]
    assert call(first, 0, "list")["names"] == ["图册｜精选"]


def test_prior_comparisons_require_recording_and_follow_current_role(projects):
    uid = projects[0]

    def act(action, revision, **kw):
        return studio.command(dict(id=uid, action=action, revision=revision, **kw))

    with pytest.raises(ValueError):
        act("tastePrior", 0)
    act("setTaste", 0, role="client", enabled=True)
    act("tasteTrial", 1, origin="human", indices=[2, 3], winner=3, value="preferred")
    assert act("tastePrior", 2)["comparisons"] == [{"indices": [2, 3]}]
    act("setTaste", 2, role="lead", enabled=True)
    assert act("tastePrior", 3)["comparisons"] == []
    act("undo", 3)
    act("setTaste", 4, role="client", enabled=True)
    assert act("tastePrior", 5)["comparisons"] == []


def test_holdout_stays_within_groups_and_reports_displaced_critical_photos():
    from pixcull.studio_holdout import audit

    rows, pairs = samples()

    def session(index):
        return {
            "shoot": f"private_{index}",
            "photographer": f"anon_{index}",
            "genre": "portrait",
            "source": "synthetic",
            "consent": True,
            "disputed": False,
            "status": "complete",
            "assets": [f"{index * 100 + n:064x}" for n in range(len(rows))],
            "rows": [dict(r, baseline=r["score"]) for r in rows],
            "groups": [pair["indices"] for pair in pairs],
            "comparisons": pairs,
            "limit": 1,
            "keep": [1],
            "critical": [1],
        }

    docs = [session(i) for i in range(4)]
    docs[0].update(keep=[0, 1], critical=[0, 1])
    snap = {"schema": "pixcull.holdout.v1", "sessions": docs}
    report = audit(snap)
    assert "private_" not in json.dumps(report) and "anon_" not in json.dumps(report)
    for axis in ("shoot", "photographer"):
        result = report["genres"]["portrait"][axis]
        assert result["candidate_f1"] > result["base_f1"]
        assert result["status"] == "keepBaseline"
        assert result["newCriticalMisses"] == 1
        fold = result["folds"][0]
        assert fold["base"]["criticalMisses"] == fold["candidate"]["criticalMisses"] == 1
        assert fold["candidate"]["movedFrames"] == 24 and fold["candidate"]["changed"] == 12
        assert fold["candidate"]["newCriticalMisses"] == 1 and fold["groupCount"] == 12
    docs[0].update(keep=[1], critical=[1])
    assert audit(snap)["genres"]["portrait"]["photographer"]["status"] == "inspect"
    # The top two slots originally belong to the first group. A global sort would
    # incorrectly give one to the winner of another group, out of scope.
    docs[0].update(limit=2, keep=[0, 1], critical=[0, 1])
    assert audit(snap)["genres"]["portrait"]["shoot"]["folds"][0]["candidate"]["f1"] == 1
    for bad in ([[0, 1], [1, 2]], [[0, 2], [1, 3]], [[1]], [[2, False]], []):
        docs[0]["groups"] = bad
        with pytest.raises(ValueError):
            audit(snap)


def test_recent_repeated_comparisons_are_not_buried_in_training_examples():
    rows, pairs = samples(12)
    updated = [dict(p, winner=p["indices"][0]) for p in pairs[:3]]
    learned = taste.learn(rows, pairs + updated, set(range(len(rows))))
    assert learned["n"] == 12
    assert learned["reason"] == "drift" and learned["weights"] == taste.DEFAULTS


def _learned_preview(rows, pairs, weights=None, **options):
    state = {
        "collectTaste": True,
        "tasteRole": "lead",
        "tasteLog": [
            {"seq": n, "choice": "preferred", "role": "lead", **item}
            for n, item in enumerate(pairs)
        ],
    }
    view = {"rows": rows, "groups": [{"kind": "burst", "indices": [0, 1]}]}
    request = {"scope": "project", "weights": weights or taste.DEFAULTS, "learn": True, **options}
    return taste.preview(state, view, request, list(range(len(rows))))


def test_learning_compares_to_adjusted_rules_and_never_leaks_manual_decisions():
    rows, pairs = samples()
    rows[-2]["manual"] = "keep"
    rows[0]["manual"] = "keep"
    candidate = _learned_preview(rows, pairs)
    assert candidate["learn"] and candidate["model"]["validation"] == {
        "baseWins": 0,
        "candidateWins": 3,
        "checked": 3,
        "regressions": 0,
    }
    assert candidate["groups"][0]["ranked"] == [0, 1]
    unchanged = _learned_preview(rows, pairs, taste.DEFAULTS | {"frontal": 1})
    assert not unchanged["learn"] and unchanged["model"]["reason"] == "noGain"
    assert unchanged["model"]["validation"]["baseWins"] == 3
    assert unchanged["model"]["weights"] == taste.DEFAULTS
    # Even a net gain from 1 to 2 must not hide the loss of one previously correct pick.
    pairs[-1]["winner"] = len(rows) - 2
    lost = _learned_preview(rows, pairs)
    assert not lost["learn"] and lost["model"]["reason"] == "regression"
    assert lost["model"]["validation"] == {
        "baseWins": 1,
        "candidateWins": 2,
        "checked": 3,
        "regressions": 1,
    }
    assert lost["model"]["weights"] == taste.DEFAULTS
    pairs[-2]["winner"] = len(rows) - 4
    assert _learned_preview(rows, pairs)["model"]["reason"] == "drift"


def test_learning_needs_unseen_frames_and_scored_independent_recent_trials():
    rows, pairs = samples()
    rows[-1].pop("score")
    result = _learned_preview(rows, pairs)
    assert result["model"]["reason"] == "unscored" and not result["learn"]
    shared = [{"indices": [0, i], "winner": i} for i in range(1, len(rows), 2)]
    assert _learned_preview(rows, shared)["model"]["reason"] == "overlap"
    # An extra event sharing one of the last three trials must not substitute for a fifth training pair.
    missing = pairs[:4] + [{"indices": [0, 11], "winner": 11}] + pairs[5:8]
    assert _learned_preview(rows, missing)["model"]["reason"] == "overlap"
    multi = pairs[:5] + [{"indices": [10, 12, 14, 15], "winner": 15}]
    assert _learned_preview(rows, multi)["model"]["reason"] == "overlap"


def test_no_learning_on_manual_preview_or_pause_and_no_repeat_for_multiway(monkeypatch):
    rows, pairs = samples()

    def forbidden(*args, **kwargs):
        pytest.fail("Training must be opt-in.")

    monkeypatch.setattr(taste, "learn", forbidden)
    result = _learned_preview(rows, [{"indices": [2, 1, 0], "winner": 2}], learn=False)
    assert result["clarify"] == [] and not result["learn"]
    result = taste.preview(
        {"collectTaste": False},
        {"rows": rows},
        {"scope": "group", "weights": taste.DEFAULTS, "learn": True},
        [0, 1],
    )
    assert result["model"]["reason"] == "off" and not result["clarify"]


def test_clarifications_prioritize_first_choice_changes_then_small_gaps():
    rows, pairs = samples()
    for i, delta in enumerate([0.024, 0.063, 0.007, 0.017, 0.013]):
        rows[2 * i]["score"] += delta
        if i != 1:
            rows[2 * i]["metrics"] = rows[2 * i + 1]["metrics"]
    rows[5]["manual"] = "keep"
    view = {
        "rows": rows,
        "groups": [{"kind": "similar", "indices": item["indices"]} for item in pairs[:5]],
    }
    req = {"scope": "project", "weights": taste.DEFAULTS | {"frontal": 2}}
    result = taste.preview({"collectTaste": True}, view, req, list(range(len(rows))))
    assert result["clarify"] == [[3, 2], [8, 9], [6, 7]]


@pytest.mark.parametrize("interrupt", ["cancel", "forget", "undo", "template", "conflict"])
def test_preview_worker_does_not_block_edits_and_rejects_late_results(
    projects, monkeypatch, interrupt
):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    uid, other = projects
    studio.command(
        {"action": "setTaste", "id": uid, "revision": 0, "role": "lead", "enabled": True}
    )
    studio.command(
        {
            "action": "tasteTrial",
            "origin": "human",
            "id": uid,
            "revision": 1,
            "indices": [0, 1],
            "winner": 1,
            "value": "preferred",
        }
    )
    req = {
        "action": "tastePreview",
        "previewId": "c" * 32,
        "id": uid,
        "revision": 2,
        "indices": [0, 1],
        "scope": "personal",
        "weights": taste.DEFAULTS,
        "learn": True,
        "version": "",
    }
    started, release = Event(), Event()
    calculate = taste.preview

    def slow(*args, **kwargs):
        started.set()
        assert release.wait(6)
        return calculate(*args, **kwargs)

    monkeypatch.setattr(taste, "preview", slow)
    with ThreadPoolExecutor(max_workers=2) as pool:
        task = pool.submit(studio.command, req)
        try:
            assert started.wait(4)
            with pytest.raises(ValueError, match="已有预览"):
                studio.command(req)
            cancel = {"action": "tasteCancel", "id": uid, "previewId": req["previewId"]}
            assert studio.command(cancel | {"id": other}) == {"cancelled": False}
            if interrupt == "cancel":
                assert pool.submit(studio.command, cancel).result(timeout=2) == {"cancelled": True}
            elif interrupt == "forget":
                pool.submit(
                    studio.command,
                    {"action": "forgetTaste", "id": uid, "revision": 2, "confirm": True},
                ).result(timeout=2)
            elif interrupt == "undo":
                pool.submit(studio.command, {"action": "undo", "id": uid, "revision": 2}).result(
                    timeout=2
                )
            elif interrupt == "template":
                pool.submit(
                    studio.command,
                    req
                    | {
                        "action": "tasteRules",
                        "id": other,
                        "revision": 0,
                        "op": "save",
                        "confirmFuture": True,
                    },
                ).result(timeout=2)
                # The other project uses a different role. Its rule must be isolated.
                studio.command(req | {"action": "tasteRules", "op": "save", "confirmFuture": True})
            else:
                pool.submit(
                    studio.command,
                    {"action": "manual", "id": uid, "revision": 2, "indices": [3], "value": "keep"},
                ).result(timeout=2)
        finally:
            release.set()
        with pytest.raises(ValueError, match="已取消|其他窗口"):
            task.result(timeout=3)
    assert studio.command(cancel) == {"cancelled": False}
    assert (studio._project(uid), req["previewId"]) not in studio._PREVIEWS
    if interrupt == "forget":
        state = studio._load(studio._project(uid) / "state.json")
        assert not any(k.startswith("taste") for k in state)
        assert all("_taste" not in item for item in state["history"])
    if interrupt == "undo":
        assert studio.command(req | {"revision": 3, "action": "tastePrior"})["comparisons"] == []


def test_unclaimed_session_has_one_winner_even_with_two_concurrent_tabs(projects, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    uid = projects[0]
    studio.command(
        {"action": "setTaste", "id": uid, "revision": 0, "role": "lead", "enabled": True}
    )
    req = {
        "action": "tasteAsked",
        "id": uid,
        "revision": 1,
        "indices": [0, 1],
        "scope": "group",
        "weights": taste.DEFAULTS,
        "pairs": [[0, 1]],
    }
    gate = Barrier(2, timeout=4)

    def simultaneous(*args):
        gate.wait()
        return {"rows": samples(2)[0]}

    monkeypatch.setattr(studio, "_view", simultaneous)
    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks = [pool.submit(studio.command, req) for _ in range(2)]
        assert sum(t.exception() is None for t in tasks) == 1
        assert any(
            isinstance(t.exception(), ValueError) and "已经询问" in str(t.exception())
            for t in tasks
        )
    assert not studio._PREVIEWS


def test_invalid_preview_ids_and_errors_leave_no_workers(projects, monkeypatch):
    uid = projects[0]
    for token in ["", 0, "../", "f" * 33]:
        with pytest.raises(ValueError, match="编号"):
            studio.command({"action": "tasteCancel", "id": uid, "previewId": token})
    with pytest.raises(ValueError, match="四项"):
        studio.command(
            {
                "action": "tastePreview",
                "id": uid,
                "revision": 0,
                "scope": "group",
                "indices": [0, 1],
                "weights": {},
            }
        )
    assert not studio._PREVIEWS and studio._PREVIEW_CHECK.get() is None


def test_duplicate_burst_and_non_preference_judgments_never_prompt_again():
    rows, _ = samples(4)
    view = {
        "rows": rows,
        "groups": [
            {"kind": "duplicate", "indices": [0, 1]},
            {"kind": "burst", "indices": [0, 1]},
            {"kind": "similar", "indices": [2, 3]},
            {"kind": "burst", "indices": [4, 5]},
        ],
    }
    state = {
        "collectTaste": True,
        "tasteRole": "client",
        "tasteLog": [
            {"seq": 1, "role": "client", "action": "pair", "indices": [3, 2], "choice": "different"}
        ],
    }
    result = taste.preview(
        state, view, {"scope": "project", "weights": taste.DEFAULTS}, list(range(8))
    )
    assert result["clarify"] == [[4, 5]]
    assert result["model"]["n"] == 0


def test_forget_then_rebuild_is_project_local_and_reproducible(projects, monkeypatch):
    uid, other = projects
    p = studio._project(uid)

    def act(action, **fields):
        return studio.command(
            {
                "action": action,
                "id": uid,
                "revision": studio._load(p / "state.json")["revision"],
                **fields,
            }
        )

    # Five frames suffice for an isolated project template and a single active trial.
    rows, _ = samples(3)
    monkeypatch.setattr(studio, "_view", lambda *args: {"rows": rows})
    data = {"weights": taste.DEFAULTS | {"detail": 1}, "indices": [0, 1], "scope": "group"}
    act("setTaste", enabled=True, role="photographer")
    act("tasteRules", op="save", version="", **data)
    act("tasteRules", op="save", version="", confirmFuture=True, **(data | {"scope": "personal"}))
    prior = (p.parent / "taste-rules.json").read_bytes()
    trial = {"indices": [0, 1], "value": "preferred", "winner": 1, "origin": "human"}
    act("tasteTrial", **trial)
    old = act("tastePreview", learn=True, **data)
    assert old["model"]["n"] == 1
    act("forgetTaste", confirm=True)
    assert not act("tasteRules", op="read", **data)["version"]
    assert (p.parent / "taste-rules.json").read_bytes() == prior
    other_rule = studio.command(
        {
            "id": other,
            "revision": 0,
            "action": "tasteRules",
            "op": "read",
            **data,
            "scope": "personal",
        }
    )
    assert other_rule["weights"] == data["weights"]
    act("setTaste", enabled=True, role="photographer")
    assert act("tastePreview", learn=True, **data)["model"]["n"] == 0
    act("tasteTrial", **trial)
    snapshot = {f.name: f.read_bytes() for f in p.iterdir() if f.is_file()}
    assert act("tastePreview", learn=True, **data) == old
    assert snapshot == {f.name: f.read_bytes() for f in p.iterdir() if f.is_file()}


def _holdout_copy():
    rows, pairs = samples()
    return {
        "schema": "pixcull.holdout.v1",
        "sessions": [
            {
                "shoot": f"trip_{i}",
                "photographer": f"anonymous_{i // 2}",
                "genre": "portrait" if i < 5 else "macro",
                "source": "synthetic",
                "disputed": i == 4,
                "status": "pending" if i == 5 else "complete",
                "consent": True,
                "assets": [f"{100 * i + j:064x}" for j in range(len(rows))],
                "limit": 1,
                "keep": [1],
                "critical": [1],
                "comparisons": pairs,
                "rows": [{"baseline": r["score"], "metrics": r["metrics"]} for r in rows],
            }
            for i in range(6)
        ],
    }


def test_holdout_copy_never_reads_active_labels_or_reuses_prior_metrics(projects, monkeypatch):
    snap = _holdout_copy()
    path = studio._project(projects[0])
    original = (path / "state.json").read_bytes()
    load = studio._load
    def only_state(file):
        assert file.name == "state.json"
        return load(file)
    monkeypatch.setattr(studio, "_load", only_state)
    def run(omit, revision=0):
        return studio.command({
            "action": "tasteHoldout", "id": projects[0], "revision": revision,
            "omit": omit, "snapshot": json.dumps(snap),
        })

    full = run([])
    assert full["reasons"] == {"disputed": 1, "unfinished": 1}
    assert len(full["genres"]) == 5 and full["sources"] == {"synthetic": 4}
    assert full["genres"]["portrait"]["photographer"]["tested"] == 4
    assert not any(v in json.dumps(full) for v in ("trip_", "anonymous_", "assets", "people"))
    excluded = run(["trip_0", "trip_1"])
    assert excluded["excluded"]["withdrawn"] == 2
    assert excluded["genres"]["portrait"]["photographer"]["status"] == "insufficient"
    assert excluded["genres"]["portrait"]["shoot"]["status"] == "inspect"
    assert run([]) == full
    assert (path / "state.json").read_bytes() == original
    with pytest.raises(ValueError, match="排除编号"):
        run(["absent"])
    with pytest.raises(ValueError, match="其他窗口"):
        run([], revision=1)
    assert not studio._PREVIEWS


def test_holdout_caches_exact_training_membership_only(monkeypatch):
    docs = _holdout_copy()["sessions"][:4]
    calls = []
    fit = taste.learn
    def count(rows, *args, **kwargs):
        calls.append(len(rows))
        return fit(rows, *args, **kwargs)
    for doc in docs:
        doc["rows"] = [dict(r, score=r["baseline"]) for r in doc["rows"]]
    monkeypatch.setattr(taste, "learn", count)
    taste.evaluate(docs, "photographer")
    assert calls == [48, 48]
    docs[0]["assets"][0] = docs[2]["assets"][0]
    calls.clear()
    result = taste.evaluate(docs, "photographer")
    assert calls == [24, 48, 24, 48]
    assert [r["evidence"] for r in result] == [12, 24, 12, 24]


def test_holdout_fails_closed_on_malformed_withdrawals_and_stops_on_pressure(projects, monkeypatch):
    from pixcull.studio_holdout import inspect_copy

    snap = _holdout_copy()
    for raw in [
        json.dumps(snap | {"withdrawn": "trip_1"}),
        json.dumps(snap | {"withdrawn": [True]}),
        json.dumps(snap).replace('"consent": true', '"consent": false, "consent": true'),
        json.dumps(snap).replace('"detail": 5', '"detail": NaN'),
        '{"schema":1}',
    ]:
        with pytest.raises(ValueError):
            inspect_copy(raw, [], lambda: None)
    monkeypatch.setattr(studio.budget, "suspend_analysis", lambda _: True)
    with pytest.raises(ValueError, match="系统持续繁忙"):
        studio.command({
            "action": "tasteHoldout", "id": projects[0], "revision": 0,
            "snapshot": json.dumps(snap) + " " * 65536,
        })
    assert not studio._PREVIEWS



def test_timeline_explains_current_feedback_across_overrides_and_roles():
    from pixcull import studio_preference as pref

    def event(seq, choice, indices, **extra):
        return {"seq": seq, "choice": choice, "indices": indices, "role": "photographer", **extra}

    history = [
        event(1, "keep", [0, 1, 2, 3]),
        event(2, "cull", [0]),
        event(3, "keep", [1], role="client"),
        event(4, "preferred", [0, 2], winner=0, action="pair"),
        event(5, "cull", [1], origin="model"),
        event(6, "cull", [2]),
        {"seq": 7, "undo": 6},
        event(8, "cull", [1], intent="technical"),
        event(9, "different", [1, 3], action="pair"),
        event(10, "maybe", [0, 3]),
    ]
    state = {"tasteLog": history, "revision": 10, "id": "demo"}
    saved = json.dumps(state)
    pages = [pref.review(state, {"role": "photographer", "page": n}) for n in range(2)]
    result = {item["seq"]: (item["effect"], item["current"]) for p in pages for item in p["items"]}
    assert result == {
        1: ("partial", 2),
        2: ("superseded", 0),
        4: ("comparison", 0),
        6: ("undone", 0),
        8: ("technical", 0),
        9: ("different", 0),
        10: ("cleared", 0),
    }
    assert all((p["keep"], p["cull"], p["comparisons"], p["undone"]) == (2, 0, 1, 1) for p in pages)
    assert pref.review(state, {"role": "client"})["items"][0]["effect"] == "active"
    assert json.dumps(state) == saved
    assert pref.replay(json.loads(saved)["tasteLog"]) == pref.report(state)["roles"]
    state["tasteLog"].append({"seq": 11, "undo": 10})
    report = pref.review(state, {"role": "photographer", "page": 1})
    assert report["cull"] == 1 and report["items"][-1]["current"] == 3


@pytest.mark.parametrize("override", [
    {"origin": "model"}, {"choice": "different"}, {"undone": True},
    {"role": "client"}, {"intent": "technical"}, {"consent": False},
    {"disputed": True}, {"status": "withdrawn"}, {"source": "automatic"},
])
def test_holdout_isolates_nonfinal_comparisons_before_training(override):
    from copy import deepcopy

    from pixcull.studio_holdout import audit

    snap = deepcopy(_holdout_copy())
    doc = snap["sessions"][0]
    doc["comparisons"] = [dict(c, **override) for c in doc["comparisons"]]
    report = audit(snap)
    assert report["excluded"]["notCleared"] == 3
    assert report["reasons"]["comparison"] == 1
    result = report["genres"]["portrait"]
    assert result["sessions"] == 3 and len(result["shoot"]["folds"]) == 3
    assert "trip_" not in json.dumps(report)
    doc["comparisons"] = [dict(c, role="photographer", origin="human", choice="preferred")
                          for c in _holdout_copy()["sessions"][0]["comparisons"]]
    assert audit(snap)["genres"]["portrait"]["sessions"] == 4



def test_shared_writer_rejects_cross_project_loss_and_recovers_after_exit(projects, tmp_path):
    import subprocess
    import sys
    import time

    base = studio._base()
    data = {"action": "tasteRules", "revision": 0, "op": "save", "scope": "team",
            "confirmFuture": True, "indices": [1, 2], "version": "", "weights": taste.DEFAULTS}
    held = data | {"id": projects[0], "context": "外景"}
    second = data | {"id": projects[1], "context": "室内"}
    ready = tmp_path / "ready"
    child = r"""
import sys, json, time
from pathlib import Path
from pixcull import studio
studio._base = lambda: Path(sys.argv[1])
write = studio._write
def pause(path, data):
    if path.name == 'taste-rules.json':
        Path(sys.argv[2]).touch()
        time.sleep(40)
    write(path, data)
studio._write = pause
studio.command(json.loads(sys.argv[3]))
"""
    proc = subprocess.Popen([sys.executable, "-c", child, str(base), str(ready), json.dumps(held)])
    try:
        deadline = time.monotonic() + 20
        while not ready.exists() and proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.04)
        assert ready.exists()
        # Reads remain available and a project-only save never waits on the shared book.
        assert studio.command(second | {"op": "list"})["names"] == []
        assert studio.command(second | {"scope": "project"})["version"]
        with pytest.raises(ValueError, match="共享偏好"):
            studio.command(second)
    finally:
        proc.terminate()
        proc.wait(timeout=10)
    assert studio.command(second)["version"] and studio.command(held)["version"]
    assert set(studio.command(second | {"op": "list"})["names"]) == {"外景", "室内"}
    with pytest.raises(ValueError, match="变更"):
        studio.command(second)



def test_role_decisions_reopen_and_replay_in_fresh_interpreter(projects):
    import subprocess
    import sys

    uid = projects[0]

    def act(action, **fields):
        revision = studio.command({"id": uid, "action": "open"})["revision"]
        return studio.command({"id": uid, "action": action, "revision": revision, **fields})

    expected = {}
    for n, role in enumerate(("photographer", "lead", "client", "delivery")):
        act("setTaste", enabled=True, role=role)
        act("manual", indices=[4], value="cull", origin="model")
        act("manual", indices=[n], value="keep", origin="human")
        act("manual", indices=[4], value="cull", origin="human")
        act("undo")
        act("tasteTrial", indices=[n, 4], value="preferred", winner=n, origin="human")
        expected[role] = {"decisions": {str(n): "keep"}, "winners": [n]}
    snapshot = act("tasteReport")
    assert len(snapshot["events"]) == 16
    result = subprocess.run(
        [sys.executable, "-c", (
            "import json,sys;from pixcull.studio_preference import replay;"
            "print(json.dumps(replay(json.load(sys.stdin))))"
        )],
        input=json.dumps(snapshot["events"]), capture_output=True, text=True, check=True, timeout=30,
    )
    roles = json.loads(result.stdout)
    assert roles == snapshot["roles"]
    assert {
        k: {"decisions": v["decisions"], "winners": [c["winner"] for c in v["comparisons"]]}
        for k, v in roles.items()
    } == expected
    before = act("open")["rows"]
    act("forgetTaste", confirm=True)
    assert not act("tasteReport")["events"] and act("open")["rows"] == before


def test_copy_identity_keeps_training_and_recent_validation_independent():
    rows, pairs = samples(8)
    state = {
        "collectTaste": True,
        "tasteRole": "lead",
        "tasteLog": [
            {"seq": n, "choice": "preferred", "role": "lead", **item}
            for n, item in enumerate(pairs)
        ],
    }
    req = {"scope": "project", "weights": taste.DEFAULTS, "learn": True}

    def score(groups):
        view = {"rows": rows, "groups": groups}
        return taste.preview(state, view, req, list(range(16)))["model"]

    assert score([])["reason"] == "candidate"
    # Both orders of the duplicate group must reserve the entire photo identity.
    for group in ([0, 12], [12, 0]):
        model = score([{"kind": "duplicate", "indices": group}])
        assert model["reason"] == "overlap" and model["weights"] == taste.DEFAULTS
    rows[0]["metrics"]["signature"] = {"digest": "aa" * 32}
    rows[12]["signature"] = {"digest": "aa" * 32}
    # Splitting a stack in the UI does not make it an independent test image.
    assert score([])["reason"] == "overlap"
    rows[13]["signature"] = {"digest": "bb" * 32}
    rows[1]["signature"] = {"digest": "bb" * 32}
    assert score([])["n"] == 7 and score([])["reason"] == "insufficient"
    assert len(state["tasteLog"]) == 8


def test_same_copy_cannot_vote_for_itself_or_leak_into_clarification():
    rows, pairs = samples(8)
    rows[1]["signature"] = rows[0]["signature"] = {"digest": "ab" * 32}
    # The same file can have different manually selected subjects, hence different features.
    result = _learned_preview(rows, pairs)
    assert result["model"]["n"] == 7 and not result["learn"]
    assert not result["clarify"]
    view = {"rows": rows, "groups": [{"kind": "burst", "indices": [0, 1]}]}
    empty = taste.preview(
        {"collectTaste": True}, view, {"scope": "project", "weights": taste.DEFAULTS}, [0, 1]
    )
    assert empty["clarify"] == []


def test_split_stack_keeps_duplicate_out_of_preview_without_exposing_digest(tmp_path, monkeypatch):
    from pixcull import review

    monkeypatch.setattr(studio, "_base", lambda: tmp_path / "workspace")
    folder = tmp_path / "cards"
    folder.mkdir()
    rows, pairs = samples(8)
    for i in range(16):
        Image.new("RGB", (90, 70), (18 * i, 60, 80)).save(folder / f"{i:02}.jpg")
    (folder / "12.jpg").write_bytes((folder / "00.jpg").read_bytes())
    token = review.digest(folder / "00.jpg")
    uid = studio.create("personal", folder)
    revision = 0

    def call(action, **kw):
        nonlocal revision
        result = studio.command({"id": uid, "revision": revision, "action": action, **kw})
        revision = result.get("revision", revision)
        assert token not in json.dumps(result)
        return result

    call("setTaste", enabled=True, role="lead")
    for event in pairs:
        call("tasteTrial", origin="human", value="preferred", **event)
    grouped = call("organize", level=1)
    assert any(g["kind"] == "duplicate" for g in grouped["groups"])
    separate = call("split", indices=[12])
    assert not any(g["kind"] == "duplicate" for g in separate["groups"])
    # Replace only the score signal, keep the actual project, groups and cache.
    measure = studio._rows

    def controlled(*args, **kw):
        result = measure(*args, **kw)
        for row, measured in zip(result, rows, strict=True):
            row.update(measured)
        return result

    monkeypatch.setattr(studio, "_rows", controlled)
    args = {"scope": "project", "weights": taste.DEFAULTS, "learn": True, "indices": list(range(16))}
    before = call("tastePreview", **args)
    assert not before["learn"] and before["model"]["reason"] == "overlap"
    call("undo")
    assert call("tastePreview", **args)["model"] == before["model"]


@pytest.mark.parametrize("baseline", [None, taste.DEFAULTS])
def test_single_large_trial_never_substitutes_for_independent_choices(baseline):
    rows, pairs = samples()
    allowed = set(range(len(rows)))

    def evaluate(log):
        return taste.learn(rows, log, allowed, baseline=baseline)

    one = {"winner": 1, "indices": [1, *range(0, 20, 2)]}
    result = evaluate([one])
    assert result["n"] == 10 and result["independent"] == 1
    assert result["reason"] == "overlap" and result["weights"] == taste.DEFAULTS
    many = {"winner": 1, "indices": [1, 0, 2, 4, 6, 8]}
    result = evaluate([many, *pairs[6:9]])
    assert result["reason"] == "overlap" and result["independent"] == 4
    result = evaluate([many, *pairs[5:]])
    assert result["reason"] == "candidate" and result["independent"] == 8
    assert result["weights"] == evaluate(pairs[:8])["weights"]
    # The first five trials reuse one losing photo. They are one independent group.
    shared = [{"indices": [0, 2 * i + 1], "winner": 2 * i + 1} for i in range(5)]
    result = evaluate(shared + pairs[5:8])
    assert result["reason"] == "overlap" and result["independent"] == 4


def test_aggregate_gain_must_not_hide_one_regressed_holdout_shoot():
    from pixcull.studio_holdout import audit

    snap = _holdout_copy()
    snap["sessions"][0].update(keep=[0], critical=[])
    for key in ("photographer", "shoot"):
        section = audit(snap)["genres"]["portrait"][key]
        assert section["base_f1"] < section["candidate_f1"]
        assert section["base_winRate"] < section["candidate_winRate"]
        assert section["newCriticalMisses"] == 0 and section["regressed"] == 1
        assert section["status"] == "keepBaseline"
        assert all(f["independent"] == f["evidence"] >= 8 for f in section["folds"])
    snap["withdrawn"] = ["trip_0"]
    section = audit(snap)["genres"]["portrait"]["shoot"]
    assert section["status"] == "inspect" and section["regressed"] == 0
