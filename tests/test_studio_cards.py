"""Card inventory checks must work without opening a project or writing a photo."""

import os
import shutil

import pytest
from PIL import Image

from pixcull import studio, studio_cards


def _photo(path, i):
    path.parent.mkdir(parents=True, exist_ok=True)
    exif = Image.Exif()
    exif[42033] = "confidential-serial"
    exif[306] = "2026:03:31 23:59:59" if i == 0 else "2026:04:01 00:00:01"
    exif[36880] = "+09:00"
    exif[36881] = "+09:00"
    Image.new("RGB", (64, 48), (i * 15, 20, 75)).save(path, exif=exif)
    os.utime(path, (1700000000, 1700000000))


def _pre(root, **params):
    return studio.command({"action": "cardPreflight", "folder": str(root), "start": 0, **params})


@pytest.fixture
def deck(tmp_path, monkeypatch):
    monkeypatch.setattr(studio, "_base", lambda: tmp_path / "studio")
    root = tmp_path / "cards"
    _photo(root / "a/IMG_9999.jpg", 0)
    _photo(root / "a/IMG_0001.jpg", 1)
    shutil.copytree(root / "a", root / "b")
    _photo(root / "c/IMG_0001.jpg", 2)
    _photo(root / "unknown.jpg", 3)
    return root


def test_preflight_before_project_cross_day_mirror_and_same_name(deck):
    result = _pre(deck)
    assert not studio._base().exists()
    report = result["report"]
    assert report["twins"] == [["a", "b"]]
    assert report["conflicts"] == [[1, 3, 5]]
    assert report["unassigned"] == [0]
    assert report["copies"] == [[1, 3], [2, 4]]
    groups = [r["contentGroup"] for r in report["files"]]
    assert groups[1] == groups[3] and groups[1] != groups[5]
    assert report["files"][1]["sequence"] == "0001"
    assert report["files"][2]["clock"].endswith("23:59:59")
    assert report["files"][1]["zone"] == "+09:00"
    assert str(deck) not in str(report) and "confidential" not in str(report)
    assert "digest" not in str(report) and "signature" not in str(report)
    key = result["ticket"]
    uid = studio.create("personal", deck, preflight=key)
    assert uid == studio.create("personal", deck, preflight=key)
    _photo(deck / "added.jpg", 4)
    with pytest.raises(ValueError, match="清单"):
        studio.create("personal", deck, preflight=key)
    new = _pre(deck)["ticket"]
    with pytest.raises(ValueError, match="另建项目"):
        studio.create("personal", deck, preflight=new)
    assert studio.create("personal", deck, fresh=True, preflight=new) != uid


def test_preflight_partial_mirror_unverified_transfer_and_raw_pairs(deck):
    shutil.copy2(deck / "b/IMG_0001.jpg", deck / "b/extra.jpg")
    (deck / "a/blank.jpg").touch()
    result = _pre(deck)
    assert not result["report"]["twins"] and result["report"]["pending"]
    with pytest.raises(ValueError, match="待核"):
        studio.create("personal", deck, preflight=result["ticket"])
    rows = [
        {"i": i, "state": "ready", "digest": str(i), "name": name, "card": name[0], "raw": i == 0}
        for i, name in enumerate(["a/9.CR3", "a/9.jpg", "b/9.jpg"])
    ]
    assert studio_cards._report(rows)["pairs"] == [[0, 1]]


def test_card_resume_rejects_old_progress_and_changed_inventory(deck):
    for i in range(16):
        _photo(deck / f"extra/{i}.jpg", i)
    start = _pre(deck)
    assert start["next"] == 16 and "report" not in start
    key = start["ticket"]
    with pytest.raises(ValueError, match="进度"):
        _pre(deck, ticket=key, start=15)
    with pytest.raises(ValueError, match="预检"):
        studio.create("personal", deck, preflight=key)
    assert len(_pre(deck, ticket=key, start=16)["report"]["files"]) == 22
    check = _pre(deck)
    _photo(deck / "more.jpg", 6)
    with pytest.raises(ValueError, match="变化"):
        _pre(deck, ticket=check["ticket"], start=16)
    assert not studio._base().exists()


def test_preflight_rejects_wrong_profile_expired_ticket_and_same_mtime_swap(deck, monkeypatch):
    key = _pre(deck)["ticket"]
    with pytest.raises(ValueError, match="目录"):
        _pre(deck / "a", ticket=key)
    with monkeypatch.context() as m:
        m.setattr(studio, "_base", lambda: deck.parent / "other")
        with pytest.raises(ValueError, match="过期"):
            studio.create("personal", deck, preflight=key)
    path = deck / "a/IMG_0001.jpg"
    replaced = path.with_suffix(".old")
    path.rename(replaced)
    shutil.copy2(replaced, path)
    with pytest.raises(ValueError, match="变化"):
        studio.create("personal", deck, preflight=key)
    studio_cards._checks[key].updated -= 1201
    with pytest.raises(ValueError, match="过期"):
        studio.create("personal", deck, preflight=key)
    assert not studio._base().exists()


def _saved(deck):
    for i in range(16):
        _photo(deck / f"extra/{i}.jpg", i)
    step = _pre(deck)
    assert _pre(deck, operation="save", ticket=step["ticket"], start=16) == {
        "saved": 16,
        "total": 22,
    }
    return step


def test_resume_after_restart_only_hashes_unfinished_files(deck, monkeypatch):
    step = _saved(deck)
    cache = studio._base() / ".card-pauses.sqlite3"
    data = cache.read_bytes()
    for text in ("IMG_0001", str(deck), "confidential", "2026:03:31", step["ticket"]):
        assert text.encode() not in data
    assert cache.stat().st_mode & 0o077 == 0
    studio_cards._checks.pop(step["ticket"])
    calls = []
    original = studio_cards.camera.digest

    def count(path):
        calls.append(path)
        return original(path)

    monkeypatch.setattr(studio_cards.camera, "digest", count)
    saved = _pre(deck, operation="restore")
    assert saved["reused"] == 16 and not calls and "report" not in saved
    assert saved["ticket"] != step["ticket"]
    done = _pre(deck, ticket=saved["ticket"], start=16)
    assert len(calls) == 6 and done["reused"] == 16 and not done["report"]["pending"]
    with pytest.raises(ValueError, match="没有可恢复"):
        _pre(deck, operation="restore")
    fresh = _pre(deck)
    assert done["report"] == _pre(deck, ticket=fresh["ticket"], start=16)["report"]
    assert studio.create("personal", deck, preflight=saved["ticket"])


def test_checkpoint_newer_window_and_profile_cannot_be_clobbered(deck, monkeypatch):
    old = _saved(deck)
    with monkeypatch.context() as other:
        other.setattr(studio, "_base", lambda: deck.parent / "other")
        with pytest.raises(ValueError, match="没有可恢复"):
            _pre(deck, operation="restore")
    concurrent = _pre(deck)
    with pytest.raises(ValueError, match="已有"):
        _pre(deck, operation="save", ticket=concurrent["ticket"], start=16)
    latest = _pre(deck, operation="restore")
    _pre(deck, operation="save", ticket=latest["ticket"], start=16)
    assert _pre(deck, ticket=old["ticket"], start=16)["report"]
    assert _pre(deck, operation="restore")["reused"] == 16
    assert _pre(deck, operation="forget")["deleted"]
    assert not _pre(deck, operation="forget")["deleted"]
    with pytest.raises(ValueError, match="没有可恢复"):
        _pre(deck, operation="restore")


@pytest.mark.parametrize("change", ["expired", "broken", "replaced", "added"])
def test_changed_or_expired_pause_never_silently_resumes(deck, change, monkeypatch):
    import sqlite3
    import time
    from contextlib import closing

    _saved(deck)
    if change == "broken":
        with closing(sqlite3.connect(studio._base() / ".card-pauses.sqlite3")) as db:
            db.execute("UPDATE pauses SET payload=zeroblob(1024)")
            db.commit()
    elif change == "expired":
        now = time.time()
        monkeypatch.setattr(time, "time", lambda: now + 86405)
    elif change == "replaced":
        path = deck / "a/IMG_0001.jpg"
        copy = path.with_suffix(".tmp")
        shutil.copy2(path, copy)
        copy.replace(path)
    else:
        _photo(deck / "added.jpg", 2)
    with pytest.raises(ValueError, match="过期|损坏|变化"):
        _pre(deck, operation="restore")
    assert not list(studio._base().glob("*/state.json"))
    assert _pre(deck, operation="forget")["deleted"]


def test_card_pause_never_writes_in_source_or_follows_cache_symlink(deck, monkeypatch):
    for i in range(16):
        _photo(deck / f"extra/{i}.jpg", i)
    with monkeypatch.context() as other:
        other.setattr(studio, "_base", lambda: deck / "cache")
        check = _pre(deck)
        with pytest.raises(ValueError, match="独立"):
            _pre(deck, operation="save", ticket=check["ticket"], start=16)
        assert not (deck / "cache").exists()
    studio._base().mkdir()
    target = deck.parent / "other"
    (studio._base() / ".card-pauses.sqlite3").symlink_to(target)
    check = _pre(deck)
    with pytest.raises(ValueError, match="独立"):
        _pre(deck, operation="save", ticket=check["ticket"], start=16)
    assert not target.exists()


def test_rechecking_prefix_cannot_shorten_progress_and_pending_files_cannot_be_saved(deck):
    for i in range(32):
        _photo(deck / f"set/{i}.jpg", i % 10)
    first = _pre(deck)
    second = _pre(deck, ticket=first["ticket"], start=16)
    assert _pre(deck, operation="save", ticket=second["ticket"], start=32)["saved"] == 32
    early = _pre(deck, operation="restore")
    assert early["next"] == 16 and early["savedCount"] == 32
    with pytest.raises(ValueError, match="重核"):
        _pre(deck, operation="save", ticket=early["ticket"], start=16)
    another = _pre(deck, operation="restore")
    assert another["savedCount"] == 32
    assert _pre(deck, operation="forget")["deleted"]
    (deck / "000.jpg").touch()
    step = _pre(deck)
    with pytest.raises(ValueError, match="待核"):
        _pre(deck, operation="save", ticket=step["ticket"], start=16)


def test_card_checkpoint_failure_does_not_prevent_memory_resume(deck, monkeypatch):
    for i in range(16):
        _photo(deck / f"extra/{i}.jpg", i)
    step = _pre(deck)
    with monkeypatch.context() as m:

        def disk_full(*args, **kwargs):
            raise OSError("private metadata")

        m.setattr(studio_cards.sqlite3, "connect", disk_full)
        with pytest.raises(ValueError, match="空间") as error:
            _pre(deck, operation="save", ticket=step["ticket"], start=16)
        assert "private" not in str(error.value)
    assert _pre(deck, start=16, ticket=step["ticket"])["report"]


def test_volume_probe_is_mount_scoped_private_and_fails_closed(deck, monkeypatch):
    import plistlib
    import subprocess
    from types import SimpleNamespace

    raw_id = "11223344-ABCD-1234-AAAA-0123456789ab"
    info = {
        "MountPoint": str(deck),
        "VolumeUUID": raw_id,
        "BusProtocol": "Secure Digital",
        "ReaderSerial": "never-return",
    }

    def run(cmd, **options):
        assert cmd == ["/usr/sbin/diskutil", "info", "-plist", str(deck)]
        assert options["timeout"] == 2 and options["stdin"] == subprocess.DEVNULL
        return SimpleNamespace(stdout=plistlib.dumps(info))

    monkeypatch.setattr(subprocess, "run", run)
    owner = studio._base()
    kind, code = studio_cards._volume_info(deck, owner)
    assert kind == "sd" and len(code) == 64 and raw_id not in code
    assert studio_cards._volume_info(deck, owner.parent)[1] != code
    info["BusProtocol"] = "USB"
    assert studio_cards._volume_info(deck, owner) == ("volume", code)
    for value in ("", "bad", 1, "00000000-0000-0000-0000-000000000000"):
        info["VolumeUUID"] = value
        assert studio_cards._volume_info(deck, owner) is None
    info.update(VolumeUUID=raw_id, MountPoint=str(deck.parent))
    assert studio_cards._volume_info(deck, owner) is None

    calls = []

    def slow(cmd, **options):
        calls.append(cmd)
        if len(calls) == 1:
            raise subprocess.TimeoutExpired("diskutil", 2)
        return run(cmd, **options)

    info["MountPoint"] = str(deck)
    monkeypatch.setattr(subprocess, "run", slow)
    assert studio_cards._volume_info(deck, owner) == ("volume", code)
    assert len(calls) == 2

    def timeout(*args, **kwargs):
        calls.append(args)
        raise subprocess.TimeoutExpired("diskutil", 2)

    calls.clear()
    monkeypatch.setattr(subprocess, "run", timeout)
    assert studio_cards._volume_info(deck, owner) is None and len(calls) == 2

    def malformed(*args, **kwargs):
        calls.append(args)
        return SimpleNamespace(stdout=b"<?xml broken")

    calls.clear()
    monkeypatch.setattr(subprocess, "run", malformed)
    assert studio_cards._volume_info(deck, owner) is None and len(calls) == 1


def test_mount_changed_while_waiting_for_volume_never_reuses_identity(monkeypatch):
    from types import SimpleNamespace

    before = SimpleNamespace(st_dev=8, st_ino=10)
    after = SimpleNamespace(st_dev=8, st_ino=11)
    reads = iter((before, after))
    root = SimpleNamespace(parts=("/", "Volumes", "card", "DCIM"), stat=lambda: next(reads))
    mount = SimpleNamespace(is_mount=lambda: True, stat=lambda: before)
    monkeypatch.setattr(studio_cards, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(studio_cards, "Path", lambda *_: mount)
    monkeypatch.setattr(studio_cards, "_volume_info", lambda *_: ("volume", "new"))
    with pytest.raises(ValueError, match="核查期间"):
        studio_cards._medium(root, studio._base())


def _mock_volume(root, monkeypatch, code):
    st = root.stat()
    medium = studio_cards._Medium((st.st_dev, st.st_ino), "sd" if code else "unknown", code)
    monkeypatch.setattr(studio_cards, "_medium", lambda folder, owner: medium)


def test_volume_replacement_with_same_short_code_blocks_open_and_rescan(deck, monkeypatch):
    _mock_volume(deck, monkeypatch, "aaaa9999" + "0" * 56)
    first = _pre(deck)
    assert first["medium"] == {"kind": "sd", "code": "AAAA9999"}
    assert "0" * 56 not in str(first)
    uid = studio.create("personal", deck, preflight=first["ticket"])
    assert studio.create("personal", deck) == uid
    _mock_volume(deck, monkeypatch, "aaaa9999" + "b" * 56)
    with pytest.raises(ValueError, match="存储卷"):
        studio.create("personal", deck, preflight=first["ticket"])
    with pytest.raises(ValueError, match="存储卷"):
        studio.create("personal", deck)
    with pytest.raises(ValueError, match="存储卷"):
        studio.command({"action": "rescan", "id": uid, "revision": 0})
    with pytest.raises(studio.CardProjectConflictError):
        studio.create("personal", deck, preflight=_pre(deck)["ticket"])
    assert studio.command({"action": "open", "id": uid})["revision"] == 0


def test_saved_pause_rejects_unconfirmed_or_different_volume(deck, monkeypatch):
    _mock_volume(deck, monkeypatch, "0" * 64)
    old = _saved(deck)
    _mock_volume(deck, monkeypatch, "1" * 64)
    with pytest.raises(ValueError, match="存储卷"):
        _pre(deck, operation="restore")
    with pytest.raises(ValueError, match="存储卷"):
        _pre(deck, start=16, ticket=old["ticket"])
    _mock_volume(deck, monkeypatch, None)
    with pytest.raises(ValueError, match="无法确认"):
        _pre(deck, operation="restore")
    current = _pre(deck)
    with pytest.raises(ValueError, match="无法确认"):
        _pre(deck, operation="save", start=16, ticket=current["ticket"])
    assert _pre(deck, start=16, ticket=current["ticket"])["report"]


def test_checked_project_stays_bound_after_import_and_rescan(deck):
    uid = studio.create("personal", deck, preflight=_pre(deck)["ticket"])
    _photo(deck / "new.jpg", 9)
    latest = studio.command({"action": "rescan", "id": uid, "revision": 0})
    assert latest["total"] == 7 and latest["revision"] == 1
    assert "sourceStamp" not in str(latest)
    path = studio.source_for(uid, 6)
    assert path.name == "new.jpg"
    clone = path.with_suffix(".tmp")
    shutil.copy2(path, clone)
    clone.replace(path)
    with pytest.raises(ValueError, match="预检"):
        studio.source_for(uid, 6)
    with pytest.raises(ValueError, match="预检"):
        studio.create("personal", deck)
    with pytest.raises(ValueError, match="移动或替换"):
        studio.command({"action": "rescan", "id": uid, "revision": 1})
    fresh = _pre(deck)
    with pytest.raises(studio.CardProjectConflictError):
        studio.create("personal", deck, preflight=fresh["ticket"])
    newer = studio.create("personal", deck, preflight=fresh["ticket"], fresh=True)
    assert newer != uid and not studio.command({"action": "open", "id": newer})["revision"]


def test_preflight_never_silently_upgrades_legacy_decisions(deck):
    old = studio.create("personal", deck)
    studio.command({"action": "manual", "id": old, "indices": [0], "revision": 0, "value": "keep"})
    fresh = _pre(deck)
    with pytest.raises(studio.CardProjectConflictError):
        studio.create("personal", deck, preflight=fresh["ticket"])
    uid = studio.create("personal", deck, fresh=True, preflight=fresh["ticket"])
    assert studio.command({"action": "open", "id": uid})["rows"][0]["manual"] is None
    assert studio.command({"action": "open", "id": old})["rows"][0]["manual"] == "keep"


def _copy_session(src, main, backup=""):
    ticket = _pre(src)["ticket"]
    data = {
        "folder": str(src),
        "ticket": ticket,
        "roll": "A1",
        "camera": "North",
        "main": str(main),
        "backup": str(backup),
    }

    def send(action, **args):
        return studio.command({"action": "ingest" + action, **data, **args})

    plan = send("Plan")
    data.update(stamp=plan["stamp"])
    return plan, send


def test_ingest_source_readonly_three_interruptions_and_integrity(deck, tmp_path):
    from pathlib import Path

    from pixcull import studio_ingest

    xmp = deck / "a" / "IMG_0001.XMP"
    xmp.write_bytes(b"<private/>")
    (deck / "b" / "IMG_9999.jpg.pp3").write_text("test")
    (deck / "a" / "other.xmp").write_text("skip")
    initial = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in deck.rglob("*") if p.is_file()}
    main, backup = tmp_path / "main", tmp_path / "backup"
    main.mkdir()
    backup.mkdir()
    plan, send = _copy_session(deck, main, backup)
    assert not list(main.iterdir()) and not list(backup.iterdir())
    assert plan["companions"] == 2 and plan["count"] == 8 and not plan["dual"]
    with pytest.raises(ValueError, match="确认"):
        send("Step", role="main", done=0)
    for n in range(3):
        send("Step", role="main", confirm=True, done=n)
        studio_ingest._PLANS.clear()
        plan, send = _copy_session(deck, main, backup)
        assert plan["targets"][0]["done"] == n + 1
    for index, role in enumerate(("main", "backup")):
        for n in range(plan["targets"][index]["done"], plan["count"]):
            result = send("Step", role=role, confirm=True, done=n)
        assert result["targets"][index]["verified"] is False
        result = send("Verify", role=role, confirm=True)
        assert result["targets"][index]["verified"] is True
    assert not result["dual"] and not result["separate"]
    dest = Path(result["targets"][0]["directory"])
    assert (dest / "media" / xmp.relative_to(deck)).read_bytes() == xmp.read_bytes()
    assert not (dest / "media/a/other.xmp").exists()
    assert str(deck) not in (dest / "verified.json").read_text()
    backup.rename(tmp_path / "gone")
    status = send("Status")
    assert status["targets"][0]["verified"] and not status["targets"][1]["ready"]
    copy = dest / "media/a/IMG_0001.jpg"
    data = copy.read_bytes()
    copy.write_bytes(bytes([data[0] ^ 1]) + data[1:])
    assert not send("Status")["targets"][0]["verified"]
    with pytest.raises(ValueError, match="IMG_0001"):
        send("Verify", role="main", confirm=True)
    assert {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in initial} == initial


def test_ingest_separate_free_space_and_source_replacement(deck, tmp_path, monkeypatch):
    from pixcull import studio_ingest

    main, backup = tmp_path / "main", tmp_path / "backup"
    main.mkdir()
    backup.mkdir()
    original = studio_ingest.shutil.disk_usage
    monkeypatch.setattr(
        studio_ingest.shutil,
        "disk_usage",
        lambda p: original(p)._replace(free=0) if p == backup else original(p),
    )
    plan, send = _copy_session(deck, main, backup)
    assert plan["targets"][0]["ready"] and not plan["targets"][1]["ready"]
    assert not _copy_session(deck, deck / "a")[0]["targets"][0]["ready"]
    with pytest.raises(ValueError, match="容量"):
        send("Step", role="backup", confirm=True, done=0)
    path = deck / "a/IMG_0001.jpg"
    st = path.stat()
    path.write_bytes(path.read_bytes()[::-1])
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    with pytest.raises(ValueError, match="来源已变化"):
        send("Step", role="main", confirm=True, done=0)
    assert not list(main.iterdir())


def test_ingest_full_disk_no_overwrite_and_retry(deck, tmp_path, monkeypatch):
    import errno

    from pixcull import studio_ingest as ingest

    target = tmp_path / "archive"
    target.mkdir()
    plan, send = _copy_session(deck, target)

    def no_space(*args, **kwargs):
        raise OSError(errno.ENOSPC, "disk full")

    with monkeypatch.context() as patch:
        patch.setattr(ingest.shutil, "copyfileobj", no_space)
        with pytest.raises(OSError, match="disk full"):
            send("Step", role="main", confirm=True, done=0)
    assert not list(target.rglob("*.jpg"))
    assert not list(target.rglob(".pixcull-part-*"))
    assert send("Step", role="main", confirm=True, done=0)["targets"][0]["done"] == 1
    first = next(target.rglob("*.jpg"))
    first_inode = first.stat().st_ino
    with pytest.raises(ValueError, match="进度"):
        send("Step", role="main", confirm=True, done=0)
    assert first.stat().st_ino == first_inode
    assert plan["count"] == 6


@pytest.mark.parametrize("change", ["missing", "tampered", "link"])
def test_ingest_verification_requires_its_own_receipt(deck, tmp_path, change):
    from pathlib import Path

    main = tmp_path / "main"
    main.mkdir()
    plan, send = _copy_session(deck, main)
    for done in range(plan["count"]):
        send("Step", role="main", done=done, confirm=True)
    first = send("Verify", role="main", confirm=True)["targets"][0]
    assert first["verified"]
    proof = Path(first["directory"]) / "verified.json"
    saved = tmp_path / "saved"
    proof.rename(saved)
    if change == "link":
        proof.symlink_to(saved)
    if change == "tampered":
        proof.write_bytes(b"#" + saved.read_bytes()[1:])
    assert not send("Status")["targets"][0]["verified"]
    if change == "missing":
        assert send("Verify", role="main", confirm=True)["targets"][0]["verified"]
        assert proof.read_bytes() == saved.read_bytes()
    else:
        with pytest.raises(ValueError, match="凭据冲突"):
            send("Verify", role="main", confirm=True)
        assert proof.is_symlink() if change == "link" else proof.read_bytes().startswith(b"#")


def test_ingest_queue_restart_urgent_pause_and_same_card_different_target(deck, tmp_path):
    from pixcull import studio_ingest

    primary, backup = tmp_path / "primary", tmp_path / "backup"
    primary.mkdir()
    backup.mkdir()
    _, send = _copy_session(deck, primary, backup)
    q = send("Queue")
    assert not q["entries"]
    a, b = q["current"]

    def update(action, key, data):
        return send("Queue", operation=action, key=key, version=data["version"], confirm=True)

    first = update("append", a, q)
    with pytest.raises(ValueError, match="刷新"):
        update("append", b, q)
    second = update("append", b, first)
    urgent = update("first", b, second)
    assert [r["key"] for r in urgent["entries"]] == [b, a]
    paused = update("pause", b, urgent)
    studio_ingest._PLANS.clear()
    _, send = _copy_session(deck, primary, backup)
    assert send("Queue") == paused
    resumed = update("resume", b, paused)
    assert resumed == urgent
    stored = (studio._base() / "ingest-queue.json").read_text()
    assert str(deck) not in stored and str(primary) not in stored and ".jpg" not in stored
    _, other = _copy_session(deck, backup)
    assert not set(other("Queue")["current"]) & {a, b}
    assert not list(primary.iterdir()) and not list(backup.iterdir())
    assert update("remove", b, resumed)["entries"] == first["entries"]


@pytest.mark.parametrize("kind", ["extra", "symlink", "hardlink", "folder", "hidden"])
def test_ingest_unlisted_or_linked_content_revokes_only_affected_proof(deck, tmp_path, kind):
    from pathlib import Path

    main, backup = tmp_path / "main", tmp_path / "backup"
    main.mkdir()
    backup.mkdir()
    plan, send = _copy_session(deck, main, backup)
    for role in ("main", "backup"):
        for n in range(plan["count"]):
            send("Step", role=role, done=n, confirm=True)
        status = send("Verify", role=role, confirm=True)
    media = Path(status["targets"][0]["directory"]) / "media"
    other = media / "a" / ("unlisted.CR3" if kind != "hidden" else ".private")
    if kind == "hardlink":
        other = tmp_path / "elsewhere.jpg"
        os.link(media / "a" / "IMG_0001.jpg", other)
    elif kind == "symlink":
        other.symlink_to(deck)
    elif kind == "folder":
        other.mkdir()
    else:
        other.write_bytes(b"unlisted")
    changes = send("Status")["targets"]
    assert not changes[0]["verified"] and changes[1]["verified"]
    assert "凭据变化" in changes[0]["issue"]
    with pytest.raises(ValueError, match="链接|清单外"):
        send("Verify", role="main", confirm=True)
    assert other.exists()
    if kind == "folder":
        other.rmdir()
    else:
        other.unlink()
    again = send("Verify", role="main", confirm=True)
    assert all(record["verified"] and not record["issue"] for record in again["targets"])


def _compare_cards(a, b):
    return _pre(
        a, operation="compare", otherFolder=str(b),
        ticket=_pre(a)["ticket"], otherTicket=_pre(b)["ticket"],
    )


@pytest.mark.parametrize("swap", [False, True])
def test_extra_copy_before_original_does_not_displace_exact_name(deck, swap):
    left, right = deck / "a", deck / "b"
    shutil.copy2(right / "IMG_0001.jpg", right / "0-early.jpg")
    report = _compare_cards(right, left) if swap else _compare_cards(left, right)
    side = "A" if swap else "B"
    assert [report["files"][i]["name"] for i in report["unmatched"][side]] == ["0-early.jpg"]
    assert report["common"] == 2 and not report["renamed"]
    (left / "IMG_9999.jpg").rename(left / "elsewhere.jpg")
    report = _compare_cards(right, left) if swap else _compare_cards(left, right)
    pair, = report["renamed"]
    assert {report["files"][i]["name"] for i in pair} == {"IMG_9999.jpg", "elsewhere.jpg"}
    assert [report["files"][i]["side"] for i in pair] == ["A", "B"]
    assert not report["identical"] and report["only" + side] == 1


def test_independent_card_reconciliation_distinguishes_counts_and_clock_rollover(deck):
    import json

    left, right = deck / "a", deck / "b"
    report = _compare_cards(left, right)
    assert report["identical"] and report["common"] == 2
    assert not report["conflicts"] and len(report["copies"]) == 2
    assert not report["unmatched"]["A"] and not report["unmatched"]["B"]
    (right / "IMG_0001.jpg").rename(right / "renamed.jpg")
    assert _compare_cards(left, right)["identical"]
    shutil.copy2(right / "renamed.jpg", right / "extra.jpg")
    shutil.copy2(deck / "c/IMG_0001.jpg", right / "IMG_0001.jpg")
    report = _compare_cards(left, right)
    assert not report["identical"] and report["onlyB"] == 2 and report["onlyA"] == 0
    assert report["conflicts"] == [[0, 2]] and len(report["unmatched"]["B"]) == 2
    assert report["files"][0]["zone"] == "+09:00"
    assert report["files"][0]["clock"] > report["files"][1]["clock"]
    assert report["files"][0]["group"] != report["files"][2]["group"]
    assert not studio._base().exists()
    assert not any(s in json.dumps(report) for s in (str(deck), "confidential", "digest", "signature"))
    assert _compare_cards(right, left)["onlyA"] == 2


@pytest.mark.parametrize("side", ["a", "b"])
def test_cross_card_comparison_invalid_roots_wrong_ticket_and_stale_inputs(deck, side):
    a, b = deck / "a", deck / "b"
    opts = {"operation": "compare", "ticket": _pre(a)["ticket"], "otherTicket": _pre(b)["ticket"]}
    for bad in [deck, a]:
        with pytest.raises(ValueError, match="互不包含"):
            _pre(a, **opts, otherFolder=str(bad))
    with pytest.raises(ValueError, match="预检"):
        _pre(a, **opts, otherFolder=str(deck / "c"))
    path = deck / side / "IMG_0001.jpg"
    before = path.stat()
    data = path.read_bytes()
    path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    with pytest.raises(ValueError, match="已变化"):
        _pre(a, **opts, otherFolder=str(b))
    assert not studio._base().exists()


@pytest.mark.parametrize("operation", ["new", "replace"])
def test_compare_cards_rechecks_first_source_after_inspecting_second(deck, monkeypatch, operation):
    a, b = deck / "a", deck / "b"
    request = {
        "operation": "compare",
        "ticket": _pre(a)["ticket"],
        "otherFolder": str(b),
        "otherTicket": _pre(b)["ticket"],
    }
    original = studio_cards.verify

    def inspect(ticket, root, items):
        result = original(ticket, root, items)
        if root == b:
            _photo(a / ("late.jpg" if operation == "new" else "IMG_0001.jpg"), 4)
        return result

    monkeypatch.setattr(studio_cards, "verify", inspect)
    with pytest.raises(ValueError, match="重新预检"):
        _pre(a, **request)
    assert not studio._base().exists()


def test_card_comparison_reports_storage_independently_of_filenames(deck):
    report = _compare_cards(deck / "a", deck / "b")
    assert report["identical"] and report["storage"] == "sameFilesystem"
    medium = studio_cards._Medium
    a = medium((1, 2), "sd", "abc12345" + "1" * 56)
    clone = medium((2, 3), "sd", a.volume)
    peer = medium((2, 3), "volume", "abc12345" + "2" * 56)
    unknown = medium((2, 3), "unknown")
    for other, status in [(clone, "sameCode"), (peer, "differentCodes"), (unknown, "unknown")]:
        assert studio_cards._storage_relation(a, other) == status
        assert studio_cards._storage_relation(other, a) == status


def test_two_partitions_on_one_device_do_not_count_as_independent_media(deck, monkeypatch):
    import plistlib
    from types import SimpleNamespace

    data = {
        "MountPoint": str(deck),
        "VolumeUUID": "00000001-1234-4abc-b007-123456781234",
        "VirtualOrPhysical": "Physical",
        "ParentWholeDisk": "disk123",
        "DeviceIdentifier": "disk123s1",
    }
    monkeypatch.setattr(
        studio_cards.subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(stdout=plistlib.dumps(data)),
    )
    a = studio_cards._Medium((1, 2), *studio_cards._volume_info(deck, deck, True))
    data.update(VolumeUUID="00000002-1234-4abc-b007-123456781234", DeviceIdentifier="disk123s2")
    b = studio_cards._Medium((2, 3), *studio_cards._volume_info(deck, deck, True))
    assert a.volume != b.volume and a.parent == b.parent == "disk123"
    assert "disk123" not in str(a.public()) + repr(a)
    assert studio_cards._storage_relation(a, b) == "samePhysicalDevice"
    assert studio_cards._storage_relation(b, a) == "samePhysicalDevice"
    for diff in [
        {"VirtualOrPhysical": "Virtual"},
        {"VirtualOrPhysical": None},
        {"DeviceIdentifier": "disk1234s2"},
        {"DeviceIdentifier": "disk123s1s2"},
        {"ParentWholeDisk": "disk[1]"},
        {"ParentWholeDisk": 123},
    ]:
        assert studio_cards._physical_parent(data | diff) is None


def test_cross_source_raw_jpeg_must_not_count_as_mirror_or_guess_reused_number(deck):
    import io

    def box(kind, payload):
        return (len(payload) + 8).to_bytes(4, "big") + kind + payload

    # Exercise the real bounded CR3 header/preview reader using synthetic media.
    def make_card(source):
        with Image.open(source) as image:
            primary = image.getexif()
        extra = Image.Exif()
        extra.update({key: primary[key] for key in (42033, 36881)})
        preview = io.BytesIO()
        Image.new("RGB", (720, 480)).save(preview, "JPEG")
        jpeg = preview.getvalue()
        path.write_bytes(
            box(b"ftyp", b"crx ")
            + box(b"CMT1", primary.tobytes()[6:])
            + box(b"CMT2", extra.tobytes()[6:])
            + box(b"PRVW", bytes(12) + len(jpeg).to_bytes(4, "big") + jpeg)
            + box(b"mdat", b"synthetic")
        )
        os.utime(path, (1700000000, 1700000000))

    left, right = deck / "a", deck / "second"
    right.mkdir()
    path = right / "IMG_0001.cr3"
    # Positive matches must use original capture time, not the file change tag.
    for src in left.glob("*.jpg"):
        with Image.open(src) as picture:
            exif = picture.getexif()
            exif[36867] = exif[306]
            pixels = picture.copy()
        pixels.save(src, exif=exif)
        os.utime(src, (1700000000, 1700000000))
    make_card(left / "IMG_0001.jpg")
    report = _compare_cards(left, right)
    assert report["crossPairs"] == [[2, 0]] and not report["common"]
    assert report["onlyA"] == 2 and report["onlyB"] == 1
    make_card(left / "IMG_9999.jpg")
    report = _compare_cards(left, right)
    assert not report["crossPairs"] and report["crossUncertain"] == [[2, 0]]
    make_card(left / "IMG_0001.jpg")
    shutil.copy2(path, left / path.name)
    shutil.copy2(left / "IMG_0001.jpg", right / "IMG_0001.jpg")
    report = _compare_cards(left, right)
    assert report["common"] == 2
    assert not report["crossPairs"] and not report["crossUncertain"]
    path.write_bytes(path.read_bytes()[:-1])
    os.utime(path, (1700000000, 1700000000))
    with pytest.raises(ValueError, match="来源 B .*待核"):
        _compare_cards(left, right)


def test_cross_pair_unknown_zone_and_multiple_candidates_do_not_merge():
    from pixcull.studio_cards import _across_sources

    a = {"name": "001.dng", "raw": True, "camera": "c", "utc": 20, "local": 30}
    b = {"name": "001.jpg", "camera": "c", "utc": 20, "local": 40}
    files = [{"side": "A", "group": 1}, {"side": "B", "group": 2}]
    assert _across_sources(files, [a, b])["crossPairs"] == [[0, 1]]
    for change in ({"utc": None}, {"camera": None}, {"utc": 21}, {"camera": "other"}):
        assert _across_sources(files, [a, b | change])["crossUncertain"] == [[0, 1]]
    assert not _across_sources(files + [files[1]], [a, b, b])["crossPairs"]


def test_ingest_same_label_distinct_sources_and_target_conflict(deck, tmp_path):
    from pathlib import Path

    # Same leaf, camera, card label and identical bytes. Never merge physical sources by name.
    other = tmp_path / "other" / deck.name
    shutil.copytree(deck, other)
    dest = tmp_path / "primary"
    dest.mkdir()
    left, send = _copy_session(deck, dest)
    right, _ = _copy_session(other, dest)
    assert left["origin"] == right["origin"]
    assert left["batch"] != right["batch"]
    for changed in ({"roll": "B1"}, {"camera": "B"}, {"main": str(other)}, {"backup": str(dest)}):
        with pytest.raises(ValueError, match="目标已变化"):
            send("Step", role="main", done=0, confirm=True, **changed)
    assert not list(dest.iterdir())
    root = Path(left["targets"][0]["directory"])
    root.mkdir()
    guard = root / "keep"
    guard.write_bytes(b"unrelated")
    assert not send("Status")["targets"][0]["ready"]
    with pytest.raises(ValueError, match="目标不可用"):
        send("Step", role="main", done=0, confirm=True)
    assert guard.read_bytes() == b"unrelated"
    assert _copy_session(other, dest)[0]["targets"][0]["ready"]


def test_ingest_allocation_rounding_per_volume_and_one_byte_short(deck, tmp_path, monkeypatch):
    from pixcull import studio_ingest as ingest

    main, backup = tmp_path / "main", tmp_path / "backup"
    main.mkdir()
    backup.mkdir()
    original = shutil.disk_usage
    monkeypatch.setattr(ingest, "_allocation_unit", lambda p: 65536 if p == backup else 4096)
    plan, send = _copy_session(deck, main, backup)
    a, b = plan["targets"]
    sizes = [p.stat().st_size for p in deck.rglob("*.jpg")]
    for side in (a, b):
        assert side["padding"] == sum(-size % side["unit"] for size in sizes)
        assert side["required"] == side["remaining"] + side["reserve"]
        assert side["largest"] == max(sizes)
    assert b["required"] > a["required"]
    free = b["required"] - 1
    monkeypatch.setattr(
        shutil, "disk_usage", lambda path: original(path)._replace(free=free)
    )
    a, b = send("Status")["targets"]
    assert a["ready"] and b["deficit"] == 1 and not b["ready"]
    with pytest.raises(ValueError, match="容量"):
        send("Step", role="backup", confirm=True, done=0)
    assert not list(backup.iterdir())
    free += 1
    after = send("Step", role="backup", confirm=True, done=0)["targets"][1]
    assert after["done"] == 1 and after["deficit"] == 0
    assert after["padding"] < b["padding"] and after["required"] < b["required"]


def _write_sensor_dng(raw):
    """Small 16-bit Bayer mosaic with no JPEG preview, for the real LibRaw fallback."""
    import numpy as np
    import tifffile

    matrix = tuple(v for i in range(9) for v in (int(i % 4 == 0), 1))
    tifffile.imwrite(
        raw, np.arange(128 * 192, dtype=np.uint16).reshape(128, 192),
        photometric=32803, metadata=None, extratags=[
            (271, "s", 0, "PixCull", False), (272, "s", 0, "Test", False),
            (33421, "H", 2, (2, 2), False), (33422, "B", 4, (0, 1, 1, 2), False),
            (50706, "B", 4, (1, 4, 0, 0), False), (50707, "B", 4, (1, 1, 0, 0), False),
            (50708, "s", 0, "PixCull Test", False), (50721, "2i", 9, matrix, False),
            (50728, "2I", 3, (1, 1, 1, 1, 1, 1), False), (50778, "H", 1, 21, False),
        ],
    )
    os.utime(raw, (1700000000, 1700000000))


def test_ingest_exposure_links_raw_jpeg_and_scoped_companions(deck, tmp_path):
    from pathlib import Path

    from pixcull.io.studio_preview import load_preview

    dest = tmp_path / "main"
    dest.mkdir()
    raw = deck / "a/IMG_0001.dng"
    _write_sensor_dng(raw)
    with load_preview(raw, 600) as preview:
        assert preview.size == (96, 64)
    for side in ("a/IMG_0001.XMP", "a/IMG_0001.dng.pp3", "b/IMG_0001.xmp", "c/extra.aae"):
        (deck / side).write_text("private")
    before = {p: p.read_bytes() for p in deck.rglob("*") if p.is_file()}
    plan, send = _copy_session(deck, dest)
    assert plan["page"]["total"] == 6 and plan["companions"] == 3
    groups = plan["page"]["events"]
    a = {r["file"]: r["related"] for r in groups[0]}
    assert a["a/IMG_0001.XMP"] == ["a/IMG_0001.dng", "a/IMG_0001.jpg"]
    assert a["a/IMG_0001.dng.pp3"] == ["a/IMG_0001.dng"]
    assert groups[2][-1]["related"] == ["b/IMG_0001.jpg"]
    assert send("Groups", start=0) == plan["page"]
    for i in [True, -1, 8, 2, "0"]:
        with pytest.raises(ValueError, match="页码"):
            send("Groups", start=i)
    assert not list(dest.iterdir())
    root = Path(plan["targets"][0]["directory"]) / "media"
    for i in range(plan["count"]):
        send("Step", role="main", done=i, confirm=True)
        if i == 3:
            assert {f.relative_to(root).as_posix() for f in root.rglob("*") if f.is_file()} == set(a)
            plan, send = _copy_session(deck, dest)
            assert plan["targets"][0]["done"] == 4
    assert send("Verify", role="main", confirm=True)["targets"][0]["verified"]
    for path, data in before.items():
        assert path.read_bytes() == data
        target = root / path.relative_to(deck)
        if path.name == "extra.aae":
            assert not target.exists()
        else:
            assert target.read_bytes() == data


def test_ingest_ambiguous_companion_cannot_be_silently_assigned(deck, tmp_path):
    dest = tmp_path / "main"
    dest.mkdir()
    _photo(deck / "a/IMG_0001.jpg.jpg", 9)
    (deck / "a/IMG_0001.jpg.XMP").write_text("ambiguous")
    with pytest.raises(ValueError, match="同时匹配"):
        _copy_session(deck, dest)
    assert not list(dest.iterdir())


def test_ingest_queue_priority_controls_actual_writes_and_verified_handoff(deck, tmp_path):
    from pixcull import studio_ingest

    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    plan, send = _copy_session(deck, a, b)
    queue = send("Queue")
    main, backup = queue["current"]

    def change(operation, key):
        nonlocal queue
        queue = send("Queue", operation=operation, key=key, version=queue["version"], confirm=True)

    change("append", [main, backup])
    assert queue["next"] == main
    assert send("Step", done=0, role="backup", confirm=True)["pausedBy"] == "priority"
    assert not list(b.iterdir())
    send("Step", done=0, role="main", confirm=True)
    copied, = a.rglob("*.jpg")
    stamp = copied.stat()
    change("first", backup)
    assert send("Step", done=1, role="main", confirm=True)["pausedBy"] == "priority"
    change("pause", main)
    assert send("Step", done=1, role="main", confirm=True)["pausedBy"] == "queue"
    studio_ingest._PLANS.clear()
    fresh, send = _copy_session(deck, a, b)
    assert fresh["targets"][0]["done"] == 1 and send("Queue") == queue
    change("resume", main)
    for i in range(plan["count"]):
        send("Step", done=i, role="backup", confirm=True)
    assert send("Queue")["next"] == backup
    send("Verify", role="backup", confirm=True)
    assert send("Queue")["next"] == main
    for i in range(1, plan["count"]):
        send("Step", done=i, role="main", confirm=True)
    send("Verify", role="main", confirm=True)
    assert send("Queue")["next"] is None
    assert len(send("Queue")["entries"]) == 2
    assert copied.stat().st_ino == stamp.st_ino and copied.stat().st_mtime_ns == stamp.st_mtime_ns


def test_ingest_queue_multi_target_atomic_and_cross_process_guard(deck, tmp_path, monkeypatch):
    main, backup = tmp_path / "main", tmp_path / "backup"
    main.mkdir()
    backup.mkdir()
    _, send = _copy_session(deck, main, backup)
    initial = send("Queue")
    a, b = initial["current"]

    def append(keys):
        return send("Queue", operation="append", key=keys, version=initial["version"], confirm=True)

    for bad in ([a, a], [a, "unknown"], [], [a, {}], [b, 3]):
        with pytest.raises(ValueError):
            append(bad)
        assert send("Queue") == initial
    if os.name == "posix":
        with studio._project_writer(studio._base()), pytest.raises(ValueError, match="正在写入"):
            append([a, b])
    original = os.replace

    def full(src, dst):
        if str(dst).endswith("ingest-queue.json"):
            raise OSError("simulated volume full")
        return original(src, dst)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", full)
        with pytest.raises(OSError, match="volume full"):
            append([a, b])
    assert send("Queue") == initial and not list(studio._base().glob("*.pending"))
    assert len(append([a, b])["entries"]) == 2
    assert not list(main.iterdir()) and not list(backup.iterdir())


@pytest.mark.parametrize(
    "serial", ["unknown", "Unknown", "000000", "0 0 0", "none", "N/A", "未知", "-", "\x00\x00"]
)
def test_untrusted_body_identifiers_do_not_link_separate_cards(serial):
    from pixcull import studio_field

    tags = {272: "Model", 42033: serial, 36867: "2026:06:23 00:00:01"}
    assert studio_field._clock(tags.get)["camera"] is None


def test_preflight_secondary_capture_tags_survive_untagged_embedded_preview(deck):
    import io

    def box(kind, data):
        return (len(data) + 8).to_bytes(4, "big") + kind + data

    extra = Image.Exif()
    extra.update(
        {36867: "2026:04:01 00:00:01", 36881: "+09:00", 37521: "050", 42033: "confidential-serial"}
    )
    stream = io.BytesIO()
    Image.new("RGB", (800, 600)).save(stream, "JPEG")
    payload = stream.getvalue()
    path = deck / "a/IMG_0001.cr3"
    path.write_bytes(
        box(b"ftyp", b"crx ")
        + box(b"CMT1", extra.tobytes()[6:])
        + box(b"PRVW", bytes(12) + len(payload).to_bytes(4, "big") + payload)
        + box(b"mdat", b"synthetic")
    )
    os.utime(path, (1700000000, 1700000000))
    report = _pre(deck / "a")["report"]
    raw = next(row for row in report["files"] if row["name"].endswith(".cr3"))
    assert raw["clock"] == "2026:04:01 00:00:01" and raw["zone"] == "+09:00" and raw["camera"]
    assert "confidential" not in str(report)
    assert not report["capturePairs"] and report["pairIssues"][0]["reason"] == "fileTime"


def test_cross_card_split_reused_numbers_by_camera_and_absolute_capture_time():
    a = {
        "name": "IMG_0001.cr3",
        "raw": True,
        "utc": 1600000,
        "camera": "A",
        "clockSource": "capture",
    }
    b = {"name": "IMG_0001.jpg", "raw": False}
    rows = [
        a,
        a | {"utc": 1686400},
        a | {"camera": "B"},
        a | b | {"utc": 1686400},
        a | b | {"camera": "B"},
        a | b,
    ]
    files = [{"group": i + 1, "side": "A" if i < 3 else "B"} for i in range(6)]
    result = studio_cards._across_sources(files, rows)
    assert result["crossPairs"] == [[0, 5], [1, 3], [2, 4]]
    assert not result["crossUncertain"]
    assert not result["crossIssues"]
    rows[5]["clockSource"] = "file"
    result = studio_cards._across_sources(files, rows)
    assert result["crossPairs"] == [[1, 3], [2, 4]]
    assert result["crossIssues"] == [{"ids": [0, 5], "reason": "fileTime"}]
    rows[5]["clockSource"] = "capture"
    rows[5]["utc"] = 1686400
    result = studio_cards._across_sources(files, rows)
    assert result["crossPairs"] == [[2, 4]] and result["crossUncertain"] == [[0, 1, 3, 5]]


def test_card_group_conflicts_visible_with_one_sided_timezone_and_body_mismatch():
    a = {
        "i": 0,
        "name": "a/x.cr3",
        "card": "a",
        "raw": True,
        "state": "ready",
        "camera": "A",
        "digest": "a",
        "utc": 10,
        "local": 9,
        "clockSource": "capture",
    }
    b = a | {"i": 1, "name": "a/x.jpg", "raw": False, "digest": "b"}
    for mod, reason in [
        ({"utc": None}, "zone"),
        ({"camera": None}, "unknownBody"),
        ({"camera": "B"}, "body"),
        ({"utc": 11}, "time"),
        ({"utc": 10.125}, "time"),
        ({"clockSource": "file"}, "fileTime"),
    ]:
        report = studio_cards._report([a, b | mod])
        assert not report["capturePairs"]
        assert report["pairIssues"] == [{"ids": [0, 1], "reason": reason}]
    assert studio_cards._report([a, b])["capturePairs"] == [[0, 1]]


def test_capture_time_does_not_take_modification_offset():
    from pixcull import studio_field

    tags = {36867: "2026:01:01 00:01:00", 36880: "+08:00"}
    clock = studio_field._clock(tags.get)
    assert clock["local"] is not None and clock["zone"] is None and clock["utc"] is None
    tags[36881] = "+09:00"
    assert studio_field._clock(tags.get)["zone"] == "+09:00"


def test_resume_refuses_same_stamp_substitution_after_verified_prefix(deck, tmp_path):
    from pathlib import Path

    from pixcull import studio_ingest

    main = tmp_path / "destination"
    main.mkdir()
    plan, send = _copy_session(deck, main)
    media = Path(plan["targets"][0]["directory"]) / "media"
    send("Step", role="main", confirm=True, done=0)
    prefix = {p: (p.stat().st_ino, p.read_bytes()) for p in media.rglob("*") if p.is_file()}
    assert len(prefix) == 1
    studio_ingest._PLANS.clear()
    resumed, resume = _copy_session(deck, main)
    assert resumed["targets"][0]["done"] == 1 and plan["batch"] == resumed["batch"]
    # Keep all names, file lengths and mtimes. Only the uncommitted originals differ.
    for path in deck.rglob("*.jpg"):
        if media / path.relative_to(deck) in prefix:
            continue
        stamp = path.stat()
        raw = bytearray(path.read_bytes())
        raw[-5] ^= 1
        path.write_bytes(raw)
        os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    with pytest.raises(ValueError, match="来源已变化|暂存内容与来源不一致"):
        resume("Step", role="main", confirm=True, done=1)
    fresh, _ = _copy_session(deck, main)
    assert fresh["batch"] != plan["batch"] and fresh["targets"][0]["done"] == 0
    assert prefix == {p: (p.stat().st_ino, p.read_bytes()) for p in media.rglob("*") if p.is_file()}
    assert not list(main.rglob(".pixcull-part-*"))


@pytest.mark.parametrize(
    ("left", "right", "issue"),
    [
        ({36881: "+14:01"}, {}, "invalidZone"),
        ({36881: "+08:60"}, {36881: "+08:60"}, "invalidZone"),
        ({37521: "15x"}, {}, "invalidFraction"),
        ({37521: "000"}, {}, "precision"),
        ({37521: "123456781"}, {37521: "123456782"}, "time"),
        ({37521: "999999999"}, {37521: "000000000", 36867: "2026:01:01 00:00:01"}, "time"),
        ({37521: "120"}, {37521: "12"}, None),
        (
            {37521: "123456781", 36881: "+09:00"},
            {37521: "123456781", 36881: "-03:00", 36867: "2025:12:31 12:00:00"},
            None,
        ),
    ],
)
def test_exact_card_capture_clocks_never_alias_corrupted_or_rounded_values(left, right, issue):
    from pixcull import studio_field

    def frame(i, tags):
        data = {36867: "2026:01:01 00:00:00", 42033: "unit-42"} | tags
        return {
            **studio_field._clock(data.get),
            "clockSource": "capture",
            "name": "DCIM/IMG_0001." + ("cr3" if i == 0 else "jpg"),
            "i": i,
            "raw": i == 0,
            "state": "ready",
            "digest": str(i),
        }

    rows = [frame(0, left), frame(1, right)]
    files = [{"side": "A", "group": 1}, {"side": "B", "group": 2}]
    local = studio_cards._report(rows)
    split = studio_cards._across_sources(files, rows)
    expected = [{"ids": [0, 1], "reason": issue}] if issue else []
    assert local["pairIssues"] == split["crossIssues"] == expected
    assert local["capturePairs"] == split["crossPairs"] == ([] if issue else [[0, 1]])


def test_separate_subsecond_fields_never_borrow_edit_time():
    from pixcull import studio_field

    data = {306: "2026:01:01 00:00:00", 37520: "118", 37521: "370", 36881: "+08:00"}
    assert studio_field._clock(data.get)["zone"] is None
    data[36880] = "-07:00"
    assert studio_field._clock(data.get)["zone"] == "-07:00"
    assert studio_field._clock(data.get)["fraction"] == "118"
    assert studio_field._clock(data.get, capture_only=True)["local"] is None
    data[36867] = data[306]
    assert studio_field._clock(data.get)["fraction"] == "370"


def test_camera_balance_includes_duplicate_copies_and_unattributed_files(deck):
    from json import dumps

    left, right = deck / "a", deck / "b"
    shutil.copy2(left / "IMG_0001.jpg", left / "copy.jpg")
    Image.new("RGB", (22, 32)).save(right / "unknown.jpg")
    exif = Image.Exif()
    exif[42033] = "second-private-body"
    for name in ("third", "fourth"):
        Image.new("RGB", (22, 32)).save(right / (name + ".jpg"), exif=exif)
    for photo in right.iterdir():
        os.utime(photo, (1700000000, 1700000000))
    report = _compare_cards(left, right)
    bodies = report["byCamera"]
    assert len(bodies) == 3 and bodies[0]["onlyB"] == 2
    unknown = next(x for x in bodies if x["camera"] is None)
    assert unknown == {"camera": None, "A": 0, "B": 1, "onlyA": 0, "onlyB": 1}
    assert next(x for x in bodies if x["A"])["onlyA"] == 1
    for side in ("A", "B"):
        assert sum(x["only"+side] for x in bodies) == report["only"+side]
        assert sum(x[side] for x in bodies) == report["common"] + report["only"+side]
    assert "second-private-body" not in dumps(bodies) and "confidential" not in dumps(bodies)


def test_card_trial_boundaries_and_duplicate_across_generated_sources():
    from scripts.studio_cards_trial import rehearse

    for invalid in (0, 16, 4097):
        with pytest.raises(ValueError):
            rehearse(invalid)
    row = rehearse(32)
    assert row["frames"] == 65 and row["bodies"] == 2 and row["pairedUtcInstants"] == 32
    assert row["generatedStorage"] == "sameFilesystem" and not row["liveCameras"]
    assert row["duplicateCopies"] == 1 and row["conflictingNames"] == 32
    assert row["restoredFrames"] == 16 and row["unresolved"] == 0 and row["sourceUnchanged"]


def test_rollover_mirrors_do_not_disguise_or_inflate_a_later_pair_issue():
    raw = {
        "name": "0001.cr3", "raw": True, "camera": "X",
        "utc": 86400, "clockSource": "capture", "fraction": "40",
    }
    jpeg = raw | {"name": "0001.jpg", "raw": False}
    rows = [raw, jpeg, raw | {"utc": 172800}, raw, jpeg, jpeg | {"utc": 172800}]
    files = [
        {"side": "A" if i < 3 else "B", "group": v}
        for i, v in enumerate([1, 2, 3, 1, 2, 4])
    ]
    report = studio_cards._across_sources(files, rows)
    assert report == {"crossPairs": [[2, 5]], "crossIssues": [], "crossUncertain": []}
    rows[5]["fraction"] = None
    report = studio_cards._across_sources(files, rows)
    assert not report["crossPairs"]
    assert report["crossIssues"] == [{"ids": [2, 5], "reason": "precision"}]
    files[4]["group"] = 8
    report = studio_cards._across_sources(files, rows)
    assert not report["crossPairs"] and set(report["crossUncertain"][0]) == set(range(6))

def test_usb_partition_must_correspond_to_physical_parent(monkeypatch):
    import plistlib
    from types import SimpleNamespace

    part = {
        "DeviceIdentifier": "disk24s1", "ParentWholeDisk": "disk24",
        "BusProtocol": "USB", "Internal": False,
    }
    whole = part | {"DeviceIdentifier": "disk24", "VirtualOrPhysical": "Physical"}
    for changed in ({}, {"Internal": True}, {"ParentWholeDisk": "disk2"},
                    {"VirtualOrPhysical": "Virtual"}, {"DeviceIdentifier": "disk3"}):
        raw = plistlib.dumps(whole | changed)
        calls = []

        def probe(cmd, *, calls=calls, raw=raw, **kw):
            calls.append(cmd[-1])
            assert kw["timeout"] <= 2
            return SimpleNamespace(stdout=raw)

        monkeypatch.setattr(studio_cards.subprocess, "run", probe)
        assert studio_cards._verified_parent(part) == (None if changed else "disk24")
        for update in ({"ParentWholeDisk": "disk24s1"}, {"APFSContainerReference": "disk10"},
                       {"VirtualOrPhysical": "Virtual"}, {"Internal": True}, {"BusProtocol": "ATA"}):
            assert studio_cards._verified_parent(part | update) is None
        assert calls == ["disk24"]

    def timeout(*args, **kwargs):
        raise studio_cards.subprocess.TimeoutExpired("diskutil", 2)

    monkeypatch.setattr(studio_cards.subprocess, "run", timeout)
    assert studio_cards._verified_parent(part) is None


def test_scratch_rehearsal_never_writes_unverified_disk_and_skips_appledouble(tmp_path, monkeypatch):
    from scripts.studio_cards_trial import _snapshot, rehearse

    left, right = tmp_path / "left", tmp_path / "right"
    left.mkdir()
    right.mkdir()
    _photo(left / "00.jpg", 0)
    (left / "._00.jpg").write_bytes(b"metadata")
    assert list(_snapshot(left)) == [left / "00.jpg"]
    with pytest.raises(ValueError, match="挂载点"):
        rehearse(32, scratch=[left, right])
    with pytest.raises(ValueError, match="同时"):
        rehearse(32, mounts=[left, right], scratch=[left, right])
    monkeypatch.setattr(type(left), "is_mount", lambda self: True)
    with pytest.raises(ValueError, match="物理介质"):
        rehearse(32, scratch=[left, right])
    assert not list(right.iterdir()) and len(list(left.iterdir())) == 2


def test_name_collisions_use_the_same_unicode_and_content_identity_in_both_desks():
    from pixcull import studio_field as field

    rows = [
        {"i": i, "name": f"{i}/{stem}.jpg", "state": "ready", "digest": str(i % 2)}
        for i, stem in enumerate(("Café", "Cafe\u0301", "CAFÉ", "Cafe"))
    ]
    summary = field.reconcile(rows[::-1])
    assert summary["nameConflicts"] == ["café.jpg"]
    assert summary["nameGroups"] == [[[0, 2], [1]]]
    assert studio_cards._report(rows)["conflicts"] == [[0, 1, 2]]
    # Removed cards do not prove an identity conflict or a backup.
    rows[1]["state"] = "offline"
    assert not field.reconcile(rows)["nameGroups"]
    assert not studio_cards._report(rows)["conflicts"]
    assert field.reconcile(rows)["unresolved"] == {1: "offline"}
    raw = {"i": 4, "state": "ready", "name": "0/CAFE\u0301.CR3", "raw": True, "digest": "raw"}
    assert field.reconcile([*rows, raw])["variants"] == [{"raw": [4], "jpeg": [0]}]


def test_equal_content_favors_relative_path_then_normalized_leaf_before_renames():
    names = [
        "1/SPARE.jpg", "2/é.jpg", "3/é.jpg", "4/shot.jpg", "5/named.jpg",
        "3/é.jpg", "other/e\u0301.JPG", "other/SHOT.jpg", "other/new.jpg",
    ]
    files = [{"side": "A" if i < 5 else "B", "name": name} for i, name in enumerate(names)]
    assert studio_cards._match_copies(files, list(range(9))) == ([4], [], [[0, 8]])
    assert studio_cards._match_copies(files, [0, 1, 2, 3, 4, 5]) == ([0, 1, 3, 4], [], [])
    assert studio_cards._match_copies(files, [1, 2, 6]) == ([2], [], [])


@pytest.mark.parametrize("swap", [False, True])
def test_uncertain_rename_lists_all_candidates_and_no_unique_pair(deck, swap):
    left, right = deck / "a", deck / "b"
    source = right / "IMG_0001.jpg"
    shutil.copy2(source, right / "alias.jpg")
    source.rename(right / "other.jpg")
    result = _compare_cards(right, left) if swap else _compare_cards(left, right)
    group, = result["copyReview"]
    assert group["ambiguous"] and not group["formats"]
    assert (group["A"], group["B"]) == ((2, 1) if swap else (1, 2))
    assert {result["files"][i]["name"] for i in group["ids"]} == {
        "IMG_0001.jpg", "alias.jpg", "other.jpg",
    }
    assert not result["renamed"] and result["common"] == 2
    assert result["onlyA" if swap else "onlyB"] == 1


def test_copy_file_extension_equivalence_and_mislabelled_raw(deck):
    left, right = deck / "a", deck / "b"
    other = right / "IMG_0001.jpeg"
    (right / "IMG_0001.jpg").rename(other)
    assert _compare_cards(left, right)["copyReview"] == []
    raw = other.rename(right / "IMG_0001.cr3")
    with pytest.raises(ValueError, match="仍有原片待核"):
        _compare_cards(left, right)
    raw.rename(right / "IMG_0001.png")
    result = _compare_cards(left, right)
    group, = result["copyReview"]
    assert group["formats"] and not group["ambiguous"]
    assert result["identical"] and not result["crossPairs"]
    assert group["A"] == group["B"] == 1
    assert len(group["ids"]) == 2


def test_matching_names_have_priority_but_different_equal_length_aliases_are_ambiguous(deck):
    left, right = deck / "a", deck / "b"
    for side, names in ((left, ["1.jpg", "2.jpg"]), (right, ["3.jpg", "4.jpg"])):
        for name in names:
            shutil.copy2(side / "IMG_0001.jpg", side / name)
    result = _compare_cards(left, right)
    assert result["identical"] and not result["renamed"]
    group, = result["copyReview"]
    assert len(group["ids"]) == 6 and group["ambiguous"] and not group["formats"]
    (right / "3.jpg").rename(right / "1.jpg")
    result = _compare_cards(left, right)
    assert not result["copyReview"] and len(result["renamed"]) == 1
