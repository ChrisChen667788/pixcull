import io
import json
from base64 import b64decode
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from PIL import Image

from pixcull import studio
from pixcull import studio_dispatch as d


@pytest.fixture
def desk(monkeypatch, tmp_path):
    tmp = tmp_path.resolve()
    monkeypatch.setattr(studio, "_base", lambda: tmp / "studio")
    photos = tmp / "photos"
    photos.mkdir()
    for i in range(2):
        exif = Image.Exif()
        exif[42033] = "Private serial"
        Image.new("RGB", (96, 72), "orange").save(photos / f"secret-{i}.jpg", exif=exif)
    uid = studio.create("personal", photos)
    items = studio._load(studio._project(uid) / "inventory.json")
    now = [datetime(2026, 1, 1, tzinfo=UTC)]
    monkeypatch.setattr(d, "_now", lambda: now[0])
    params = {
        "id": uid,
        "revision": 0,
        "itemOrder": studio._item_order(items),
        "indices": [0, 1],
        "order": "Private_Name",
        "channels": ["client", "social", "print"],
        "expiry": "2026-01-02T08:00:00+08:00",
        "retention": "2026-01-05T00:00:00Z",
        "advertising": False,
        "confirm": True,
        "scopes": {"private": "allow", "public": "allow", "ads": "unknown"},
    }

    def call(action, row=None, **kw):
        args = params | {"action": "dispatch" + action}
        if row:
            args.update(ticket=row["ticket"], order=row["order"])
        return studio.command(args | kw)

    return call, now, photos


def proofs(call, row):
    checks = {}
    for c in row["channels"]:
        for i in (0, 1):
            boxes = {
                "person": "absent",
                "plate": "absent",
                "address": [0.2, 0.2, 0.8, 0.8] if c == "social" else "absent",
            }
            proof = call("Proof", row, channel=c, index=i, boxes=boxes)
            assert (proof["before"] == proof["after"]) == (c != "social")
            assert not Image.open(io.BytesIO(b64decode(proof["after"]))).getexif()
            checks[f"{c}-{i}"] = {"stamp": proof["stamp"], "boxes": boxes}
    return checks


def test_channel_receipts_isolated_and_revocation_during_review(desk):
    call, now, photos = desk
    before = [p.read_bytes() for p in photos.iterdir()]
    unknown = call("Create", advertising=True)
    assert "广告" in unknown["blocked"]
    with pytest.raises(ValueError):
        call("Generate", unknown, checks={})
    row = call("Create", order="Client2")
    checks = proofs(call, row)
    with pytest.raises(ValueError, match="区域"):
        call("Generate", row, checks=checks | {"social-0": checks["client-0"]})
    sent = call("Generate", row, checks=checks)
    assert before == [p.read_bytes() for p in photos.iterdir()]
    folder = Path(sent["directory"])
    assert not any("secret" in x.name for x in folder.rglob("*"))
    assert call("Audit", sent)["differences"] == []
    assert call("Audit", sent)["distributed"] == []
    with pytest.raises(ValueError):
        call("Record", sent, mode="received", channels=["client"], evidence="001")
    handed = call("Record", sent, mode="handoff", channels=["social"], evidence="NameHidden")
    with pytest.raises(ValueError):
        call("Record", handed, mode="received", channels=["social"], evidence="")
    receipt = call("Record", handed, mode="received", channels=["social"], evidence="NameHidden")
    revoked = call("Record", receipt, mode="revoke")
    report = call("Audit", revoked)
    assert report["distributed"] == ["social"] and "social" in report["withdrawalDraft"]
    assert all(
        k not in json.dumps(report) for k in (str(folder), "Client2", "NameHidden", "secret")
    )
    (folder / "social.zip").write_bytes((folder / "print.zip").read_bytes())
    assert call("Audit", revoked)["differences"] == ["social"]
    another = call("Create", order="Client3")
    current = call("Record", another, mode="revoke")
    for ticket in (another, current):
        with pytest.raises(ValueError):
            call("Generate", ticket, checks=checks)
    assert len(list(folder.parent.glob("dispatch-*"))) == 1


def test_expiry_timezone_retention_and_hold_guards(desk):
    call, now, photos = desk
    with pytest.raises(ValueError, match="时区"):
        call("Create", expiry="2026-12-31T12:00:00")
    row = call("Create", channels=["client"])
    generated = call("Generate", row, checks=proofs(call, row))
    root = Path(generated["directory"])
    held = call("Record", generated, mode="hold", enabled=True)
    now[0] += timedelta(days=1)
    assert "已到期" in call("List")["orders"][0]["blocked"]
    with pytest.raises(ValueError):
        call("Record", held, mode="handoff", channels=["client"], evidence="123")
    now[0] += timedelta(days=4)
    with pytest.raises(ValueError):
        call("Record", held, mode="quarantine")
    assert root.exists()
    free = call("Record", held, mode="hold", enabled=False)
    blocked = call("Record", free, mode="complaint", enabled=True)
    assert not blocked["quarantine"]
    allowed = call("Record", blocked, mode="complaint", enabled=False)
    assert allowed["quarantine"]
    with pytest.raises(ValueError, match="隔离影响"):
        call("Record", allowed, mode="quarantine")
    impact = call("Impact", allowed)
    assert impact["eligible"] and not impact["held"]
    result = call("Record", allowed, mode="quarantine", impact=impact["confirmation"])
    assert not root.exists() and call("Audit", result)["differences"] == []
    assert len(list(photos.iterdir())) == 2


def test_dispatch_must_recheck_scope_before_publication(desk, monkeypatch):
    call, now, photos = desk
    row = call("Create", channels=["client"])
    with pytest.raises(ValueError):
        call("Proof", row, channel="client", index=0, boxes={})
    with pytest.raises(ValueError):
        call("Proof", row, channel="client", indices=[1], index=1, boxes={})
    checks = proofs(call, row)
    verified = d._verified

    def revoke(*args):
        call("Record", row, mode="revoke")
        return verified(*args)

    monkeypatch.setattr(d, "_verified", revoke)
    with pytest.raises(ValueError, match="未生成"):
        call("Generate", row, checks=checks)
    assert call("List")["orders"][0]["batch"] is None


def test_new_order_same_timestamp_cannot_adopt_withdrawn_previews(desk):
    call, now, photos = desk
    old = call("Create", channels=["social"])
    previous = proofs(call, old)
    call("Record", old, mode="revoke")
    fresh = call("Create", order="Replacement", channels=["social"])
    with pytest.raises(ValueError, match="重验"):
        call("Generate", fresh, checks=previous)
    assert not list(photos.parent.glob("studio/*/dispatch-*"))
    current = proofs(call, fresh)
    assert previous["social-0"]["stamp"] != current["social-0"]["stamp"]
    call("Generate", fresh, checks=current)


def test_masks_cover_multiple_people_and_plates_with_full_size_and_thumbnail_checks(
    desk, monkeypatch
):
    call, now, photos = desk
    row = call("Create")
    before = [p.read_bytes() for p in sorted(photos.iterdir())]
    checks = proofs(call, row)
    regions = {
        "person": [[0.05, 0.04, 0.3, 0.45], [0.64, 0.5, 0.96, 0.93]],
        "plate": [[0.13, 0.65, 0.33, 0.85]],
        "address": "absent",
    }
    guide = call("Guide", row, channel="social", index=0)
    assert guide["size"] == [96, 72] and "stamp" not in guide and "after" not in guide
    check = call("Proof", row, channel="social", index=0, boxes=regions)
    assert guide["before"] == check["before"] != check["after"]
    checks["social-0"] = {"boxes": regions, "stamp": check["stamp"]}
    digests = []
    original = d.digest

    def count(path):
        if path.parent == photos:
            digests.append(path.name)
        return original(path)

    monkeypatch.setattr(d, "digest", count)
    result = call("Generate", row, checks=checks)
    assert len(digests) == 2
    root = Path(result["directory"])
    for name in ("social-001.jpg", "social-001-small.jpg"):
        with Image.open(root / "social" / name) as image:
            assert all(max(image.getpixel(x)) < 24 for x in [(15, 18), (76, 50), (22, 54)])
            assert image.getpixel((45, 34))[0] > 225
    for kind in ("print", "client"):
        with Image.open(root / kind / (kind + "-001.jpg")) as image:
            assert image.getpixel((15, 18))[0] > 225
    assert [p.read_bytes() for p in sorted(photos.iterdir())] == before


@pytest.mark.parametrize(
    "bad",
    [
        [],
        [[]],
        False,
        ["absent"],
        [0, 0, True, 1],
        [0.6, 0, 0.6, 1],
        [[0, 0, 1, 1], None],
        [[0, 0, 1, 1]] * 2,
        [[0, 0, 1, 1]] * 33,
    ],
)
def test_unsafe_masks_never_pass_as_absent(desk, bad):
    call, _, _ = desk
    row = call("Create")
    with pytest.raises(ValueError, match="遮挡"):
        call(
            "Proof",
            row,
            index=0,
            channel="client",
            boxes={"person": bad, "plate": "absent", "address": "absent"},
        )


def test_revoke_during_review_stops_further_decodes_and_rejects_guide(desk, monkeypatch):
    call, _, photos = desk
    row = call("Create")
    checks = proofs(call, row)
    rendered = []
    render = d.studio_edit._decode

    def revoke(*args):
        rendered.append(1)
        if len(rendered) == 1:
            call("Record", row, mode="revoke")
        return render(*args)

    monkeypatch.setattr(d.studio_edit, "_decode", revoke)
    with pytest.raises(ValueError, match="授权"):
        call("Generate", row, checks=checks)
    assert len(rendered) == 1
    assert not list(photos.parent.glob("studio/*/.delivery-*"))
    revoked = call("List")["orders"][0]
    for candidate in (row, revoked):
        with pytest.raises(ValueError):
            call("Guide", candidate, index=0, channel="client")
    assert len(rendered) == 1


def test_dispatch_stops_on_pressure_removes_temp_and_manual_retry_is_clean(desk, monkeypatch):
    call, _, photos = desk
    for i in range(2, 8):
        Image.new("RGB", (32, 24), "teal").save(photos / f"part-{i}.jpg")
    uid = studio.create("personal", photos, fresh=True)
    items = studio._load(studio._project(uid) / "inventory.json")
    scope = {"id": uid, "indices": list(range(8)), "itemOrder": studio._item_order(items)}
    row = call("Create", **scope, channels=["client"])
    boxes = {"person": "absent", "plate": "absent", "address": "absent"}
    checks = {}
    for i in range(8):
        result = call("Proof", row, **scope, index=i, channel="client", boxes=boxes)
        checks[f"client-{i}"] = {"stamp": result["stamp"], "boxes": boxes}
    rendered = []
    render = d.studio_edit._decode

    def count(*args):
        rendered.append(1)
        return render(*args)

    monkeypatch.setattr(d.studio_edit, "_decode", count)
    monkeypatch.setattr(studio, "_analysis_pause", lambda p: "load" if len(rendered) >= 2 else None)
    with pytest.raises(ValueError, match="系统资源紧张"):
        call("Generate", row, **scope, checks=checks)
    assert len(rendered) == 2 and not list(studio._project(uid).glob(".delivery-*"))
    assert call("List", **scope)["orders"][0]["batch"] is None
    monkeypatch.setattr(studio, "_analysis_pause", lambda p: None)
    assert call("Generate", row, **scope, checks=checks)["count"] == 8


def test_order_impact_excludes_originals_holds_and_compares_actual_files(desk):
    call, now, photos = desk
    row = call("Create")
    sent = call("Generate", row, checks=proofs(call, row))
    root = Path(sent["directory"])
    impact = call("Impact", sent)
    assert not impact["eligible"] and impact["total"] == {
        "images": 6,
        "thumbs": 6,
        "archives": 3,
        "bytes": sum(p.stat().st_size for p in root.rglob("*") if p.is_file()),
    }
    with pytest.raises(ValueError):
        call("Record", sent, mode="quarantine", impact=impact["confirmation"])
    now[0] += timedelta(days=6)
    held = call("Record", sent, mode="hold", enabled=True)
    complaint = call("Record", held, mode="complaint", enabled=True)
    assert call("Impact", complaint)["held"] == ["hold", "complaint"]
    released = call("Record", complaint, mode="hold", enabled=False)
    assert call("Impact", released)["held"] == ["complaint"]
    ok = call("Record", released, mode="complaint", enabled=False)
    with pytest.raises(ValueError):
        call("Record", ok, mode="quarantine", impact=impact["confirmation"])
    updated = call("Impact", ok)
    file = root / "client.zip"
    file.write_bytes(file.read_bytes())
    with pytest.raises(ValueError, match="隔离影响"):
        call("Record", ok, mode="quarantine", impact=updated["confirmation"])
    extra = root / "outside"
    extra.symlink_to(photos)
    with pytest.raises(ValueError, match="额外"):
        call("Impact", ok)
    assert root.exists() and len(list(photos.iterdir())) == 2


def test_third_party_offline_audit_reports_exact_differences_without_private_paths(
    desk, tmp_path, capsys
):
    import zipfile

    from pixcull import dispatch_verify as verifier

    call, _, photos = desk
    row = call("Create")
    sent = call("Generate", row, checks=proofs(call, row))
    root = Path(sent["directory"])
    handed = call("Record", sent, mode="handoff", channels=["client"], evidence="sensitive-number")
    report = call("Audit", handed)
    path = tmp_path / "audit.json"
    path.write_text(json.dumps(report))
    assert not any(
        key in path.read_text()
        for key in [
            str(photos),
            "secret",
            "Private",
            "sensitive-number",
            "grant",
            "identity",
            "ticket",
        ]
    )
    assert verifier.main([str(path), str(root)]) == 0
    assert verifier.main([str(path), str(root / "social.zip"), "--channel", "social"]) == 0
    assert verifier.main([str(path), str(root / "client.zip"), "--channel", "social"]) == 1
    assert verifier.verify(report, root)["results"]["client"]["matches"] == {
        "expectedPairs": 2,
        "zipMembers": 4,
        "image": 2,
        "thumb": 2,
    }
    with zipfile.ZipFile(root / "social.zip", "a") as archive:
        archive.writestr("../private-house.txt", b"ignore")
    (root / "client" / "client-001.jpg").unlink()
    (root / "print" / "print-002-small.jpg").write_bytes(b"wrong")
    assert verifier.main([str(path), str(root)]) == 1
    delta = call("Audit", handed)
    assert set(delta["differences"]) == set(report["channels"])
    assert "folder.1.image.changedOrMissing" in delta["results"]["client"]["issues"]
    assert "folder.2.thumb.changedOrMissing" in delta["results"]["print"]["issues"]
    assert "zip.inventory" in delta["results"]["social"]["issues"]
    assert not (root.parent / "private-house.txt").exists()
    assert "private-house" not in json.dumps(delta)
    assert str(photos) not in capsys.readouterr().out
    for data in (dict(report, channels={"social": 2}), dict(report, expected={"../bad": {}})):
        path.write_text(json.dumps(data))
        assert verifier.main([str(path), str(root)]) == 2


def test_verification_pressure_does_not_turn_into_a_corrupt_file_warning(desk, monkeypatch):
    from contextlib import contextmanager

    call, _, photos = desk
    order = call("Create", channels=["client"])
    checks = proofs(call, order)
    lane = d._lane

    @contextmanager
    def pause():
        raise ValueError("系统资源紧张，已取消渠道交付")
        yield

    monkeypatch.setattr(
        d, "_lane", lambda p, f, n: lane(p, f, n) if not getattr(pause, "done", False) else pause
    )
    render = d._photo

    def tracking(*args, **kw):
        pause.done = True
        return render(*args, **kw)

    monkeypatch.setattr(d, "_photo", tracking)
    with pytest.raises(ValueError, match="系统资源紧张"):
        call("Generate", order, checks=checks)
    assert call("List")["orders"][0]["batch"] is None
    assert not list(photos.parent.glob("studio/*/dispatch-*"))


def test_no_handoff_if_expiry_occurs_while_verifying_the_zip(desk, monkeypatch):
    call, now, _ = desk
    row = call("Create", channels=["social"])
    sent = call("Generate", row, checks=proofs(call, row))
    verified = d._verified

    def expires(*args):
        differences = verified(*args)
        now[0] += timedelta(days=2)
        return differences

    monkeypatch.setattr(d, "_verified", expires)
    with pytest.raises(ValueError, match="授权"):
        call("Record", sent, mode="handoff", evidence="local", channels=["social"])
    assert call("Audit", sent)["distributed"] == []


def test_independent_cli_accepts_only_the_reported_generation(desk, tmp_path):
    import subprocess
    import sys

    from pixcull import dispatch_verify

    call, _, photos = desk
    c = call("Create", channels=["social"])
    old = call("Generate", c, checks=proofs(call, c))
    call("Record", old, mode="revoke")
    new = call("Create", channels=["social"], order="Other")
    current = proofs(call, new)
    covered = {
        "person": [[0, 0, 0.45, 0.45], [0.53, 0.53, 0.95, 0.95]],
        "plate": "absent",
        "address": "absent",
    }
    current["social-0"] = {
        "boxes": covered,
        "stamp": call("Proof", new, channel="social", index=0, boxes=covered)["stamp"],
    }
    ready = call("Generate", new, checks=current)
    report = call("Audit", ready)
    assert report["batch"] != old["batch"]["id"]
    for k in ("nameHash", "thumbHash"):
        assert ready["batch"]["files"]["social"][0][k] != old["batch"]["files"]["social"][0][k]
    audit = tmp_path / "order.json"
    audit.write_text(json.dumps(report))

    def verify(folder):
        return subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                str(Path(dispatch_verify.__file__).resolve()),
                str(audit),
                str(Path(folder) / "social.zip"),
                "--channel",
                "social",
            ],
            check=False,
            capture_output=True,
            text=True,
            cwd=tmp_path,
            timeout=15,
        )

    passed = verify(ready["directory"])
    assert (
        passed.returncode == 0
        and not passed.stderr
        and json.loads(passed.stdout)["differences"] == []
    )
    wrong = verify(old["directory"])
    assert (
        wrong.returncode == 1
        and "zip.1.thumb.changed" in wrong.stdout
        and "Private" not in wrong.stdout
    )
    assert not any(p.name.endswith(".xmp") for p in photos.iterdir())


@pytest.mark.parametrize(
    "width,sides", [(413, [128, 256, 640]), (413, [413, 650, 870]), (3200, [1440, 3000, 6000])]
)
def test_shipping_renderer_reuses_decode_but_never_adjusted_pixels(
    tmp_path, monkeypatch, width, sides
):
    import numpy as np

    from pixcull import studio_edit

    raw = tmp_path / "synthetic.png"
    pixels = np.random.default_rng(178).integers(16, 245, (220, width, 3), dtype=np.uint8)
    Image.fromarray(pixels).save(raw)
    before = raw.read_bytes()
    mask = {
        "tool": "dodge",
        "x": 0.51,
        "y": 0.48,
        "rx": 0.27,
        "ry": 0.13,
        "feather": 0.4,
        "amount": 40,
    }
    recipe = {"rotate": 1, "exposure": 0.25, "temperature": 14, "sharpness": 20, "masks": [mask]}
    baseline = [studio_edit.render(raw, recipe, side) for side in sides]
    decoded = []
    original = studio_edit._decode

    def read(path):
        decoded.append(path)
        return original(path)

    monkeypatch.setattr(studio_edit, "_decode", read)
    for expected, actual in zip(
        baseline, studio_edit.render_channels(raw, recipe, sides), strict=True
    ):
        assert expected.size == actual.size and expected.tobytes() == actual.tobytes()
    assert decoded == [raw] and raw.read_bytes() == before
    with pytest.raises(ValueError):
        list(studio_edit.render_channels(raw, recipe, sides[::-1]))


def test_archive_verification_rejects_byte_changes_even_if_jpeg_members_match(desk):
    import zipfile

    call, _, _ = desk
    row = call("Create", channels=["client"])
    ready = call("Generate", row, checks=proofs(call, row))
    with zipfile.ZipFile(Path(ready["directory"]) / "client.zip", "a") as z:
        z.comment = b"unexpected"
    assert call("Audit", ready)["results"]["client"]["issues"] == ["zip.bytes"]
    with pytest.raises(ValueError, match="授权或输出异常"):
        call("Record", ready, mode="handoff", channels=["client"], evidence="local")
