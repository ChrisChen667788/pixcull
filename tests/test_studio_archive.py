from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from pixcull import studio, studio_archive
from pixcull.studio_proof import digest


@pytest.fixture
def book(monkeypatch, tmp_path):
    base = tmp_path.resolve()
    monkeypatch.setattr(studio, "_base", lambda: base / "studio")
    photos = base / "photos"
    photos.mkdir()
    for i in range(12):
        Image.new("RGB", (32, 24), (i, 25, 65)).save(photos / f"{i:02}.jpg")
    project = studio.create("personal", photos)
    p = studio._project(project)
    state = studio._load(p / "state.json")
    state.update(manual={"0": "keep"}, edits={"1": {"contrast": 14}})
    receipt = p / ".develop-sample.receipt.json"
    receipt.write_bytes(b'{"proof":"synthetic"}')
    state["recentExport"] = {"variants": [{"folder": "develop-sample", "digest": digest(receipt)}]}
    studio._save(p, state)
    (base / "disk").mkdir()
    (base / "copy").mkdir()

    def call(verb, **kwargs):
        return studio.command(
            {
                "action": "archive" + verb,
                "id": project,
                "revision": 0,
                "destination": str(base / "disk"),
                "rights": "仅个人归档",
                "confirm": True,
            }
            | kwargs
        )

    return base, call, p


def test_archive_migration_spot_isolation_readonly_restore(book, monkeypatch):
    base, call, p = book
    first = call("Save")
    root = Path(first["path"])
    assert studio._load(root / "rights.json")["scope"] == "仅个人归档"
    assert (root / "evidence/render-0.json").read_bytes() == (
        p / ".develop-sample.receipt.json"
    ).read_bytes()
    assert b"photos/" not in (root / "state.json").read_bytes()
    two = call("Move", key=first["key"], destination=str(base / "copy"))
    assert first["content"] == two["content"] and two["from"] == first["key"]
    old = call("Spot", key=first["key"])
    assert 0 < old["cursor"] < old["count"]
    monkeypatch.setattr(studio_archive.time, "time", lambda: old["checked"] + 31 * 86400)
    assert all(r["due"] for r in call("List")["copies"])
    (root / "input/00.jpg").write_bytes(b"broken")
    for _ in range(6):
        if call("Spot", key=first["key"])["status"] == "isolated":
            break
    else:
        pytest.fail("rotation did not reach damaged original")
    assert call("Spot", key=first["key"])["status"] == "isolated"
    assert "id" not in call("Restore", key=first["key"])
    media = Path(two["path"])
    before = {path: digest(path) for path in media.rglob("*") if path.is_file()}
    media.chmod(0o500)
    try:
        (base / "photos").rename(base / "gone")
        result = call("Restore", key=two["key"])
        assert not result["reused"]
        uid = result["id"]
        restored = studio.command({"action": "open", "id": uid})
        assert restored["rows"][0]["manual"] == "keep"
        assert restored["rows"][1]["recipe"] == {"contrast": 14}
        assert studio.source_for(uid, 1).read_bytes() == (base / "gone/01.jpg").read_bytes()
        project = studio._project(uid)
        state = studio._load(project / "state.json")
        state["manual"]["1"] = "maybe"
        studio._save(project, state)
        assert call("Restore", key=two["key"])["reused"]
        assert studio._load(project / "state.json")["manual"]["1"] == "maybe"
        assert all(digest(path) == value for path, value in before.items())
    finally:
        media.chmod(0o700)


def test_archive_guard_and_partial_copy_rollback(book, monkeypatch):
    base, call, p = book
    for arg in [
        {"rights": ""},
        {"revision": 2},
        {"confirm": 0},
        {"destination": str(base / "photos")},
        {"destination": str(p)},
    ]:
        with pytest.raises(ValueError):
            call("Save", **arg)
    with monkeypatch.context() as m:
        m.setattr(studio_archive.shutil, "disk_usage", lambda _: SimpleNamespace(free=0))
        with pytest.raises(ValueError, match="空间"):
            call("Save")
    with monkeypatch.context() as m:
        copy = studio_archive._copy

        def change(source, target):
            result = copy(source, target)
            if target.name == "01.jpg":
                (base / "photos" / target.name).write_bytes(b"new")
            return result

        m.setattr(studio_archive, "_copy", change)
        with pytest.raises(ValueError, match="变化"):
            call("Save")
    assert not list((base / "disk").iterdir()) and not call("List")["copies"]


def test_archive_manifest_substitution_and_link_rejected(book):
    base, call, p = book
    first = call("Save")
    root = Path(first["path"])
    target = root / "input/00.jpg"
    target.unlink()
    target.symlink_to(base / "photos/00.jpg")
    assert call("Check", key=first["key"])["status"] == "isolated"
    (root / "manifest.json").write_text('{"schema":"pixcull.archive.1","files":{"../bad":"test"}}')
    report = call("Restore", key=first["key"])
    assert report["history"][-1]["issues"] == ["manifest.json"] and "id" not in report
    assert len(studio.recent()) == 1


def test_external_readonly_registration_rechecks_input_and_isolates_evidence(book, monkeypatch):
    base, call, p = book
    state = studio._load(p / "state.json")
    state["stepLog"] = [{"owner": "transient"}]
    studio._save(p, state)
    row = call("Save")
    disk = Path(row["path"])
    assert not studio._load(disk / "state.json").get("stepLog")
    monkeypatch.setattr(studio, "_base", lambda: base / "empty")
    assert call("List") == {"copies": []}

    def register(reference=row["content"]):
        return call("Register", destination=str(disk), reference=reference)

    for ref in (None, "", "f" * 64, row["content"][:-1]):
        with pytest.raises(ValueError):
            register(ref)
    assert not call("List")["copies"]
    before = {src: digest(src) for src in disk.rglob("*") if src.is_file()}
    disk.chmod(0o500)
    try:
        entry = register(row["content"].upper())
        assert entry["external"] and entry["key"] != row["key"]
        assert register()["key"] == entry["key"] and len(call("List")["copies"]) == 1
        restored = call("Restore", key=entry["key"])
        new = studio._project(restored["id"])
        assert (
            studio.command({"action": "open", "id": restored["id"]})["rows"][0]["manual"] == "keep"
        )
        assert call("Restore", key=entry["key"])["reused"]
        photo = new / "input/00.jpg"
        changed = photo.read_bytes()[:-1] + b"\x00"
        photo.write_bytes(changed)
        with pytest.raises(ValueError, match="原片"):
            call("Restore", key=entry["key"])
        assert (
            photo.read_bytes() == changed
            and call("Check", key=entry["key"])["status"] == "verified"
        )
        assert all(digest(src) == d for src, d in before.items())
    finally:
        disk.chmod(0o700)


@pytest.mark.parametrize("kind", ["parent", "link", "corrupt", "branch", "external"])
def test_import_invalid_archive_never_enrolled_even_with_matching_reference(book, kind):
    base, call, _ = book
    row = call("Save")
    root = Path(row["path"])
    copy = base / "untrusted"
    import shutil

    shutil.copytree(root, copy)
    manifest = studio._load(copy / "manifest.json")
    state = studio._load(copy / "state.json")
    if kind == "parent":
        manifest["files"]["../other"] = "0" * 64
    elif kind == "link":
        (copy / "input/00.jpg").unlink()
        (copy / "input/00.jpg").symlink_to(root / "input/00.jpg")
    elif kind == "corrupt":
        (copy / "input/00.jpg").write_bytes(b"changed")
    elif kind == "branch":
        state["archiveGroups"] = {"key": ["bad/../../out"]}
    else:
        state["root"] = str(base)
    studio._write(copy / "state.json", studio._json(state))
    manifest["files"]["state.json"] = digest(copy / "state.json")
    studio._write(copy / "manifest.json", studio._json(manifest))
    with pytest.raises(ValueError):
        call(
            "Register",
            destination=str(copy),
            reference=studio_archive.token(manifest["schema"], manifest["files"]),
        )
    assert [r["key"] for r in call("List")["copies"]] == [row["key"]]


def test_registration_reports_decoder_dependencies_and_rejects_active_grants(book, monkeypatch):
    base, call, _ = book
    row = call("Save")
    root = Path(row["path"])
    monkeypatch.setattr(studio, "_base", lambda: base / "blank")
    original = studio_archive.importlib.util.find_spec
    monkeypatch.setattr(
        studio_archive.importlib.util, "find_spec", lambda n: None if n == "rawpy" else original(n)
    )

    def altered(name, patch):
        file = root / name
        studio._write(file, studio._json(studio._load(file) | patch))
        manifest = studio._load(root / "manifest.json")
        manifest["files"][name] = digest(file)
        studio._write(root / "manifest.json", studio._json(manifest))
        return studio_archive.token(manifest["schema"], manifest["files"])

    ref = altered("rights.json", {"activeGrants": True})
    with pytest.raises(ValueError, match="授权范围"):
        call("Register", destination=str(root), reference=ref)
    altered("rights.json", {"activeGrants": False})
    ref = altered("dependencies.json", {"raw": True, "pillow": "earlier"})
    row = call("Register", destination=str(root), reference=ref)
    restored = call("Restore", key=row["key"])
    assert "rawpy" in restored["dependencies"][0]
    assert "Pillow" in restored["dependencies"][1]
    assert (
        studio._load(studio._project(restored["id"]) / "state.json")["archiveRights"]
        == "仅个人归档"
    )


def test_restored_measurement_trusts_verified_copy_and_rechecks_after_replacement(book):
    import os

    from pixcull.studio_field import _signature

    base, call, project = book
    origin = base / "photos/00.jpg"
    old = _signature(origin.stat())
    measurement = {"metrics": {"error": "无法测量"}, "_inputStamp": old}
    (project / "measurements/0.json").write_bytes(studio._json(measurement))
    saved = call("Save")
    restored = call("Restore", key=saved["key"])
    key = restored["id"]
    directory = studio._project(key)
    items = studio._load(directory / "inventory.json")
    assert items[0]["sourceStamp"] != old
    photo = studio.source_for(key, 0)
    command = {
        "action": "export",
        "id": key,
        "revision": 0,
        "indices": [0],
        "kind": "PNG",
        "side": 144,
    }
    assert studio.command(command)["mapping"]
    stamp = photo.stat()
    tmp = photo.with_suffix(".tmp")
    tmp.write_bytes(photo.read_bytes())
    os.utime(tmp, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    tmp.replace(photo)
    with pytest.raises(studio.AnalysisSourceError, match="第 1 张"):
        studio.command(command)
