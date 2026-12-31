import pytest
from PIL import Image

from pixcull import studio, studio_steps


def test_mixed_language_binding_units_negation():
    order = [4, 0, 1]
    steps = studio_steps._parse("保留第2张；brighten it by 0.5 EV；書き出さない", order, 4)
    assert steps[0]["i"] == steps[1]["i"] == 0
    assert steps[1]["value"] == 0.5 and steps[2]["field"] == "guard"
    jp = studio_steps._parse("keep photo 1;その写真を0.2段暗くして", order, 1)
    assert jp[1]["value"] == -0.2
    for prompt in (
        "保留第2张;brighten it by 1",
        "keep it; これを明るく",
        "不要保留第2张;保留第1张",
        "保留第3张;它调亮1.5万元",
        "保留第4张;保留第1张",
        "保留第1张;不要导出并删除",
        "保留第1张;它调亮0.5档;它调暗1档",
        "keep this photo; do not brighten it by 1 ev",
    ):
        with pytest.raises(ValueError):
            studio_steps._parse(prompt, order, 4)


def test_selective_undo_preserves_other_work_and_cannot_overwrite_later_change(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(studio, "_base", lambda: tmp_path.resolve() / "studio")
    folder = tmp_path.resolve() / "photos"
    folder.mkdir()
    for i in range(3):
        Image.new("RGB", (24, 24)).save(folder / f"{i}.jpg")
    uid = studio.create("personal", folder)

    def act(action, **kw):
        view = studio.command({"action": "open", "id": uid})
        return studio.command(
            {
                "action": action,
                "id": uid,
                "revision": view["revision"],
                "itemOrder": view["itemOrder"],
                "owner": "a" * 32,
                "confirm": True,
            }
            | kw
        )

    data = {
        "active": 0,
        "visible": [0, 1, 2],
        "origin": "localVoice",
        "prompt": "保留第2张；brighten it by 0.5 EV；不要导出",
    }
    check = act("stepsPreview", **data)
    apply = data | {"stamp": check["stamp"], "accept": [0, 1]}
    for mod in (
        {"visible": [2, 1, 0]},
        {"accept": [0, 2]},
        {"confirm": False},
        {"owner": "b" * 32},
    ):
        with pytest.raises(ValueError):
            act("stepsApply", **(apply | mod))
    view = act("stepsApply", **apply)
    assert view["rows"][1]["manual"] == "keep" and view["rows"][1]["recipe"]["exposure"] == 0.5
    assert not act("stepsHistory", owner="b" * 32)["entries"]
    row = act("stepsHistory")["entries"][0]
    assert row["origin"] == "localVoice" and "prompt" not in row
    with pytest.raises(ValueError):
        act("stepsUndo", receipt=row["id"], owner="b" * 32)
    act("manual", indices=[0], value="maybe")
    act("edit", indices=[1], value={"contrast": 10, "exposure": 0.5})
    view = act("stepsUndo", receipt=row["id"])
    assert view["rows"][0]["manual"] == "maybe" and not view["rows"][1]["manual"]
    assert view["rows"][1]["recipe"] == {"contrast": 10}
    with pytest.raises(ValueError):
        act("stepsUndo", receipt=row["id"])
    check = act("stepsPreview", **data)
    act("stepsApply", **(apply | {"stamp": check["stamp"]}))
    row = act("stepsHistory")["entries"][0]
    act("manual", indices=[1], value="cull")
    with pytest.raises(ValueError, match="后续修改"):
        act("stepsUndo", receipt=row["id"])
    assert act("open")["rows"][1]["recipe"]["exposure"] == 0.5


@pytest.fixture
def step_session(tmp_path, monkeypatch):
    monkeypatch.setattr(studio, "_base", lambda: tmp_path.resolve() / "studio")
    folder = tmp_path.resolve() / "frames"
    folder.mkdir()
    for i in range(3):
        Image.new("RGB", (24, 24)).save(folder / f"{i}.jpg")
    uid = studio.create("personal", folder)

    def act(action, window="a", **extra):
        view = studio.command({"action": "open", "id": uid})
        return studio.command(
            {
                "action": action,
                "id": uid,
                "revision": view["revision"],
                "itemOrder": view["itemOrder"],
                "owner": window * 32,
                "confirm": True,
            }
            | extra
        )

    def apply(prompt, window="a"):
        data = {
            "prompt": prompt,
            "origin": "localVoice" if window == "a" else "keyboard",
            "active": 0,
            "visible": [0, 1, 2],
        }
        check = act("stepsPreview", window, **data)
        act(
            "stepsApply",
            window,
            **data,
            stamp=check["stamp"],
            accept=[k for k, s in enumerate(check["steps"]) if s["field"] != "guard"],
        )
        return act("stepsHistory", window)["entries"][0]["id"]

    return act, apply


def test_keyboard_roundtrip_is_a_later_decision(step_session):
    act, apply = step_session
    rid = apply("保留第2张；brighten it by 0.5 EV")
    for choice in ["cull", "keep"]:
        act("manual", "b", indices=[1], value=choice)
    with pytest.raises(ValueError, match="后续修改"):
        act("stepsUndo", receipt=rid)
    blocked = act("stepsHistory")["entries"][0]["blocked"]
    assert blocked == {"i": 1, "field": "manual", "revision": 2, "origin": "manual"}
    assert act("open")["rows"][1]["recipe"] == {"exposure": 0.5}
    act("undo", "b")
    act("undo", "b")
    assert "blocked" not in act("stepsHistory")["entries"][0]
    assert not act("stepsUndo", receipt=rid)["rows"][1]["manual"]


def test_compound_undo_other_window_and_stack_order(step_session):
    act, apply = step_session
    a = apply("keep photo 2; do not export")
    with pytest.raises(ValueError, match="窗口"):
        act("undo", "b")
    b = apply("maybe photo 2; do not export", "b")
    c = apply("keep photo 2; do not export", "b")
    with pytest.raises(ValueError, match="后续修改"):
        act("stepsUndo", receipt=a)
    assert act("stepsHistory")["entries"][0]["blocked"] == {
        "i": 1,
        "field": "manual",
        "revision": 3,
        "origin": "keyboard",
    }
    act("stepsUndo", "b", receipt=c)
    act("stepsUndo", "b", receipt=b)
    act("stepsUndo", receipt=a)
    with pytest.raises(ValueError, match="窗口"):
        act("undo", "b")
    assert act("undo")["rows"][1]["manual"] == "keep"


def test_repeated_exposure_and_unrelated_edits(step_session):
    act, apply = step_session
    rid = apply("keep photo 2; brighten it by 0.5 EV")
    for amount in [0.7, 0.5]:
        act("edit", "b", indices=[1], value={"exposure": amount})
    with pytest.raises(ValueError, match="后续修改"):
        act("stepsUndo", receipt=rid)
    act("undo", "b")
    act("undo", "b")
    apply("brighten photo 2 by 0.3 ev; do not export", "b")
    with pytest.raises(ValueError, match="后续修改"):
        act("stepsUndo", receipt=rid)
    act("undo", "b")
    assert not act("stepsUndo", receipt=rid)["rows"][1]["recipe"]


def test_compound_numerals_protected_subject_and_fractional_ev():
    order = list(reversed(range(12)))
    steps = studio_steps._parse(
        "不要修改第十二张；保留第二张，然后把它调亮半档；次に三枚目を２／３段暗くして；do not export",
        order,
        0,
    )
    assert [s["i"] for s in steps[:-1]] == [0, 10, 10, 9]
    assert steps[0]["field"] == "guard" and steps[1]["position"] == 2
    assert steps[2]["value"] == 0.5 and steps[3]["value"] == pytest.approx(-2 / 3)
    other = studio_steps._parse(
        "keep the first photo, then brighten it by ⅓ stop; leave photo 3 unchanged", order, 0
    )
    assert other[1]["value"] == pytest.approx(1 / 3)
    assert other[2]["field"] == "guard"
    assert studio_steps._parse("keep the 12th photo; それを半段明るく", order, 2)[1]["i"] == 0


@pytest.mark.parametrize(
    "phrase",
    [
        "不要修改第2张; 保留第二张",
        "keep photo 1; leave it unchanged",
        "二枚目を残す;その写真を変更しない",
        "keep the 2th photo; do not export",
        "keep photo 1; brighten it by 1 0 EV",
        "保留第二张；它调暗1/0档",
        "keep photo 2; brighten it by 2/3",
        "keep photo 2; then don't brighten it by 1 stop",
        "keep photo 1; brighten it by 1 stop EV",
        "保留第一张；不要修改第零张",
        "keep photo 1; @を残す",
        "keep photo 2; brighten it by 0 ev",
    ],
)
def test_conflicting_and_ambiguous_commands_reject_all(phrase):
    with pytest.raises(ValueError):
        studio_steps._parse(phrase, [2, 1, 0], 1)


def test_dark_calibration_frame_rejected_even_for_keep(step_session):
    act, _ = step_session
    place = studio._project(act("open")["id"])
    state = studio._load(place / "state.json")
    state["night"] = {"1": {"role": "dark"}}
    studio._save(place, state)
    with pytest.raises(ValueError, match="暗场"):
        act(
            "stepsPreview",
            active=0,
            visible=[0, 1, 2],
            origin="keyboard",
            prompt="保留第2张;不要导出",
        )


def test_two_windows_racing_same_frame_commit_once(step_session):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    act, _ = step_session
    plan = {
        "origin": "localVoice",
        "prompt": "保留第二张；把它调亮半档",
        "active": 0,
        "visible": [0, 1, 2],
    }
    preview = act("stepsPreview", **plan)
    gate = Barrier(2)

    def write(voice):
        gate.wait(timeout=10)
        try:
            if voice:
                act("stepsApply", revision=0, stamp=preview["stamp"], accept=[0, 1], **plan)
            else:
                act("manual", "b", revision=0, indices=[1], value="cull")
        except ValueError as e:
            assert "其他窗口" in str(e)
            return False
        return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        winners = list(pool.map(write, [True, False]))
    assert sum(winners) == 1
    view = act("open")
    assert view["revision"] == 1
    row = view["rows"][1]
    assert bool(act("stepsHistory")["entries"]) == winners[0]
    assert (row["manual"], row["recipe"].get("exposure")) == (
        ("keep", 0.5) if winners[0] else ("cull", None)
    )


def test_non_speech_requests_refuse_audio_before_routing(monkeypatch):
    from pixcull import studio_assistant

    monkeypatch.setattr(studio_assistant, "translate", lambda *args: pytest.fail("model request"))
    for action in ("translate", "modelPreview", "probe", "voiceCancel"):
        for key in ("pcm", "audio"):
            with pytest.raises(ValueError, match="本机识别"):
                studio.command({"action": action, key: "AA=="})


def test_no_full_log_in_manual_history_and_noop_decision_protected(step_session):
    act, apply = step_session
    rid = apply("保留第二张；把它调亮半档")
    view = act("manual", "b", indices=[1], value="keep")
    frame = studio._load(studio._project(view["id"]) / "state.json")["history"][-1]
    assert set(frame) == {"_manualBefore", "_stepRevision"}
    with pytest.raises(ValueError, match="后续修改"):
        act("stepsUndo", receipt=rid)


def test_single_copy_multiple_steps_and_undo_preserve_other_edits(step_session):
    act, apply = step_session
    act("edit", indices=[0], value={"contrast": 5})
    rid = apply(
        "keep photo 1;darken it by 0.5 ev;二枚目を残す;それを半段明るく;第三张待定;它调亮1/3档"
    )
    rows = act("open")["rows"]
    assert [r["recipe"]["exposure"] for r in rows] == [-0.5, 0.5, 0.33]
    assert rows[0]["recipe"]["contrast"] == 5
    restored = act("stepsUndo", receipt=rid)["rows"]
    assert [r["recipe"] for r in restored] == [{"contrast": 5}, {}, {}]
    assert all(not r["manual"] for r in restored)
