"""Offline HTML handoff round trips, all inputs local to this test."""

import base64
import io
import json

import pytest
from PIL import Image

from pixcull import studio


@pytest.fixture
def stage(tmp_path, monkeypatch):
    monkeypatch.setattr(studio, "_base", lambda: tmp_path / "store")
    root = tmp_path / "secret"
    root.mkdir()
    ex = Image.Exif()
    ex[42033] = "sensitive-camera"
    for i in range(3):
        Image.new("RGB", (64, 48), (0, i * 30, 120)).save(root / f"private{i}.jpg", exif=ex)
    uid = studio.create("personal", root)

    def action(operation, **req):
        revision = studio.command({"action": "open", "id": uid})["revision"]
        return studio.command(dict(action=operation, id=uid, revision=revision, **req))

    return root, action


def issue(act, role="assistant", vote="keep"):
    pack = act("exchangeIssue", indices=[0, 1], role=role)
    assert "private" not in json.dumps(pack) and len(pack["frames"]) == 2
    assert not Image.open(io.BytesIO(base64.b64decode(pack["frames"][0]["photo"]))).getexif()
    return {
        "schema": "pixcull.review.v1",
        "batch": pack["batch"],
        "role": role,
        "answers": [
            {"ref": r["ref"], "vote": vote, "note": "复核"} for r in reversed(pack["frames"])
        ],
    }


def commit(act, f, view, **opts):
    args = {"accept": [r["ref"] for r in view["rows"]], "confirm": True}
    args.update(opts)
    return act("exchangeApply", feedback=f, token=view["token"], **args)


def test_conflicting_and_duplicate_replies(stage):
    root, act = stage
    data = issue(act)
    act("manual", indices=[1], value="cull")
    review = act("exchangePreview", feedback=data)
    assert [r["status"] for r in review["rows"]] == ["review", "conflict"]
    with pytest.raises(ValueError, match="冲突"):
        commit(act, data, review)
    assert act("open")["rows"][0]["manual"] is None
    updated = commit(act, data, review, resolve=[review["rows"][1]["ref"]])
    assert updated["rows"][1]["manual"] == "keep"
    data["answers"].reverse()
    review = act("exchangePreview", feedback=data)
    assert all(r["status"] == "duplicate" for r in review["rows"])
    with pytest.raises(ValueError):
        commit(act, data, review)
    assert act("undo")["rows"][1]["manual"] == "cull"
    assert not act("exchangeList")["batches"][0]["votes"]


def test_replaced_preview_and_revocation(stage):
    root, act = stage
    feedback = issue(act, "client", "no")
    review = act("exchangePreview", feedback=feedback)
    (root / "private1.jpg").write_bytes(b"replaced")
    with pytest.raises(ValueError, match="过期"):
        commit(act, feedback, review)
    check = act("exchangePreview", feedback=feedback)
    assert [r["status"] for r in check["rows"]] == ["review", "stale"]
    commit(act, feedback, check, accept=[check["rows"][0]["ref"]])
    assert act("open")["rows"][0]["manual"] is None
    assert len(act("exchangeList")["batches"][0]["votes"]) == 1
    act("exchangeRevoke", batch=feedback["batch"], confirm=True)
    with pytest.raises(ValueError, match="撤回"):
        act("exchangePreview", feedback=feedback)


def test_role_and_receipt_isolation(stage):
    _, act = stage
    f = issue(act, "editor", "done")
    for bad in [
        dict(f, role="assistant"),
        dict(f, batch="../other"),
        dict(f, answers=f["answers"] * 2),
        dict(f, answers=[dict(f["answers"][0], vote="keep")]),
        dict(f, answers=[dict(f["answers"][1], ref="unknown")]),
    ]:
        with pytest.raises(ValueError):
            act("exchangePreview", feedback=bad)
    check = act("exchangePreview", feedback=f)
    act("manual", indices=[2], value="keep")
    with pytest.raises(ValueError, match="过期"):
        commit(act, f, check)


def test_second_photographer_cannot_edit_or_read_client_notes(stage):
    _, act = stage
    feedback = issue(act, "second", "reshoot")
    client = issue(act, "client")
    client["answers"][0]["note"] = "仅主摄可见"
    commit(act, client, act("exchangePreview", feedback=client))
    view = act("exchangePreview", feedback=feedback)
    assert "仅主摄可见" not in json.dumps(view, ensure_ascii=False)
    assert "仅主摄可见" not in json.dumps(
        act("exchangeIssue", indices=[1], role="second"), ensure_ascii=False
    )
    assert all(r["opposing"] == [{"role": "client", "vote": "keep"}] for r in view["rows"])
    with pytest.raises(ValueError, match="冲突"):
        commit(act, feedback, view)
    refs = [r["ref"] for r in view["rows"]]
    for bad in [refs[:1], refs + refs, [{}], ["unknown"]]:
        with pytest.raises(ValueError, match="冲突"):
            commit(act, feedback, view, resolve=bad)
    with pytest.raises(ValueError, match="冲突"):
        commit(act, feedback, view, resolve=refs, retain=refs)
    done = commit(act, feedback, view, resolve=refs)
    assert all(r["manual"] is None for r in done["rows"])
    assert all(
        r["status"] == "duplicate" for r in act("exchangePreview", feedback=feedback)["rows"]
    )
    for vote in ("done", "cull", "no"):
        spoof = dict(feedback, answers=[dict(feedback["answers"][0], vote=vote)])
        with pytest.raises(ValueError, match="越权"):
            act("exchangePreview", feedback=spoof)


def test_assistant_can_record_dissent_without_replacing_the_lead_decision(stage):
    _, act = stage
    act("manual", indices=[0, 1], value="keep")
    feedback = issue(act, "assistant", "cull")
    view = act("exchangePreview", feedback=feedback)
    assert [row["status"] for row in view["rows"]] == ["conflict"] * 2
    refs = [r["ref"] for r in view["rows"]]
    for bad in [None, [refs[0], refs[0]], [False], [{}]]:
        with pytest.raises(ValueError):
            commit(act, feedback, view, resolve=refs, retain=bad)
    done = commit(act, feedback, view, resolve=refs, retain=refs[:1])
    assert [r["manual"] for r in done["rows"]] == ["keep", "cull", None]
    recorded = act("exchangeList")["batches"][0]["votes"]
    assert [r["adopted"] for r in recorded] == [False, True]
    assert [r["manual"] for r in act("undo")["rows"]] == ["keep", "keep", None]
    assert act("exchangeList")["batches"][0]["votes"] == []


def test_second_shooter_and_editor_open_offline_concurrently(stage):
    _, act = stage
    second = issue(act, "second", "reshoot")
    editor = issue(act, "editor", "done")
    old = act("exchangePreview", feedback=editor)
    commit(act, second, act("exchangePreview", feedback=second))
    with pytest.raises(ValueError, match="过期"):
        commit(act, editor, old)
    fresh = act("exchangePreview", feedback=editor)
    assert all(
        r["status"] == "conflict" and r["opposing"] == [{"role": "second", "vote": "reshoot"}]
        for r in fresh["rows"]
    )
    with pytest.raises(ValueError, match="冲突"):
        commit(act, editor, fresh)
    revise = issue(act, "editor", "revise")
    assert all(r["status"] == "review" for r in act("exchangePreview", feedback=revise)["rows"])


def test_relink_moved_batch_is_per_file_private_and_reversible(stage):
    root, act = stage
    feedback = issue(act)
    moved = root.rename(root.parent / "moved-private")
    (moved / "private1.jpg").write_bytes(b"different")
    fields = {"batch": feedback["batch"], "folder": str(moved)}
    view = act("relinkPreview", **fields)
    assert [row["status"] for row in view["rows"]] == ["match", "changed"]
    assert "private" not in json.dumps(view)
    good, changed = [r["ref"] for r in view["rows"]]
    with pytest.raises(ValueError, match="只可重联"):
        act("relinkApply", **fields, token=view["token"], accept=[changed], confirm=True)
    assert act("open")["revision"] == 0
    result = act("relinkApply", **fields, token=view["token"], accept=[good], confirm=True)
    assert result["revision"] == 1 and str(moved) not in json.dumps(result)
    assert studio.source_for(result["id"], 0) == moved / "private0.jpg"
    assert act("relinkPreview", **fields)["rows"][0]["status"] == "linked"
    review = act("exchangePreview", feedback=feedback)
    assert [row["status"] for row in review["rows"]] == ["review", "stale"]
    assert commit(act, feedback, review, accept=[good])["rows"][0]["manual"] == "keep"
    assert act("undo")["rows"][0]["manual"] is None
    assert act("undo")["revision"] == 4
    with pytest.raises(ValueError):
        studio.source_for(result["id"], 0)
    assert (moved / "private1.jpg").read_bytes() == b"different"


def test_relink_rechecks_recipe_file_and_batch_on_confirm(stage):
    root, act = stage
    feedback = issue(act)
    act("edit", indices=[1], value={"rotate": 1})
    moved = root.rename(root.parent / "new")
    fields = {"batch": feedback["batch"], "folder": str(moved)}
    result = act("relinkPreview", **fields)
    assert [r["status"] for r in result["rows"]] == ["match", "recipe"]
    good = result["rows"][0]["ref"]
    (moved / "private0.jpg").write_bytes(b"replaced after preview")
    with pytest.raises(ValueError, match="重新预览"):
        act("relinkApply", **fields, token=result["token"], accept=[good], confirm=True)
    assert act("open")["revision"] == 1
    act("exchangeRevoke", batch=fields["batch"], confirm=True)
    with pytest.raises(ValueError, match="撤回"):
        act("relinkPreview", **fields)


def test_relink_skips_symlinks_and_never_falls_back_on_a_later_swap(stage):
    import shutil

    root, act = stage
    feedback = issue(act)
    moved = root.parent / "copy"
    moved.mkdir()
    (moved / "private1.jpg").symlink_to(root / "private1.jpg")
    candidate = moved / "private0.jpg"
    shutil.copyfile(root / "private0.jpg", candidate)
    fields = {"batch": feedback["batch"], "folder": str(moved)}
    view = act("relinkPreview", **fields)
    assert [row["status"] for row in view["rows"]] == ["match", "missing"]
    result = act(
        "relinkApply", **fields, token=view["token"], accept=[view["rows"][0]["ref"]], confirm=True
    )
    candidate.write_bytes(b"changed")
    with pytest.raises(ValueError, match="重联原片"):
        studio.source_for(result["id"], 0)
    assert act("exchangePreview", feedback=feedback)["rows"][0]["status"] == "stale"


def test_merge_stars_and_flags_independently_preserves_note_and_undo(stage):
    _, act = stage
    act("label", indices=[1], value="★★★")
    feedback = issue(act)
    answer = feedback["answers"][0]
    ref = answer["ref"]
    answer["changes"] = {"mark": "★★★", "flag": "拒绝"}
    act("label", indices=[1], value="⚑")
    view = act("exchangePreview", feedback=feedback)
    row = view["rows"][1]
    assert row["status"] == "conflict" and row["fields"]["flag"]["parallel"]
    assert not row["fields"]["mark"]["parallel"]
    opts = {"accept": [ref], "resolve": [ref], "retain": [ref]}
    with pytest.raises(ValueError, match="逐项确认"):
        commit(act, feedback, view, **opts)
    selected = {ref: {"flag": "incoming", "mark": "local"}}
    updated = commit(act, feedback, view, **opts, fields=selected)
    assert updated["rows"][1]["label"] == "★★★ 拒绝" and updated["rows"][1]["manual"] is None
    assert act("exchangeList")["batches"][0]["votes"][0]["note"] == "复核"
    assert act("exchangePreview", feedback=feedback)["rows"][1]["status"] == "duplicate"
    assert act("undo")["rows"][1]["label"] == "★★★ ⚑"
    assert not act("exchangeList")["batches"][0]["votes"]


def test_parallel_crop_requires_explicit_resolution_and_other_edits_stay_stale(stage):
    _, act = stage
    f = issue(act, "editor", "revise")
    for answer in f["answers"]:
        answer["changes"] = {"aspect": "4:5"}
    act("edit", indices=[1], value={"aspect": "1:1"})
    act("edit", indices=[0], value={"exposure": 1})
    view = act("exchangePreview", feedback=f)
    assert [row["status"] for row in view["rows"]] == ["stale", "conflict"]
    ref = f["answers"][0]["ref"]
    updated = commit(
        act, f, view, accept=[ref], resolve=[ref], fields={ref: {"aspect": "incoming"}}
    )
    assert updated["rows"][1]["recipe"] == {"aspect": "4:5"}
    assert updated["rows"][1]["manual"] is None
    assert act("undo")["rows"][1]["recipe"] == {"aspect": "1:1"}


def test_concurrent_removal_of_a_flag_is_an_explicit_conflict(stage):
    _, act = stage
    act("label", indices=[1], value="⚑")
    f = issue(act)
    f["answers"][0]["changes"] = {"flag": "clear"}
    act("label", indices=[1], value=None)
    view = act("exchangePreview", feedback=f)
    assert view["rows"][1]["status"] == "conflict"
    assert view["rows"][1]["fields"]["flag"]["local"] == "clear"


@pytest.mark.parametrize(
    ("role", "vote", "invalid"),
    [
        ("client", "keep", {"flag": "⚑"}),
        ("second", "keep", {"mark": "★★★★★"}),
        ("assistant", "keep", {"aspect": "1:1"}),
        ("editor", "done", {"mark": "★"}),
        ("editor", "done", {"aspect": "2:1"}),
        ("assistant", "keep", {"flag": "invalid"}),
    ],
)
def test_feedback_proposals_never_expand_role_permissions(stage, role, vote, invalid):
    _, act = stage
    f = issue(act, role, vote)
    f["answers"][0]["changes"] = invalid
    with pytest.raises(ValueError, match="不允许"):
        act("exchangePreview", feedback=f)
    assert act("open")["revision"] == 0


def test_family_brand_private_scoped_versions_cannot_resurrect_retired_previews(stage):
    _, act = stage
    with pytest.raises(ValueError, match="请先确认"):
        act("exchangeIssue", role="client", audience="family", indices=[0])
    spec = {"text": "敬茶 1张\n禁发 后台", "links": [[0, 1], [2]], "limit": 2}
    plan = act("briefPlan", **spec)
    act("briefApply", **spec, token=plan["token"], confirm=True)

    def share(who, ids, **args):
        return act("exchangeIssue", audience=who, indices=ids, role="client", **args)

    with pytest.raises(ValueError, match="已批准"):
        share("family", [2])
    old = share("family", [0])
    brand = share("brand", [1])
    private = share("private", [0, 1])
    assert act("exchangeList")["scopes"] == {"family": [0], "brand": [1], "private": [0, 1]}
    assert set(private) == {"batch", "role", "frames"}

    def inspect(pack):
        return act(
            "exchangePreview",
            feedback={
                "schema": "pixcull.review.v1",
                "role": "client",
                "batch": pack["batch"],
                "answers": [{"ref": pack["frames"][0]["ref"], "vote": "keep", "note": ""}],
            },
        )

    with pytest.raises(ValueError, match="已有"):
        share("family", [1])
    with pytest.raises(ValueError, match="说明"):
        share("family", [1], replaces=old["batch"])
    new = share("family", [1], replaces=old["batch"], reason="客户删除旧照片")
    assert "客户删除" not in json.dumps(new, ensure_ascii=False)
    with pytest.raises(ValueError, match="替换"):
        inspect(old)
    assert inspect(brand)["rows"][0]["i"] == 1
    private_review = inspect(private)
    assert private_review["rows"][0]["i"] == 0
    assert private_review["purpose"] == "private"
    assert private_review["rows"][0]["variants"] == ["private"]
    prior = inspect(brand)
    assert prior["rows"][0]["variants"] == ["brand", "family", "private"]
    assert "variants" not in str(brand) and "purpose" not in str(brand)
    act("exchangeRevoke", batch=new["batch"], confirm=True, reason="客户要求撤回")
    answer = {"ref": brand["frames"][0]["ref"], "vote": "keep", "note": ""}
    received = {
        "schema": "pixcull.review.v1", "role": "client",
        "batch": brand["batch"], "answers": [answer],
    }
    with pytest.raises(ValueError, match="预览已过期"):
        commit(act, received, prior)
    assert inspect(brand)["rows"][0]["variants"] == ["brand", "private"]
    for pack in [new, old]:
        with pytest.raises(ValueError, match="撤回"):
            inspect(pack)
    batches = act("exchangeList")["batches"]
    assert not any(r["active"] for r in batches if r["audience"] == "family")
    assert any(r["withdrawal"] == "客户要求撤回" for r in batches)
    assert act("exchangeList")["scopes"] == {"brand": [1], "private": [0, 1]}
    act("manual", indices=[1], value="keep")
    with pytest.raises(ValueError, match="批准版本"):
        inspect(brand)
    act("undo")
    assert not act("exchangeList")["scopes"]
    with pytest.raises(ValueError, match="批准版本"):
        inspect(brand)


def test_proxy_provenance_and_relink_equal_length_replacement(stage):
    from datetime import datetime

    root, act = stage
    pack = act("exchangeIssue", indices=[0, 1], role="assistant")
    info = pack["frames"][0]["preview"]
    assert info["size"] == [64, 48] and info["source"] == "original-render"
    assert datetime.fromisoformat(info["generated"]).tzinfo
    assert not any(v in json.dumps(pack) for v in ("sensitive-camera", "private0.jpg", str(root)))
    moved = root.rename(root.parent / "moved")
    path = moved / "private0.jpg"
    path.write_bytes(path.read_bytes()[::-1])
    audit = act("relinkPreview", batch=pack["batch"], folder=str(moved))
    first = audit["rows"][0]
    assert first["candidateBytes"] == first["originalBytes"]
    assert first["status"] == "changed"
    with pytest.raises(ValueError):
        act("export", indices=[0], kind="JPEG", side=64)


def test_rush_approval_only_deadline_priority_and_resume(stage):
    _, act = stage
    args = {"indices": [0, 1], "fast": [1], "due": "2028-05-04T15:30", "size": 1}
    with pytest.raises(ValueError, match="批准|确认"):
        act("rushPreview", **args)
    spec = {"text": "敬茶 1张\n禁发 后台", "links": [[0, 1], [2]], "limit": 2}
    plan = act("briefPlan", **spec)
    act("briefApply", **spec, token=plan["token"], confirm=True)
    with pytest.raises(ValueError):
        act("rushPreview", **(args | {"indices": [0, 2]}))
    preview = act("rushPreview", **args)
    assert [batch["indices"] for batch in preview["parts"]] == [[1], [0]]
    request = args | {"part": 0, "confirm": True, "stamp": preview["stamp"]}
    pack = act("rushIssue", **request)
    assert pack["role"] == "editor" and args["due"] not in json.dumps(pack)
    assert act("rushIssue", **request)["batch"] == pack["batch"]
    assert len(act("exchangeList")["batches"]) == 1
    status = act("rushPreview", **args)
    assert [r["state"] for r in status["parts"]] == ["ready", "pending"]
    with pytest.raises(ValueError, match="核对"):
        act("rushIssue", **(request | {"fast": [0]}))
    normal = act("rushIssue", **(request | {"part": 1}))
    act("exchangeRevoke", batch=pack["batch"], confirm=True)
    with pytest.raises(ValueError, match="停用"):
        act("rushIssue", **request)
    assert act("rushPreview", **args)["parts"][0]["state"] == "revoked"
    reply = {
        "schema": "pixcull.review.v1",
        "batch": normal["batch"],
        "role": "editor",
        "answers": [{"ref": normal["frames"][0]["ref"], "vote": "revise", "note": ""}],
    }
    assert act("exchangePreview", feedback=reply)["rows"][0]["i"] == 0
    act("manual", indices=[0], value="keep")
    with pytest.raises(ValueError, match="版本"):
        act("exchangePreview", feedback=reply)


def test_cut_list_distinct_from_manual_and_replaying_superseded_feedback(stage):
    _, act = stage
    first = issue(act, "cutter", "include")
    view = act("exchangePreview", feedback=first)
    assert all(row["status"] == "review" for row in view["rows"])
    commit(act, first, view)
    assert not act("open")["rows"][0]["manual"]
    revised = json.loads(json.dumps(first))
    for answer in revised["answers"]:
        answer.update(vote="omit", note="换用慢镜头")
    changes = act("exchangePreview", feedback=revised)
    assert all(row["status"] == "conflict" for row in changes["rows"])
    commit(act, revised, changes, resolve=[r["ref"] for r in changes["rows"]])
    replay = act("exchangePreview", feedback=first)
    assert all(row["status"] == "duplicate" for row in replay["rows"])
    with pytest.raises(ValueError, match="重复"):
        commit(act, first, replay)
    assert "superseded" not in str(act("exchangeList"))
    assert all(x["vote"] == "omit" for x in act("exchangeList")["batches"][0]["votes"])
    act("undo")
    assert all(
        row["status"] == "review" or row["status"] == "conflict"
        for row in act("exchangePreview", feedback=revised)["rows"]
    )
    first["answers"][0]["changes"] = {"aspect": "1:1"}
    with pytest.raises(ValueError, match="字段"):
        act("exchangePreview", feedback=first)


def test_device_sealed_receipt_wrong_recipient_replay_and_revoked_apply(stage):
    import hashlib
    import os

    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    _, act = stage
    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    public = key.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    device = hashlib.sha256(public).hexdigest()
    pairing = {"schema": "pixcull.pair.v1", "publicKey": base64.b64encode(public).decode()}
    enroll = {
        "pairing": pairing,
        "name": "客户甲",
        "role": "client",
        "device": device,
        "confirm": True,
    }
    with pytest.raises(ValueError):
        act("deviceEnroll", **(enroll | {"device": "other"}))
    with pytest.raises(ValueError):
        act("deviceEnroll", **(enroll | {"confirm": 1}))
    act("deviceEnroll", **enroll)
    with pytest.raises(ValueError):
        act("exchangeIssue", indices=[1], role="assistant", device=device)
    sealed = act("exchangeIssue", indices=[1], role="client", device=device)
    assert set(sealed) == {"batch", "key", "device", "nonce", "schema", "payload"}
    aad = sealed["batch"].encode("ascii")
    content = key.decrypt(
        base64.b64decode(sealed["key"]),
        padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None),
    )
    data = json.loads(
        AESGCM(content).decrypt(
            base64.b64decode(sealed["nonce"]), base64.b64decode(sealed["payload"]), aad
        )
    )
    assert len(data["frames"]) == 1 and "private" not in str(data)
    plain = {
        "schema": "pixcull.review.v1",
        "batch": sealed["batch"],
        "role": "client",
        "answers": [{"ref": data["frames"][0]["ref"], "vote": "keep", "note": "123"}],
    }
    nonce = os.urandom(12)
    payload = AESGCM(base64.b64decode(data["reply"])).encrypt(
        nonce, json.dumps(plain).encode(), aad
    )
    reply = {
        "schema": "pixcull.device-reply.v1",
        "batch": sealed["batch"],
        "nonce": base64.b64encode(nonce).decode(),
        "payload": base64.b64encode(payload).decode(),
    }
    for bad in (
        plain,
        reply | {"payload": "AAAA"},
        reply | {"nonce": None},
        reply | {"extra": True},
    ):
        with pytest.raises(ValueError):
            act("exchangePreview", feedback=bad)
    preview = act("exchangePreview", feedback=reply)
    assert preview["rows"][0]["i"] == 1
    assert data["reply"] not in str(preview) + str(act("exchangeList"))
    act("deviceRevoke", device=device, confirm=True)
    assert act("exchangeList")["batches"][0]["blocked"]
    with pytest.raises(ValueError, match="停用"):
        commit(act, reply, preview)
    with pytest.raises(ValueError):
        act("deviceEnroll", **enroll)
    assert act("open")["revision"] == 0


def test_media_preview_scoped_by_event_recipient_and_assignment_at_issue(stage, monkeypatch):
    import hashlib
    import os

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    from pixcull import studio_edit, studio_exchange

    _, act = stage
    public = (
        rsa.generate_private_key(public_exponent=65537, key_size=3072)
        .public_key()
        .public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    )
    device = hashlib.sha256(public).hexdigest()
    args = {
        "role": "media",
        "name": "现场",
        "device": device,
        "confirm": True,
        "pairing": {"schema": "pixcull.pair.v1", "publicKey": base64.b64encode(public).decode()},
    }
    with pytest.raises(ValueError, match="场次"):
        act("deviceEnroll", **args)
    act("deviceEnroll", **args, scope=["预赛", "甲", "P1"])
    with pytest.raises(ValueError, match="赛事"):
        act("exchangeIssue", indices=[0], role="media", device=device)
    params = {
        "itemOrder": act("open")["itemOrder"],
        "kind": "sport",
        "cap": 2,
        "roster": "T1,预赛,甲,1,007,P1,2,已授权\nT2,重赛,甲,1,007,P2,1,已授权",
        "choices": "T1,1,A,P,入选,已核号,冲线,P1,\nT2,2,A,P,入选,已核号,起跑,P2,",
    }
    result = act("eventReview", **params)
    assert result["over"] == 1 and result["gap"] == 1 and result["selected"] == 2
    for raw in ["T1,2,说明", "T1,1,", "T1,0,说明", "T2,1,说明", "T1,1,说明\nT1,1,无效"]:
        with pytest.raises(ValueError, match="减配"):
            act("eventReview", **params, reductions=raw)
    params["reductions"] = "T1,1,已确认"
    review = act("eventReview", **params)
    t1, t2 = review["tasks"]
    assert t1["media"]["devices"][0]["id"] == device and not t2["media"]["devices"]
    assert t1["originalMinimum"] == 2 and t1["minimum"] == 1
    assert not review["over"] and not review["gap"]
    valid = params | {
        "device": device,
        "confirm": True,
        "task": "T1",
        "indices": [0],
        "stamp": review["stamp"],
        "checked": [entry["ticket"] for entry in t1["media"]["audit"]],
    }
    assert [entry["i"] for entry in t1["media"]["audit"]] == [0]
    assert not t2["media"]["audit"]
    with pytest.raises(ValueError, match="逐张"):
        act("eventIssue", **{k: v for k, v in valid.items() if k != "checked"})
    for change in (
        {"checked": []},
        {"checked": ["wrong"]},
        {"checked": [*valid["checked"], *valid["checked"]]},
        {"indices": [1]},
        {"indices": [False]},
        {"task": "T2", "indices": [1]},
        {"cap": 1},
        {"stamp": "old"},
        {"confirm": False},
        {"device": "other"},
        {"roster": params["roster"].replace("预赛", "重赛")},
        {"choices": params["choices"].replace("P1,", "P2,")},
        {"choices": params["choices"].replace("T2,2", "T2,1")},
        {"choices": params["choices"] + "\nT1,3,A,P,入选,已核号,起跑,P1,"},
        {"roster": params["roster"].replace("已授权", "未成年"), "reductions": ""},
    ):
        with pytest.raises(ValueError):
            act("eventIssue", **(valid | change))
    more = params | {
        "choices": params["choices"]
        + "\nT1,3,B,P,备选,待核号,起跑,P1,\nT1,3,B,Q,入选,已核号,起跑,P2,"
    }
    blocked = act("eventReview", **more)["tasks"][0]
    assert blocked["held"] == 1 and blocked["media"]["blocked"] and not blocked["media"]["audit"]
    other = act("eventReview", **(params | {"window": 5}))
    with pytest.raises(ValueError, match="逐张"):
        act("eventIssue", **(valid | {"window": 5, "stamp": other["stamp"]}))
    assert not act("exchangeList")["batches"]
    reads = []
    original_digest = studio_exchange.digest

    def measure(path):
        reads.append(path.name)
        return original_digest(path)

    with monkeypatch.context() as patch:
        patch.setattr(studio_exchange, "digest", measure)
        patch.setattr("pixcull.studio_event.digest", measure)
        pack = act("eventIssue", **valid)
    assert reads.count("private0.jpg") == 3 and reads.count("private1.jpg") == 1
    assert pack["schema"] == "pixcull.device-pack.v1" and "frames" not in pack
    assert act("exchangeList")["batches"][0]["count"] == 1
    multi = params | {"cap": 3, "choices": params["choices"] + "\nT1,3,A,P,入选,已核号,冲线,P1,"}
    checked = act("eventReview", **multi)
    tickets = [entry["ticket"] for entry in checked["tasks"][0]["media"]["audit"]]
    assert len(tickets) == 2
    multi.update(indices=[0, 2], task="T1", stamp=checked["stamp"], confirm=True, device=device)
    for bad in (tickets[::-1], tickets[:1], tickets[:1] * 2):
        with pytest.raises(ValueError, match="逐张"):
            act("eventIssue", **multi, checked=bad)
    render = studio_edit.jpeg
    root, _ = stage

    def swap_earlier(path, *args, **kwargs):
        jpeg = render(path, *args, **kwargs)
        if path.name == "private2.jpg":
            first = root / "private0.jpg"
            info = first.stat()
            temp = root / "incoming.tmp"
            temp.write_bytes(first.read_bytes())
            os.utime(temp, ns=(info.st_atime_ns, info.st_mtime_ns))
            temp.replace(first)
        return jpeg

    with monkeypatch.context() as patch:
        patch.setattr(studio_edit, "jpeg", swap_earlier)
        with pytest.raises(ValueError, match="原片"):
            act("eventIssue", **multi, checked=tickets)
    assert len(act("exchangeList")["batches"]) == 1
    act("deviceRevoke", device=device, confirm=True)
    with pytest.raises(ValueError):
        act("eventIssue", **valid)
    assert act("open")["revision"] == 0


def test_existing_brief_limits_candidates_without_media_access(stage):
    _, act = stage
    job = act("open")
    p = studio._project(job["id"])
    state = studio._load(p / "state.json")
    state["brief"] = {"revision": 0, "indices": [0], "forbidden": [1], "brief": {"items": []}}
    studio._save(p, state)
    data = act(
        "eventReview",
        kind="sport",
        itemOrder=job["itemOrder"],
        cap=0,
        roster="T1,决赛,甲,1,007,P1,1,已授权",
        choices="\n".join(f"T1,{i},A,P,入选,已核号,冲线,P1," for i in range(1, 4)),
    )
    assert data["selected"] == 1 and "禁止" in str(data["tasks"][0]["candidates"][1])
    assert data["tasks"][0]["media"]["blocked"]


def test_sport_guard_survives_undo_and_requires_explicit_release(stage):
    _, act = stage
    order = act("open")["itemOrder"]
    opts = {"itemOrder": order, "confirm": True, "enabled": True}
    for change in ({"enabled": 1}, {"itemOrder": "changed"}, {"confirm": False}):
        with pytest.raises(ValueError):
            act("mediaGuard", **(opts | change))
    act("manual", indices=[1], value="maybe")
    guarded = act("mediaGuard", **opts)
    assert guarded["mediaGuard"]
    assert act("undo")["mediaGuard"]
    for action in (
        "export",
        "sidecarCopies",
        "exchangeIssue",
        "rushIssue",
        "catalogExport",
        "catalogApply",
        "stackExport",
        "orderStart",
        "orderStep",
        "orderApprove",
    ):
        with pytest.raises(ValueError, match="赛事输出保护"):
            act(action, indices=[0], role="client", itemOrder=order)
    assert act("exchangeList")["batches"] == []
    reopened = act("mediaGuard", enabled=False, confirm=True, itemOrder=order)
    assert not reopened["mediaGuard"]
    assert len(act("exchangeIssue", role="client", indices=[0])["frames"]) == 1


@pytest.mark.parametrize("role", ["client", "agency", "editor"])
def test_light_review_details_private_and_revocable(stage, role):
    root, act = stage
    pack = act("exchangeIssue", indices=[1], role=role, compact=True)
    entry = pack["frames"][0]
    assert "private" not in json.dumps(pack) and "sensitive" not in json.dumps(pack)
    assert len(pack["frames"]) == 1 and "note" not in entry
    req = {"batch": pack["batch"], "ref": entry["ref"]}
    part = act("exchangeDetail", **req)
    assert (
        part["frame"] == entry["frame"]
        and not Image.open(io.BytesIO(base64.b64decode(part["photo"]))).getexif()
    )
    with pytest.raises(ValueError):
        act("exchangeDetail", **(req | {"ref": "missing"}))
    act("exchangeRevoke", batch=req["batch"], confirm=True)
    with pytest.raises(ValueError):
        act("exchangeDetail", **req)


def test_partial_swap_over_quota_invalid_region_and_crop_invalidates(stage):
    _, act = stage
    for quota in (False, 0, 3, 1.5):
        with pytest.raises(ValueError):
            act("exchangeIssue", indices=[0, 1], role="client", quota=quota)
    pack = act("exchangeIssue", indices=[0, 1], role="agency", quota=1)
    a, b = pack["frames"]
    f = {
        "schema": "pixcull.review.v1",
        "batch": pack["batch"],
        "role": "agency",
        "answers": [{"ref": x["ref"], "vote": "keep", "note": ""} for x in (a, b)],
    }
    with pytest.raises(ValueError, match="限选"):
        act("exchangePreview", feedback=f)
    first, second = f["answers"]
    second.update(vote="maybe", rank=1)
    for region in [
        {"frame": a["frame"], "box": [0, 0, 1, 1]},
        {"frame": b["frame"], "box": [0, 0, 0, 1]},
        {"frame": b["frame"], "box": [0, 0, True, 1]},
    ]:
        second["region"] = region
        with pytest.raises(ValueError, match="标注"):
            act("exchangePreview", feedback=f)
    second["region"] = {"frame": b["frame"], "box": [0.2, 0.3, 0.8, 0.9]}
    check = act("exchangePreview", feedback=f)
    commit(act, f, check)
    first.update(vote="maybe", rank=1)
    second.update(vote="keep")
    second.pop("rank")
    round2 = act("exchangePreview", feedback=f)
    assert all(r["status"] == "conflict" for r in round2["rows"])
    with pytest.raises(ValueError, match="限选"):
        commit(act, f, round2, accept=[b["ref"]], resolve=[b["ref"]])
    commit(act, f, round2, resolve=[a["ref"], b["ref"]])
    assert all(r["status"] == "duplicate" for r in act("exchangePreview", feedback=f)["rows"])
    act("edit", indices=[1], value={"aspect": "1:1"})
    assert act("exchangePreview", feedback=f)["rows"][1]["status"] == "stale"


def test_inbox_group_dissent_split_undo_and_client_reopen(stage):
    _, act = stage

    def inbox():
        return act("exchangeList")["inbox"]

    def process(mode, entries):
        return act("exchangeTriage", mode=mode, targets=[e["id"] for e in entries])

    first = issue(act, "client", "keep")
    first["answers"] = first["answers"][-1:]
    commit(act, first, act("exchangePreview", feedback=first))
    other = issue(act, "agency", "no")
    other["answers"] = other["answers"][-1:]
    commit(act, other, act("exchangePreview", feedback=other), resolve=[other["answers"][0]["ref"]])
    both = inbox()["entries"]
    assert len(both) == 2 and inbox()["open"] == 2
    process("group", both)
    group = inbox()["entries"]
    assert group[0]["group"] and group[0]["group"] == group[1]["group"]
    with pytest.raises(ValueError, match="分别处理"):
        process("resolve", both)
    process("split", both[:1])
    assert inbox()["entries"] == both
    process("resolve", both[:1])
    assert inbox()["open"] == 1
    act("undo")
    assert inbox()["open"] == 2
    process("resolve", both[:1])
    first["answers"][0]["note"] = "请重新修正"
    commit(act, first, act("exchangePreview", feedback=first), resolve=[first["answers"][0]["ref"]])
    item = inbox()["entries"][0]
    assert item["status"] == "reopened" and item["priorNote"] == "复核" and inbox()["open"] == 2
    with pytest.raises(ValueError, match="已变化"):
        process("resolve", both[:1])


def test_detail_records_own_render_size_and_utc_without_source_identity(stage):
    from datetime import datetime

    root, act = stage
    act("edit", indices=[0], value={"rotate": 1})
    issued = act("exchangeIssue", indices=[0], role="client", compact=True)
    details = act("exchangeDetail", batch=issued["batch"], ref=issued["frames"][0]["ref"])
    info = details["preview"]
    with Image.open(io.BytesIO(base64.b64decode(details["photo"]))) as frame:
        assert list(frame.size) == info["size"] == [48, 64]
    assert info["source"] == "recipe" and datetime.fromisoformat(info["generated"]).tzinfo
    assert not any(s in json.dumps(details) for s in ("private0", "sensitive-camera", str(root)))


def test_relink_rechecks_earlier_member_while_hashing_next_at_apply(stage, monkeypatch):
    from pixcull import studio_exchange

    root, act = stage
    batch = issue(act)["batch"]
    moved = root.rename(root.parent / "renamed")
    initial = act("relinkPreview", batch=batch, folder=str(moved))
    first = moved / "private0.jpg"
    read = studio_exchange.digest

    def swap(path):
        original = read(path)
        if path.name == "private1.jpg":
            first.write_bytes(first.read_bytes()[::-1])
        return original

    monkeypatch.setattr(studio_exchange, "digest", swap)
    with pytest.raises(ValueError, match="变化|重新预览"):
        act(
            "relinkApply", batch=batch, folder=str(moved), token=initial["token"],
            accept=[row["ref"] for row in initial["rows"]], confirm=True,
        )
    assert act("open")["revision"] == 0


def test_relink_alias_of_source_directory_does_not_authorize_match(stage):
    root, act = stage
    batch = issue(act)["batch"]
    alias = root.parent / "shortcut"
    alias.symlink_to(root, target_is_directory=True)
    with pytest.raises(ValueError, match="链接"):
        act("relinkPreview", batch=batch, folder=str(alias))


def _rush_schedule(act):
    spec = {"text": "敬茶 3张", "links": [[0, 1, 2]], "limit": 3}
    plan = act("briefPlan", **spec)
    act("briefApply", **spec, token=plan["token"], confirm=True)
    return {
        "indices": [0, 1, 2],
        "fast": [1, 2],
        "due": "2028-05-04T15:30",
        "size": 4,
        "deadlines": [[2, "2028-05-04T13:00"], [1, "2028-05-04T14:00"]],
    }


def test_rush_order_recover_schedule_locally_without_recipient_details(stage):
    folder, act = stage
    args = _rush_schedule(act)
    preview = act("rushPreview", **args)
    assert [part["indices"] for part in preview["parts"]] == [[2], [1], [0]]
    assert [part["due"][11:] for part in preview["parts"]] == ["13:00", "14:00", "15:30"]
    req = args | {"part": 0, "stamp": preview["stamp"], "confirm": True}
    pack = act("rushIssue", **req)
    for field in ("2028-", "deadlines", "indices", str(folder), "private", "sensitive"):
        assert field not in json.dumps(pack)
    assert set(pack) == {"batch", "role", "frames"}
    saved = act("exchangeList")
    assert saved["rushPlans"][0]["schedule"] == args
    assert saved["batches"][0]["purpose"] == "快修预览"
    restored = act("rushPreview", **saved["rushPlans"][0]["schedule"])
    assert [p["state"] for p in restored["parts"]] == ["ready", "pending", "pending"]
    assert act("rushIssue", **req)["batch"] == pack["batch"]
    with pytest.raises(ValueError, match="核对"):
        act("rushIssue", **(req | {"deadlines": []}))
    act("briefRemove", confirm=True)
    after = act("exchangeList")
    assert after["rushPlans"] == [] and after["batches"][0]["outdated"]
    with pytest.raises(ValueError, match="确认"):
        act("rushIssue", **req)


def test_rush_invalid_override_and_source_swap_before_or_during_issue(stage, monkeypatch):
    import os

    from pixcull import studio_edit

    root, act = stage
    args = _rush_schedule(act)
    first = args["deadlines"][0]
    for deadlines in (
        None,
        "1",
        [first, first],
        [[False, first[1]]],
        [[3, first[1]]],
        [[1, "2028-02-30T08:00"]],
        [[1, "2028-05-04T17:00"]],
    ):
        with pytest.raises(ValueError, match="截止"):
            act("rushPreview", **(args | {"deadlines": deadlines}))
    args.update(fast=[], deadlines=[])
    preview = act("rushPreview", **args)
    req = args | {"part": 0, "stamp": preview["stamp"], "confirm": True}

    def replace():
        path = root / "private0.jpg"
        old = path.stat()
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(path.read_bytes())
        os.utime(tmp, ns=(old.st_atime_ns, old.st_mtime_ns))
        tmp.replace(path)

    render = studio_edit.jpeg
    calls = []

    def swap(path, *a, **kw):
        calls.append(path)
        if len(calls) == 2:
            replace()
        return render(path, *a, **kw)

    monkeypatch.setattr(studio_edit, "jpeg", swap)
    with pytest.raises(ValueError, match="原片"):
        act("rushIssue", **req)
    assert not act("exchangeList")["batches"]
    calls.clear()
    with pytest.raises(ValueError, match="原片"):
        act("rushIssue", **req)
    assert not calls and not act("exchangeList")["batches"]


def test_rush_local_file_identities_do_not_follow_portable_briefs_or_undo(stage):
    _, act = stage
    args = _rush_schedule(act)
    latest = act("open")
    path = studio._project(latest["id"]) / "state.json"
    state = studio._load(path)
    assert len(state["_rushSources"]) == 3
    assert "_rushSources" not in latest and "_rushSources" not in studio._snapshot(state)
    assert "_rushSources" not in state["brief"] and "approvedSources" not in state["brief"]
    preview = act("rushPreview", **args)
    request = args | {"stamp": preview["stamp"], "confirm": True, "part": 0}
    act("rushIssue", **request)
    act("briefRemove", confirm=True)
    act("undo")
    assert "_rushSources" not in json.dumps(studio._load(path))
    assert not act("exchangeList")["rushPlans"]
    with pytest.raises(ValueError, match="确认"):
        act("rushIssue", **request)


def _bib_request(act):
    order = act("open")["itemOrder"]
    proof = act(
        "eventReview",
        itemOrder=order,
        kind="sport",
        cap=0,
        roster="B,决赛,甲,1,007,P,1,已授权",
        choices="B,1,侧,ONE,备选,逆光,冲线,P,",
    )["tasks"][0]["candidates"][0]["evidence"]
    return {"index": 0, "evidence": proof, "itemOrder": order, "rect": [0, 0, 10000, 10000]}


def _visible_patch():
    sample = Image.new("RGB", (64, 48), "white")
    sample.paste("black", (22, 18, 37, 30))
    with io.BytesIO() as out:
        sample.save(out, "PNG")
        return out.getvalue()


def test_race_local_ocr_scope_contention_and_timeout_never_change_state(stage, monkeypatch):
    import subprocess

    from pixcull import studio_bib

    folder, act = stage
    params = _bib_request(act)
    monkeypatch.setattr(studio, "image", lambda *_: _visible_patch())
    called = []

    def simulated(cmd, **opts):
        called.append(1)
        assert str(folder) not in repr(cmd)
        assert "private" not in str(opts["input"]) and opts["timeout"] <= 8
        im = Image.open(io.BytesIO(opts["input"]))
        assert im.size == (32, 24) and not im.getexif()
        raise subprocess.TimeoutExpired(cmd, opts["timeout"])

    monkeypatch.setattr(
        studio_bib, "sys", type("Runtime", (), {"platform": "darwin", "executable": "python"})
    )
    monkeypatch.setattr(studio_bib.subprocess, "run", simulated)
    for bad in (
        {"index": False},
        {"index": 1},
        {"rect": [False, 0, 10000, 10000]},
        {"rect": [0, 0, 10001, 10]},
        {"rect": [7000, 0, 5000, 5000]},
        {"evidence": "old"},
    ):
        with pytest.raises(ValueError):
            act("eventBib", **(params | bad))
    with studio_bib._READER, pytest.raises(ValueError, match="另一张"):
        act("eventBib", **params)
    assert not called
    with pytest.raises(ValueError, match="超时"):
        act("eventBib", **(params | {"rect": [2500, 2500, 5000, 5000]}))
    assert len(called) == 1
    monkeypatch.setattr(studio_bib, "_read", lambda data: [])
    assert act("eventBib", **params)["candidates"] == []
    assert not act("exchangeList")["batches"] and act("open")["revision"] == 0


def test_race_bib_changed_in_flight_discards_guess(stage, monkeypatch):
    import os

    from pixcull import studio_bib

    folder, act = stage
    params = _bib_request(act)
    monkeypatch.setattr(studio, "image", lambda *_: _visible_patch())

    def changed(_):
        path = folder / "private0.jpg"
        stat = path.stat()
        temp = folder / "replacement"
        temp.write_bytes(path.read_bytes())
        os.utime(temp, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        temp.replace(path)
        return [{"text": "007", "rect": [0, 0, 1, 1]}]

    monkeypatch.setattr(studio_bib, "_read", changed)
    with pytest.raises(ValueError, match="原片"):
        act("eventBib", **params)
    assert act("open")["revision"] == 0


def test_sport_proof_is_exact_noncompact_payload_even_after_recipe_change(stage):
    _, act = stage
    uid = act("open")["id"]
    plain = studio.image(uid, 0, "proof")
    act("edit", indices=[0], value={"rotate": 1})
    rotated = studio.image(uid, 0, "proof")
    assert rotated != plain
    pack = act("exchangeIssue", indices=[0], role="editor")
    assert rotated == base64.b64decode(pack["frames"][0]["photo"])
    with Image.open(io.BytesIO(rotated)) as proof:
        assert proof.size == (48, 64) and not proof.getexif()


def test_sport_contrast_is_local_and_uncertain_edges_stay_manual(stage, monkeypatch):
    from pixcull import studio_bib

    _, act = stage
    params = _bib_request(act)
    monkeypatch.setattr(studio_bib, "_read", lambda *_: pytest.fail("Blank patch invoked OCR"))
    report = act("eventBib", **params)
    assert not report["candidates"] and "明暗变化" in report["caution"]
    weak = Image.new("RGB", (210, 130), (240, 240, 240))
    weak.paste((236, 236, 236), (30, 30, 80, 100))
    before = weak.tobytes()
    readable, hint = studio_bib._prepare(weak)
    assert "增强" in hint and readable.getextrema() == (0, 255)
    assert weak.tobytes() == before and readable.size == weak.size
    assert "偏窄" in studio_bib._prepare(readable.resize((80, 130)))[1]
    assert "截断" in studio_bib._prepare(readable.crop((43, 0, 200, 130)))[1]
    assert not studio_bib._prepare(readable)[1]

def _versioned(data, number, kind="snapshot", **updates):
    return dict(
        data,
        schema="pixcull.review.v2",
        round={"number": number, "kind": kind, "name": "试选"},
        **updates,
    )


@pytest.mark.parametrize("role", ["agency", "client"])
def test_named_round_delta_three_way_conflict_revert_and_review_replay(stage, role):
    _, act = stage
    old = issue(act, role)
    a, b = [dict(row, version=str(i) * 24, parent=None) for i, row in enumerate(old["answers"], 1)]
    initial = _versioned(old, 1, answers=[a, b])

    def preview(data):
        return act("exchangePreview", feedback=data)

    commit(act, initial, preview(initial))
    updated = dict(a, version="3" * 24, parent=a["version"], vote="maybe", note="修改")
    change = _versioned(old, 2, "delta", answers=[updated])
    view = preview(change)
    assert view["rows"][0]["lineage"] == "next" and view["rows"][0]["status"] == "review"
    with pytest.raises(ValueError, match="过期"):
        commit(act, dict(change, round={**change["round"], "name": "另一轮"}), view)
    commit(act, change, view)
    full = _versioned(old, 2, answers=[updated, b])
    assert all(r["status"] == "duplicate" for r in preview(full)["rows"])
    alternate = dict(updated, version="4" * 24, note="另一端同时改")
    parallel = _versioned(old, 2, "delta", answers=[alternate])
    view = preview(parallel)
    assert view["rows"][0]["status"] == "conflict" and view["rows"][0]["lineage"] == "parallel"
    with pytest.raises(ValueError, match="处理冲突"):
        commit(act, parallel, view)
    commit(act, parallel, view, resolve=[a["ref"]])
    assert preview(change)["rows"][0]["status"] == "duplicate"
    assert all(r["status"] == "duplicate" for r in preview(initial)["rows"])
    with pytest.raises(ValueError, match="内容不一致"):
        preview(dict(change, answers=[dict(updated, note="版本复用")]))
    revert = _versioned(
        old, 3, "delta", answers=[dict(a, version="5" * 24, parent=alternate["version"])]
    )
    assert preview(revert)["rows"][0]["lineage"] == "next"
    commit(act, revert, preview(revert))
    rows = act("exchangeList")["batches"][0]["votes"]
    assert len(rows) == 2 and {x["round"]["number"] for x in rows} == {1, 3}
    assert not any("pastVersions" in x for x in rows)
    assert all(r["status"] == "duplicate" for r in preview(old)["rows"])


def test_round_metadata_missing_ancestor_bad_shapes_or_unapproved_role(stage):
    _, act = stage
    data = issue(act, "client")
    a = dict(data["answers"][0], version="a" * 24, parent="b" * 24)
    delta = _versioned(data, 2, "delta", answers=[a])
    view = act("exchangePreview", feedback=delta)
    assert view["rows"][0]["lineage"] == "missing" and view["rows"][0]["status"] == "conflict"
    for info in (
        {"name": " "},
        {"name": "x\nxxx"},
        {"name": None},
        {"number": True},
        {"number": 1},
        {"number": 1000},
        {"kind": "delete"},
        {"private": 1},
    ):
        with pytest.raises(ValueError, match="轮次"):
            act("exchangePreview", feedback=dict(delta, round={**delta["round"], **info}))
    for row in (
        dict(a, parent=a["version"]),
        dict(a, version=None),
        dict(a, version="g" * 24),
        dict(a, changes={"flag": "拒绝"}),
        dict(a, ref="x"),
    ):
        with pytest.raises(ValueError):
            act("exchangePreview", feedback=dict(delta, answers=[row]))
    with pytest.raises(ValueError):
        act("exchangePreview", feedback=_versioned(issue(act, "editor", "done"), 1))
    assert not any(b["votes"] for b in act("exchangeList")["batches"])

def test_contract_budget_counts_distinct_originals_across_batches_and_preserves_revoked_picks(
    stage,
):
    _, act = stage

    def response(i, role, code="F-09", limit=1):
        pack = act("exchangeIssue", indices=[i], role=role, contract={"code": code, "limit": limit})
        assert "contract" not in pack and code not in str(pack)
        return {
            "schema": "pixcull.review.v1",
            "role": role,
            "batch": pack["batch"],
            "answers": [{"ref": pack["frames"][0]["ref"], "vote": "keep", "note": ""}],
        }

    def preview(data):
        return act("exchangePreview", feedback=data)

    a = response(0, "client")
    b = response(0, "agency", "f-09")
    c = response(1, "agency")
    d = response(2, "client", "G-09")
    commit(act, a, preview(a))
    view = preview(b)
    assert view["rows"][0]["quotaDelta"] == 0 and view["contract"]["used"] == 1
    commit(act, b, view)
    for data in (a, b):
        act("exchangeRevoke", batch=data["batch"], confirm=True)
    view = preview(c)
    assert view["contract"] == {"limit": 1, "code": "F-09", "used": 1}
    assert view["rows"][0]["quotaDelta"] == 1
    with pytest.raises(ValueError, match="超过合同总额"):
        commit(act, c, view)
    assert preview(c) == view
    assert preview(d)["contract"]["used"] == 0
    commit(act, d, preview(d))
    with pytest.raises(ValueError, match="总数"):
        response(0, "client", "F-09", 2)
    for code, limit in [("bad/field", 1), ("A", True), ("", 1), ("A", 0), ("A", 10000)]:
        with pytest.raises(ValueError, match="合同"):
            response(0, "client", code, limit)
    assert len(act("exchangeList")["batches"]) == 4

@pytest.mark.parametrize("compact", [False, True])
def test_reissued_pack_and_detail_never_inherit_gallery_or_revoked_preview(
    stage, monkeypatch, compact
):
    from pixcull import studio_edit

    root, act = stage
    image = root / "private0.jpg"
    version = ["red"]
    calls = []

    def render(path, recipe, side):
        assert path == image
        calls.append((version[0], side))
        return Image.new("RGB", (64, 48), version[0])

    monkeypatch.setattr(studio_edit, "render", render)
    dimensions = [360, 1600] if compact else [960]
    gallery = [studio_edit.jpeg(image, {}, side) for side in dimensions]

    def generate():
        pack = act("exchangeIssue", role="client", indices=[0], compact=compact)
        entry = pack["frames"][0]
        payload = [entry["photo"]]
        if compact:
            detail = act("exchangeDetail", batch=pack["batch"], ref=entry["ref"])
            payload.append(detail["photo"])
        return pack["batch"], [base64.b64decode(value) for value in payload]

    before = studio_edit._preview.cache_info()
    old, first = generate()
    act("exchangeRevoke", batch=old, confirm=True)
    version[0] = "green"
    new, second = generate()
    assert old != new and all(x != y for x, y in zip(first, second, strict=True))
    assert all(Image.open(io.BytesIO(value)).getpixel((10, 10))[1] > 95 for value in second)
    assert studio_edit._preview.cache_info() == before
    assert gallery == [studio_edit.jpeg(image, {}, side) for side in dimensions]
    assert len(calls) == 3 * len(dimensions)


@pytest.mark.parametrize(
    "role,vote,name,first,second",
    [
        ("assistant", "keep", "flag", "⚑", "拒绝"),
        ("assistant", "keep", "mark", "★★★★", "clear"),
        ("editor", "done", "aspect", "4:5", "1:1"),
    ],
)
def test_agreeing_votes_still_surface_opposed_field_proposals(
    stage, role, vote, name, first, second
):
    _, act = stage
    a, b = issue(act, role, vote), issue(act, role, vote)
    ar, br = a["answers"][0]["ref"], b["answers"][0]["ref"]
    a["answers"][0].update(changes={name: first}, note="批次独有备注")
    b["answers"][0].update(changes={name: second})
    old = act("exchangePreview", feedback=b)
    before = act("exchangePreview", feedback=a)
    commit(
        act,
        a,
        before,
        accept=[ar],
        fields={ar: {name: "local"}},
        retain=[ar] if role == "assistant" else [],
    )
    with pytest.raises(ValueError, match="过期"):
        commit(act, b, old, accept=[br], fields={br: {name: "incoming"}})
    fresh = act("exchangePreview", feedback=b)
    row = fresh["rows"][1]
    assert row["status"] == "conflict" and not row["opposing"]
    assert not row["fields"][name]["parallel"]
    assert row["fields"][name]["opposing"] == [{"role": role, "value": first}]
    assert all(
        x not in json.dumps(fresh, ensure_ascii=False) for x in ("批次独有备注", a["batch"], ar)
    )
    opts = {"accept": [br], "fields": {br: {name: "incoming"}}}
    with pytest.raises(ValueError, match="冲突"):
        commit(act, b, fresh, **opts)
    commit(act, b, fresh, resolve=[br], **opts)
    assert act("exchangePreview", feedback=b)["rows"][1]["status"] == "duplicate"
    act("undo")
    assert act("exchangePreview", feedback=b)["rows"] == fresh["rows"]
    assert act("exchangePreview", feedback=a)["rows"][1]["status"] == "duplicate"
    assert all(
        "批次独有备注" not in str(frame)
        for frame in act("exchangeIssue", indices=[1], role="client")["frames"]
    )
    act("undo")
    assert act("exchangePreview", feedback=b)["rows"][1]["status"] == "review"


def test_rematch_reused_bib_two_real_packages_round_trip_without_cross_delivery(stage):
    import hashlib

    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    original, act = stage
    devices = []
    for race, person in [("预赛", "P1"), ("重赛", "P2")]:
        private = rsa.generate_private_key(public_exponent=65537, key_size=3072)
        public = private.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        label = hashlib.sha256(public).hexdigest()
        act("deviceEnroll", role="media", device=label, name="媒体席",
            pairing={"schema": "pixcull.pair.v1", "publicKey": base64.b64encode(public).decode()},
            confirm=True, scope=[race, "甲", person])
        devices.append((label, private))
    args = {
        "kind": "sport", "itemOrder": act("open")["itemOrder"], "cap": 2,
        "roster": "T1,预赛,甲,1,007,P1,1,已授权\nT2,重赛,甲,1,007,P2,1,已授权",
        "choices": "T1,1,A,P,入选,已核号,冲线,P1,\nT2,2,B,Q,入选,已核号,起跑,P2,",
    }
    before = [p.read_bytes() for p in sorted(original.glob("*.jpg"))]
    audit = []
    for i, (label, private) in enumerate(devices):
        review = act("eventReview", **args)
        task = review["tasks"][i]
        media = task["media"]
        assert task["bibRounds"] == 2 and [r["id"] for r in media["devices"]] == [label]
        assert [row["i"] for row in media["audit"]] == [i]
        params = args | {
            "task": task["key"], "checked": [row["ticket"] for row in media["audit"]],
            "device": label, "confirm": True, "stamp": review["stamp"], "indices": [i],
        }
        for change in [
            {"indices": [1 - i]}, {"device": devices[1 - i][0]},
            {"checked": [r["ticket"] for r in review["tasks"][1 - i]["media"]["audit"]]},
            {"roster": args["roster"].replace("重赛", "加赛")},
        ]:
            with pytest.raises(ValueError):
                act("eventIssue", **(params | change))
        sealed = act("eventIssue", **params)
        assert sealed["device"] == label
        key = private.decrypt(
            base64.b64decode(sealed["key"]),
            padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None),
        )
        data = json.loads(AESGCM(key).decrypt(
            base64.b64decode(sealed["nonce"]), base64.b64decode(sealed["payload"]),
            sealed["batch"].encode("ascii"),
        ))
        assert len(data["frames"]) == 1 and "private" not in str(data)
        with Image.open(io.BytesIO(base64.b64decode(data["frames"][0]["photo"]))) as photo:
            assert not photo.getexif()
            audit.append(round(photo.convert("RGB").getpixel((20, 20))[1] / 30))
    assert audit == [0, 1] and len(act("exchangeList")["batches"]) == 2
    assert [p.read_bytes() for p in sorted(original.glob("*.jpg"))] == before


def test_same_vote_different_instructions_or_regions_need_independent_resolution(stage):
    _, act = stage
    for i, (note, left) in enumerate([("请保留眼镜", 0.1), ("不要保留眼镜", 0.1), ("请保留眼镜", 0.4)]):
        pack = act("exchangeIssue", indices=[0], role="client" if i == 0 else "agency")
        frame = pack["frames"][0]
        reply = {
            "schema": "pixcull.review.v1",
            "batch": pack["batch"],
            "role": pack["role"],
            "answers": [{
                "ref": frame["ref"], "vote": "keep", "note": note,
                "region": {"frame": frame["frame"], "box": [left, 0.1, 0.9, 0.8]},
            }],
        }
        view = act("exchangePreview", feedback=reply)
        resolve = [r["ref"] for r in view["rows"] if r["status"] == "conflict"]
        commit(act, reply, view, resolve=resolve)
    entries = act("exchangeList")["inbox"]["entries"]
    ids = [r["id"] for r in entries]
    act("exchangeTriage", mode="group", targets=ids)
    for i in (1, 2):
        with pytest.raises(ValueError, match="分别处理"):
            act("exchangeTriage", mode="resolve", targets=[ids[0], ids[i]])
    assert act("exchangeList")["inbox"]["open"] == 3
    act("exchangeTriage", mode="resolve", targets=ids[:1])
    assert act("exchangeList")["inbox"]["open"] == 2
    act("undo")
    assert act("exchangeList")["inbox"]["open"] == 3
    act("exchangeTriage", mode="split", targets=ids[-1:])
    assert act("exchangeList")["inbox"]["entries"] == entries
