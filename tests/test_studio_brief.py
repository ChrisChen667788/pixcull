"""A commission may never lose its only required shot just because its score is low."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from PIL import Image

from pixcull import studio
from pixcull import studio_brief as brief


def seven():
    return {
        "id": "event",
        "revision": 0,
        "rows": [{"name": f"photo {i}", "score": i / 10} for i in range(7)],
    }


def spec():
    return {"text": "敬茶 1张\n合影 1张", "limit": 6, "links": [[0], [1, 2]]}


def test_seven_choose_six_swap_and_locks():
    view = seven()
    plan = brief.plan(view, spec())
    assert plan["indices"] == [0, 2, 3, 4, 5, 6]
    assert plan["coverage"] == [[0], [2]]
    swapped = brief.plan(view, spec() | {"swap": [2, 1]})
    assert swapped["coverage"] == [[0], [1]] and swapped["token"] != plan["token"]
    with pytest.raises(ValueError, match="敬茶"):
        brief.plan(view, spec() | {"swap": [0, 1]})
    for row in view["rows"]:
        row["manual"] = "keep"
    with pytest.raises(ValueError, match="已锁定 7"):
        brief.plan(view, spec())


def test_cross_scene_recall_and_midnight_window():
    text = "23:50-00:10 新娘和父亲 2张\n禁发 后台\nexclude Guests"
    items = brief.parse(text)
    assert [r["forbidden"] for r in items] == [False, True, True]
    assert items[0]["minimum"] == 2
    rows = [
        {"name": "父亲.jpg", "label": "新娘", "score": 0, "scene": "general"},
        {
            "name": "night",
            "metrics": {"signature": {"at": datetime(2020, 1, 1, 0, 1, tzinfo=UTC).timestamp()}},
        },
        {"name": "empty"},
    ]
    hits = brief.recall(rows, items[0])
    assert hits == [
        {"i": 0, "text": ["新娘", "父亲"], "time": None, "allTerms": True},
        {"i": 1, "text": [], "time": True, "allTerms": False},
    ]
    for entry in ("不要花絮但要后台", "父母 3张 4张", "12:60-13:00 合影", "礼服 两张", "合照 0张"):
        assert brief.parse(entry)[0]["unclear"]


def test_overlapping_slots_and_timeout(monkeypatch):
    import scipy.optimize

    view = seven()
    with pytest.raises(ValueError, match="重叠"):
        brief.plan(view, spec() | {"links": [[0], [0]]})
    monkeypatch.setattr(scipy.optimize, "milp", lambda *a, **kw: SimpleNamespace(status=1))
    result = brief.plan(view, spec())
    assert not result["ready"] and "token" not in result


def test_confirm_export_revoke_and_undo(tmp_path, monkeypatch):
    monkeypatch.setattr(studio, "_base", lambda: tmp_path / "workspace")
    folder = tmp_path / "photos"
    folder.mkdir()
    for i in range(7):
        Image.new("RGB", (70, 80), (30 * i, 4, 5)).save(folder / f"{i}.jpg")
    uid = studio.create("commission", folder)

    def call(action, revision=0, **data):
        return studio.command({"action": action, "id": uid, "revision": revision, **data})

    req = spec() | {"text": "敬茶 1张\n合影 1张\n禁发 化妆间", "links": [[0], [1, 2], [6]]}
    plan = call("briefPlan", **req)
    assert plan["indices"] == list(range(6)) and not call("open")["brief"]
    with pytest.raises(ValueError, match="手动确认"):
        call("briefApply", token=plan["token"], **req)
    with pytest.raises(ValueError, match="已变化"):
        call("briefApply", token=plan["token"], confirm=True, **(req | {"limit": 5}))
    approved = call("briefApply", token=plan["token"], confirm=True, **req)
    assert approved["brief"]["revision"] == 1
    with pytest.raises(ValueError, match="禁发"):
        call("export", 1, indices=[6], kind="JPEG", side=64)
    assert len(call("export", 1, indices=plan["indices"], kind="JPEG", side=64)["mapping"]) == 6
    call("manual", 1, indices=[2], value="keep")
    with pytest.raises(ValueError, match="不一致"):
        call("export", 2, indices=plan["indices"], kind="JPEG", side=64)
    assert call("undo", 2)["brief"]["revision"] == 1
    assert call("undo", 3)["brief"] is None
    assert len(list(folder.iterdir())) == 7


def test_client_substitutions_and_homophones():
    from pixcull.studio_assistant import speech_text

    assert speech_text("挑十二章") == "挑十二张"
    assert speech_text("不是十二章是二十章") == "不是十二张是二十张"
    assert speech_text("看下一章") == "看下一张"
    assert speech_text("第十二章") == "第十二章"
    assert speech_text("把这张改成待定非") == "把这张改成待定非"
    plan = brief.plan(seven(), spec() | {"confirmed": [1], "cancelled": [6]})
    assert plan["indices"] == list(range(6))
    with pytest.raises(ValueError, match="同时"):
        brief.plan(seven(), spec() | {"confirmed": [1], "cancelled": [1]})
    with pytest.raises(ValueError, match="锁片"):
        brief.plan(seven(), spec() | {"confirmed": [1], "swap": [1, 2]})


def test_shot_matrix_constraints():
    from pixcull.studio_shots import preview

    text = "SKU,色号,规格,角度,渠道,状态,张数,说明\n001,01,S,正,商店,必拍,1,\n001,02,S,正,商店,必拍,1,\n001,02,S,背,商店,豁免,,未寄到\n001,02,S,侧,商店,禁发,,"
    records = preview({"text": text, "kind": "product"})["items"]
    assert records[1]["fields"][:2] == ["001", "02"]
    req = {"text": "\n".join(r["raw"] for r in records), "links": [[0], [1], [], [6]], "limit": 2}
    assert brief.plan(seven(), req)["indices"] == [0, 1]
    with pytest.raises(ValueError, match="重叠"):
        brief.plan(seven(), req | {"links": [[0], [0], [], [6]]})
    with pytest.raises(ValueError, match="第 6 行和第 2 行"):
        preview({"text": text + "\n" + text.splitlines()[1], "kind": "product"})
    with pytest.raises(ValueError, match="说明"):
        preview({"text": text.replace("未寄到", ""), "kind": "product"})


def test_space_header_mapping_and_portrait():
    from pixcull.studio_shots import preview

    req = {
        "text": "\ufeff层\t房间\t机位\t朝向\t时段\t用途\n01\t会议室\t01\t南\t白天\t档案\n02\t会议室\t01\t南\t白天\t档案",
        "kind": "space",
    }
    m = preview(req)["mapping"]
    assert not m["楼层"]
    items = preview(req | {"mapping": m | {"楼层": "层"}})["items"]
    assert items[0]["label"] != items[1]["label"]
    with pytest.raises(ValueError, match="重复"):
        preview(req | {"mapping": m | {"楼层": "房间"}})
    p = preview(
        {
            "text": '角色,服装,景别,组合,用途,状态\n"新郎,新娘",正装,全景,双人,个人,备选',
            "kind": "portrait",
        }
    )["items"][0]
    assert p["optional"] and p["fields"][0] == "新郎,新娘"


def test_agenda_records_exact_source_line_and_never_makes_travel_wishes_mandatory():
    original = "  - [ ] ０９：３０～１０：１５ 开场致辞 至少 ２张  "
    rules = brief.parse(
        "\ufeff\n" + original + "\n\n2. 10:30 嘉宾合影 1张\n• 想拍 日落\n4、请勿公开 后台"
    )
    assert [r["sourceLine"] for r in rules] == [2, 4, 5, 6]
    assert rules[0]["raw"] == original and rules[0]["label"] == "开场致辞"
    assert rules[0]["window"] == [570, 615] and rules[0]["minimum"] == 2
    assert not any(r["unclear"] for r in rules)
    assert rules[1]["window"] == [630, 630] and rules[1]["label"] == "嘉宾合影"
    assert rules[2]["optional"] and not rules[2]["minimum"] and rules[2]["state"] == "备选"
    assert rules[3]["forbidden"] and rules[3]["label"] == "后台"
    rows = [
        {"metrics": {"signature": {"at": datetime(2024, 3, 1, 10, i, tzinfo=UTC).timestamp()}}}
        for i in (29, 30, 31)
    ]
    assert [h["i"] for h in brief.recall(rows, rules[1])] == [1]


@pytest.mark.parametrize(
    "source,label",
    [
        ("不要交付 化妆间", "化妆间"),
        ("Please don’t publish backstage", "backstage"),
        ("Don't share: arrival", "arrival"),
        ("Do not post children", "children"),
        ("請勿上傳：胸牌", "胸牌"),
        ("ゲストの顔は公開禁止", "ゲストの顔"),
        ("スタッフの写真 掲載不可", "スタッフの写真"),
        ("儿童正脸 禁发", "儿童正脸"),
        ("严禁上传 全家福", "全家福"),
        ("嚴禁公開 幼兒", "幼兒"),
        ("顔写真は非公開", "顔写真"),
        ("- Do not publish backstage", "backstage"),
        ("禁止外发：嘉宾证件", "嘉宾证件"),
        ("[ ] 不得交付 胸牌", "胸牌"),
        ("• 会议室 白板 不要公开", "会议室 白板"),
    ],
)
def test_explicit_negative_never_becomes_an_inclusion(source, label):
    rule = brief.parse(source)[0]
    assert rule["label"] == label and rule["forbidden"] and not rule["unclear"]
    assert rule["minimum"] == 0


@pytest.mark.parametrize(
    "line",
    [
        "至多 2 张合影",
        "嘉宾合影 2–4张",
        "不要交付 后台 1 张",
        "不拍 低光",
        "未经同意的照片不要公开",
        "酒店 不少于五张",
        "不要漏拍 捧花",
        "不要漏掉 亲友",
        "不要漏新娘",
        "不要忘了拍新娘父母",
        "不要省略合照",
        "不要錯過 迎賓",
        "不要忽略 交换戒指",
        "受付の写真はSNS掲載なし",
        "控室の写真は非公開にしてください",
        "非公开 合照",
        "先禁止上传嘉宾证件",
        "Do not publish children and include the bride",
        "Do not post guests & deliver the venue",
        "Please keep the family portraits private",
        "Family photos for internal use only",
        "For private use only - guests",
        "Guest list is confidential",
        "Guests can't be posted",
        "Don't share backstage unless approved",
        "Do not post children, but include parents",
        "子どもの顔は公開しないでください",
        "請勿拍攝 休息區",
        "未经许可，不能发给客户",
        "No photos of minors without consent",
        "家属暂缓交付",
        "客户不希望公开侧脸",
        "不建议发布 未成年人",
        "仅限内部使用",
        "Please don’t skip the cake",
        "拍摄限 3 张",
        "10:00 - 28:10 主讲人",
        "10:00- 会议",
        "09:00 PM guests",
        "花絮 不得发布或外发",
        "no backstage",
        "嘉宾合影 2张 或者 3张",
        "开会 12:60",
        "会议 08:00-08:00",
        "禁发",
        "备选 敬茶 2 张",
        "2张至3张 夜景",
        "不允许公开证件",
        "禁止拍摄 证件",
        "必须 9:20 合影 不发群",
        "1.5 张证件照",
        "不要错过 敬茶",
        "嘉宾 不对外公开",
        "不准传播的内容",
    ],
)
def test_ambiguous_brief_has_inline_remedy_and_cannot_be_confirmed(line):
    rule = brief.parse(line)[0]
    assert rule["unclear"] and rule["issue"]
    with pytest.raises(ValueError, match="第 3 行"):
        brief.validate({"text": "合影\n\n" + line, "limit": 2, "links": [[0], [1]]}, 2)


def test_optional_lines_never_restrict_the_plan_and_editing_source_invalidates_token():
    req = {"text": "必交 敬茶 1张\n备选 街景\n禁止交付 胸牌", "links": [[0], [], [6]], "limit": 1}
    plan = brief.plan(seven(), req)
    assert plan["ready"] and plan["indices"] == [0] and plan["forbidden"] == [6]
    assert brief.plan(seven(), req | {"text": "\n" + req["text"]})["token"] != plan["token"]
    with pytest.raises(ValueError, match="第 2 行"):
        brief.parse("敬茶\n" + ("a" * 241))
    with pytest.raises(ValueError, match="纯文本"):
        brief.parse("abc\x00def")


def test_recall_keeps_exif_clock_without_body_serial_and_ignores_bad_subseconds():
    from pixcull.scoring import studio_groups

    photo = Image.new("RGB", (36, 24))
    photo.getexif()[36867] = "2026:08:14 23:55:00"
    photo.getexif()[37521] = "bad"
    signature = studio_groups.features(photo)
    assert "camera" not in signature
    assert datetime.fromtimestamp(signature["at"], UTC).strftime("%H:%M") == "23:55"
    group = studio_groups.groups(
        [{"signature": signature, "manual": None} for _ in range(2)], 1, []
    )
    assert not any(g["kind"] == "burst" for g in group)


def test_recall_evidence_combines_only_explicit_single_subject_links():
    rules = brief.parse("新娘\n父亲\n禁发 父亲\n23:50–00:10 新娘与父亲合影")

    def row(name, at=None):
        return {"name": name, "scene": "general", "metrics": {"signature": {"at": at}}}

    rows = [
        row("婚礼/新娘.jpg", 1),
        row("新娘_父亲.jpg", 46000),
        row("d.jpg", 2),
        row("低分.jpg", 50),
        row("父亲.jpg", float("nan")),
        row("x.jpg", float("inf")),
        row("婚礼.jpg"),
    ]
    rows[3]["score"] = 0
    response = brief.suggest(rows, rules, 3, [[2, 3, 5], [0, 3], [5], []])
    hits = {r["i"]: r for r in response["hits"]}
    assert response["terms"] == ["新娘", "父亲"]
    assert response["hits"][0]["i"] in {0, 3}
    assert hits[3]["allTerms"] and hits[3]["linked"] == ["新娘", "父亲"]
    assert hits[3]["clock"] == "00:00" and hits[3]["time"]
    assert hits[0]["text"] == ["新娘"] and hits[0]["linked"] == ["父亲"]
    assert hits[1]["allTerms"] and hits[1]["time"] is False
    assert not hits[2]["allTerms"] and hits[2]["linked"] == ["新娘"]
    assert not hits[5]["allTerms"] and hits[5]["clock"] is None
    assert hits[4]["time"] is None and 6 not in hits
    assert rows[3]["score"] == 0
    for bad in ([[]], [[], [], [], [True]], [[], [100], [], []]):
        with pytest.raises(ValueError):
            brief.suggest(rows, rules, 3, bad)


def test_recall_respects_unicode_terms_aliases_and_group_cache_without_analysis(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(studio, "_base", lambda: tmp_path / "db")
    cards = tmp_path / "shots"
    cards.mkdir()
    for name in ("ＡＬＩＣＥ_ＢＯＢ", "misc", "outside"):
        Image.new("RGB", (64, 32)).save(cards / (name + ".jpg"))
    uid = studio.create("personal", cards)
    folder = studio._project(uid)
    before = (folder / "state.json").read_bytes()
    items = studio._load(folder / "inventory.json")
    clock = [{"at": 65} if i["name"] == "misc.jpg" else {} for i in items]
    studio._write(folder / "signatures.json", studio._json(clock))
    request = {
        "id": uid,
        "revision": 0,
        "action": "briefRecall",
        "item": 0,
        "text": "00:01 Alice & Bob",
        "links": [[]],
    }
    result = studio.command(request)
    assert result["terms"] == ["alice", "bob"]
    assert [items[i["i"]]["name"] for i in result["hits"]] == ["ＡＬＩＣＥ_ＢＯＢ.jpg", "misc.jpg"]
    assert result["hits"][1]["clock"] == "00:01" and result["hits"][1]["text"] == []
    assert (folder / "state.json").read_bytes() == before
    studio._write(folder / "signatures.json", studio._json([{"at": 65}]))
    assert len(studio.command(request)["hits"]) == 1


def test_delayed_recall_does_not_hold_project_write_lock_or_reuse_old_results(
    tmp_path, monkeypatch
):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    monkeypatch.setattr(studio, "_base", lambda: tmp_path / "db")
    cards = tmp_path / "shots"
    cards.mkdir()
    Image.new("RGB", (45, 34)).save(cards / "one.jpg")
    uid = studio.create("personal", cards)
    started, release = Event(), Event()
    original = brief.recall

    def slow(*args):
        started.set()
        assert release.wait(6)
        return original(*args)

    monkeypatch.setattr(brief, "recall", slow)
    req = {"id": uid, "revision": 0, "action": "briefRecall", "item": 0, "text": "one"}
    with ThreadPoolExecutor(max_workers=2) as pool:
        task = pool.submit(studio.command, req)
        try:
            assert started.wait(3)
            updated = pool.submit(
                studio.command,
                {"id": uid, "revision": 0, "action": "manual", "indices": [0], "value": "keep"},
            ).result(timeout=2)
            assert updated["revision"] == 1
        finally:
            release.set()
        with pytest.raises(ValueError, match="更新|变更"):
            task.result(timeout=3)


def test_six_independent_obligations_and_seven_locked_in_six():
    view = seven()
    req = {
        "text": "\n".join(f"场景 {i}" for i in range(6)),
        "links": [[0], [0, 1], [1, 2], [2, 3], [3, 4], [4, 5, 6]],
        "limit": 6,
    }
    result = brief.plan(view, req)
    assert result["coverage"] == [[0], [1], [2], [3], [4], [6]]
    assert result["summary"]["required"] == 6
    assert result["summary"]["tightLines"] == [1]
    with pytest.raises(brief.ConflictError, match="已锁定 7") as err:
        brief.plan(view, req | {"confirmed": list(range(7))})
    assert err.value.details["code"] == "locks" and err.value.details["photos"] == list(range(7))


def test_pin_is_tied_to_one_slot_and_never_reassigned_by_score_or_swap():
    view = seven()
    req = spec() | {"links": [[0, 2], [2, 3]], "limit": 2, "pins": [[2], []]}
    result = brief.plan(view, req)
    assert result["coverage"] == [[2], [3]]
    assert result["summary"]["pinned"] == [2]
    assert result["token"] != brief.plan(view, req | {"pins": [[], []]})["token"]
    with pytest.raises(ValueError, match="锁片"):
        brief.plan(view, req | {"swap": [2, 0]})
    for pins in ([[], [False]], [[0, 2], []], [[1], []], [[2], [2]], [[2, 2], []], [], None):
        with pytest.raises(ValueError, match="指定"):
            brief.plan(view, req | {"pins": pins})
    with pytest.raises(brief.ConflictError, match="重叠") as caught:
        brief.plan(view, req | {"links": [[0, 2], [2]]})
    assert set(caught.value.details["lines"]) == {1, 2}
    for key, value in [("manual", "cull"), ("metrics", {"error": "不可读"})]:
        bad = seven()
        bad["rows"][2][key] = value
        with pytest.raises(brief.ConflictError, match="锁片"):
            brief.plan(bad, req)


def test_overlap_explanation_finds_only_deficient_lines_and_respects_fixed_slots():
    view = seven()
    req = {
        "text": "接亲\n\n敬茶\n合影\n晚宴",
        "limit": 5,
        "links": [[1, 2], [1, 2], [1, 2], [4, 5]],
    }
    with pytest.raises(brief.ConflictError, match="重叠") as caught:
        brief.plan(view, req)
    assert caught.value.details["lines"] == [1, 3, 4]
    assert caught.value.details["photos"] == [1, 2]
    assert "缺 1 张" in str(caught.value)
    with pytest.raises(brief.ConflictError, match="锁定") as slots:
        brief.plan(view, spec() | {"confirmed": [3, 4, 5, 6], "limit": 5})
    assert slots.value.details["code"] == "capacity"
    with pytest.raises(brief.ConflictError) as missing:
        brief.plan(view | {"missing": [0]}, spec())
    assert missing.value.details["lines"] == [1] and missing.value.details["photos"] == [0]


def test_diversity_prefers_distinct_compositions_but_cannot_override_requirements():
    view = seven()
    view["groups"] = [{"kind": "duplicate", "indices": [4, 5]}]
    req = {"limit": 2, "text": "备选 合影", "links": [[]]}
    assert brief.plan(view, req)["indices"] == [5, 6]
    # A group must not win a bonus simply for existing.
    assert brief.plan(view, req | {"limit": 1})["indices"] == [6]
    view["groups"] = [{"kind": "duplicate", "indices": [5, 6]}]
    assert brief.plan(view, req)["indices"] == [4, 6]
    forced = brief.plan(view, req | {"confirmed": [5, 6]})
    assert forced["indices"] == [5, 6] and forced["summary"]["repeatedGroups"] == 1


def test_large_pool_keeps_low_scoring_witnesses_locks_groups_and_manual_swap(monkeypatch):
    import scipy.optimize

    view = seven()
    view["rows"] = [{"name": str(i), "score": i / 2048} for i in range(2048)]
    view["rows"][3]["manual"] = "keep"
    view["groups"] = [{"kind": "duplicate", "indices": [4, 5]}]
    req = {
        "text": "致辞 1张\n合影 1张",
        "links": [[0, 1], [2]],
        "pins": [[0], []],
        "confirmed": [6],
        "cancelled": [2047],
        "limit": 6,
    }
    active = []
    original = scipy.optimize.milp

    def measured(*args, **kwargs):
        ub = kwargs["bounds"].ub[: len(view["rows"])]
        active.append({i for i, value in enumerate(ub) if value})
        return original(*args, **kwargs)

    monkeypatch.setattr(scipy.optimize, "milp", measured)
    plan = brief.plan(view, req)
    assert plan["indices"] == [0, 2, 3, 6, 2045, 2046]
    assert active[0] == {*range(7), 2045, 2046}
    swapped = brief.plan(view, req | {"swap": [2045, 7]})
    assert swapped["indices"] == [0, 2, 3, 6, 7, 2046]
    assert swapped["coverage"] == [[0], [2]]


def test_timeout_candidate_is_never_presented_as_approved_or_returned_for_apply(monkeypatch):
    import scipy.optimize

    monkeypatch.setattr(
        scipy.optimize, "milp", lambda *a, **kw: SimpleNamespace(status=1, x=[1] * 12)
    )
    draft = brief.plan(seven(), spec())
    assert draft["conflict"]["code"] == "timeout" and not draft["ready"]
    assert not draft["indices"] and "token" not in draft


def _verify_small_briefs(count):
    """Exhaustively enumerate original subsets and all distinct witnesses, without a solver."""
    from collections import Counter
    from itertools import combinations, product
    from random import Random

    cases = Counter()
    rng = Random(410411)
    for case in range(count):
        n = rng.randrange(5, 9)
        ids = range(n)
        limit = rng.randint(2, n)
        available = set(ids) - set(rng.sample(ids, rng.randrange(2)))
        locked = set(rng.sample(ids, rng.randrange(3)))
        labels = [f"镜头 {j}" for j in range(rng.randint(1, 3))]
        options = [rng.sample(ids, rng.randint(1, min(n, 4))) for _ in labels]
        pins = [[] for _ in labels]
        if rng.random() < 0.5:
            pins[0] = [options[0][0]]
        quotas = [rng.choice([1, 1, 2]) for _ in labels]
        groups = [
            {"kind": "duplicate", "indices": rng.sample(ids, 2)},
            {"kind": "similar", "indices": rng.sample(ids, 3)},
        ]
        scores = [rng.randrange(100) for _ in ids]
        req = {
            "text": "\n".join(f"{name} {k}张" for name, k in zip(labels, quotas, strict=True)),
            "links": options,
            "pins": pins,
            "confirmed": sorted(locked),
            "limit": limit,
            "cancelled": sorted(set(ids) - available - locked),
        }
        rows = [
            {
                "name": str(i),
                "score": scores[i] / 100,
                "manual": "cull" if i not in available else None,
            }
            for i in ids
        ]
        view = {"id": "synthetic", "revision": case, "rows": rows, "groups": groups}

        def valid(selected, opts=options, needs=quotas, fixed=pins):
            choices = [
                [
                    group
                    for group in combinations(set(source) & selected, k)
                    if set(pin) <= set(group)
                ]
                for source, k, pin in zip(opts, needs, fixed, strict=True)
            ]
            return any(
                len(set().union(*assignment)) == sum(needs) for assignment in product(*choices)
            )

        def utility(selected, values=scores, clusters=groups):
            return sum(values[i] for i in selected) - sum(
                penalty * max(0, len(selected.intersection(g["indices"])) - 1)
                for g, penalty in zip(clusters, [25, 8], strict=True)
            )

        best = max(
            (
                utility(set(s))
                for s in combinations(available, limit)
                if locked.issubset(s) and valid(set(s))
            ),
            default=None,
        )
        try:
            answer = brief.plan(view, req)
        except brief.ConflictError as error:
            assert best is None, (case, error)
            assert error.details["code"] != "solver"
            cases[error.details["code"]] += 1
        else:
            assert answer["ready"] and best is not None, case
            selected = set(answer["indices"])
            assert locked <= selected <= available and len(selected) == limit and valid(selected), (
                case
            )
            assert utility(selected) == best, case
            cases["optimal"] += 1
    return dict(cases)


def test_mixed_locks_and_quotas_agree_with_exhaustive_search():
    counts = _verify_small_briefs(48)
    assert sum(counts.values()) == 48 and 0 < counts["optimal"] < 48


def test_reopened_preview_rechecks_the_confirmed_swap_and_explains_changes():
    view = seven()
    result = brief.plan(view, spec() | {"swap": [2, 1]})
    assert result["delta"]["lines"] == [2]
    assert result["delta"]["score"] == pytest.approx(-0.1)
    saved = view | {"revision": 1, "brief": result | {"revision": 1}}
    reopened = brief.plan(saved, spec())
    assert reopened["restored"] and reopened["indices"] == result["indices"]
    assert reopened["coverage"] == result["coverage"]
    swapped = brief.plan(saved, spec() | {"swap": [1, 2]})
    assert swapped["previous"] == result["indices"] and swapped["delta"]["score"] == pytest.approx(
        0.1
    )
    assert swapped["summary"]["tightLines"] == [1]
    changed = brief.plan(saved, spec() | {"confirmed": [2]})
    assert not changed["restored"] and 2 in changed["indices"]
    assert not brief.plan(saved | {"revision": 2}, spec())["restored"]


def test_portrait_cast_replacements_keep_separate_people_and_private_restrictions():
    from pixcull.studio_shots import line, preview

    sheet = (
        "角色,服装,景别,组合,用途,人物代号,状态\n"
        "伴娘,正装,全身,单人,相册,001,必拍\n"
        "伴娘,正装,全身,单人,相册,002,必拍\n"
        "伴娘,正装,半身,单人,公开,001,禁发\n"
        "伴娘,正装,近景,单人,相册,002,备选"
    )
    req = {"kind": "portrait", "text": sheet}
    cast = preview(req)
    assert cast["people"][0] == {"id": "001", "restricted": True, "lines": [2, 4]}
    assert cast["items"][0]["label"] != cast["items"][1]["label"]
    changed = preview(req | {"replacements": [["002", "003"]]})
    items = [line(row["raw"]) for row in changed["items"]]
    assert [r["person"] for r in items] == ["001", "003", "001", "003"]
    assert items[2]["forbidden"] and items[3]["optional"]
    assert [r["minimum"] for r in items] == [1, 1, 0, 0]
    for changes in [[["001", "003"]], [["002", "００１"]], [["old", "003"]], [["002", ""]]]:
        with pytest.raises(ValueError):
            preview(req | {"replacements": changes})
    with pytest.raises(ValueError, match="第 2 行"):
        preview(req | {"text": sheet.replace("001,必拍", ",必拍")})


def test_recall_latin_names_and_numbers_require_distinct_subjects():
    rows = [
        {"name": "Joanna_Bobcat.jpg"},
        {"name": "Bob_Joanna.jpg"},
        {"name": "Ａｎｎ02_Bob.jpg", "score": 0, "scene": "general"},
        {"label": "Ann & Bob", "name": "guest.jpg"},
    ]
    result = brief.suggest(rows, brief.parse("Ann & Bob"), 0)
    assert [hit["i"] for hit in result["hits"]] == [2, 3, 1]
    assert result["hits"][-1]["text"] == ["bob"] and not result["hits"][-1]["allTerms"]
    numbered = [{"name": name} for name in ("070.jpg", "007.jpg", "r07.jpg")]
    assert [hit["i"] for hit in brief.recall(numbered, brief.parse("07")[0])] == [2]


def test_single_delivery_preview_uses_exact_rank_without_starting_solver(monkeypatch):
    import builtins

    original = builtins.__import__

    def imports(name, *args, **kwargs):
        if name.startswith("scipy."):
            pytest.fail("A one-photo commission has no composition trade-off")
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", imports)
    view = seven()
    view["rows"][3]["score"] = view["rows"][4]["score"]
    view["groups"] = [{"kind": "duplicate", "indices": [3, 4]}]
    req = {"text": "入场 1张\n禁发 儿童", "links": [[2, 3, 4, 5, 6], [5]], "limit": 1, "cancelled": [6]}
    first = brief.plan(view, req)
    assert first["indices"] == [3] and first["coverage"] == [[3]]
    assert first["summary"]["repeatedGroups"] == 0 and first["forbidden"] == [5, 6]
    assert brief.plan(view, req | {"pins": [[2], []]})["indices"] == [2]
    assert brief.plan(view, req | {"confirmed": [4]})["indices"] == [4]
    assert brief.plan(view, req | {"swap": [3, 4]})["coverage"] == [[4]]
    with pytest.raises(ValueError, match="替换"):
        brief.plan(view, req | {"swap": [3, 6]})
    with pytest.raises(brief.ConflictError) as err:
        brief.plan(view, req | {"confirmed": [0]})
    assert err.value.details["code"] == "capacity"
    view["rows"][3]["manual"] = "cull"
    view["rows"][4]["metrics"] = {"error": "bad"}
    assert brief.plan(view, req)["indices"] == [2]
    view["rows"][2]["manual"] = "cull"
    with pytest.raises(brief.ConflictError) as err:
        brief.plan(view, req)
    assert err.value.details["code"] == "shortage"


@pytest.mark.parametrize(
    "line",
    [
        "必须上传 嘉宾 未授权",
        "请保留 原片仅作内部资料",
        "不要再漏掉 伴娘",
        "替补队员 不予交付",
        "合影 暂不选用",
        "每人各 3 张",
        "合影 4 张以内",
        "集合写真は3枚まで",
        "控室の写真は共有しないでください",
        "名札は社外秘",
        "集合写真の使用はお断り",
        "Delivery only after approval",
        "Avoid the stage manager",
        "Include up to 6 photos of the venue",
        "Include two photos of the guest",
        "Group photos 2 to 4 frames",
        "不\u200b要发 后台",
        "Guests\u202e do not deliver",
        "合影\u2028后台",
    ],
)
def test_mixed_contract_limits_consent_and_invisible_separators_need_review(line):
    text = "开幕\n\n" + line
    parsed = brief.parse(text)
    assert parsed[1]["raw"] == line and parsed[1]["unclear"]
    with pytest.raises(ValueError, match="第 3 行"):
        brief.validate({"text": text, "links": [[0], [1]], "limit": 2}, 2)


def test_limits_do_not_prevent_plain_minima_or_explicit_restrictions():
    items = brief.parse("小组 至少3张\n登台 2 枚\nStaff at least 2 photos\n请勿公开 名牌\n備品は公開禁止")
    assert not any(r["unclear"] for r in items)
    assert [r["minimum"] for r in items] == [3, 2, 2, 0, 0]
    assert [r["forbidden"] for r in items] == [False, False, False, True, True]


@pytest.mark.parametrize("line", [
    "参会者不授权公开", "主持人待确认", "主持人仅在嘉宾同意后发布", "宣传照须获同意后发布",
    "后台无肖像授权", "未取得監護人同意", "宣传照经本人确认后发布", "只交新娘",
    "Banner subject to consent", "Publish once approved", "Photos pending sign-off",
    "Group pictures after parental permission", "Guest declined permission",
    "集合写真は許可が出るまで保留", "本人の同意を得てから公開", "控室の写真は顔出しNG",
    "公開は要確認", "肖像権の許可待ち",
])
def test_conditional_consent_requires_explicit_clarification_even_with_links(line):
    text = "签到\n\n" + line
    rule = brief.parse(text)[1]
    assert rule["unclear"] and "授权" in rule["issue"]
    with pytest.raises(ValueError, match="第 3 行"):
        brief.validate({"text": text, "links": [[0], [1]], "limit": 2}, 2)


def test_approval_keywords_do_not_hide_explicit_bans_or_normal_subjects():
    items = brief.parse("授权仪式 2张\n签约确认书\nNoah and Nora\nApproved portraits\n許可証授与\n禁发 后台\nDo not post VIP")
    assert not any(row["unclear"] for row in items)
    assert [row["minimum"] for row in items] == [2, 1, 1, 1, 1, 0, 0]
