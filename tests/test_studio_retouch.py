"""Temporary output and retouch batches, no real editor or source mutation."""

from pathlib import Path

import pytest
from PIL import Image

from pixcull import license, studio


@pytest.fixture
def batch(tmp_path, monkeypatch):
    monkeypatch.setattr(studio, "_base", lambda: tmp_path.resolve() / "studio")
    monkeypatch.setattr(license, "increment_usage", lambda n: n)
    monkeypatch.setattr(license, "check_quota", lambda n: (True, ""))
    folder = tmp_path.resolve() / "cards"
    folder.mkdir()
    for i in range(3):
        Image.new("RGB", (450, 300), (45 + i * 35, 128, 170)).save(folder / f"item{i}.jpg")
    uid = studio.create("personal", folder)

    def call(action, **extra):
        return studio.command({"id": uid, "revision": 0, "action": action, **extra})

    def begin():
        view = call("open")
        result = call("export", indices=[0, 1], kind="JPEG", side=300)
        options = {
            "batch": result["recentExport"]["batch"],
            "variant": 0,
            "itemOrder": view["itemOrder"],
        }

        def send(verb, **kw):
            return call("retouch" + verb, **(options | kw))

        with pytest.raises(ValueError, match="确认"):
            send("Open", confirm=False)
        entry = send("Open", confirm=True)
        options["group"] = entry["group"]
        return send, Path(entry["folder"]), Path(entry["directory"])

    return begin


def test_batch_old_content_rename_and_stale_comparison(batch):
    send, folder, output = batch()
    src = output / "item0.jpg"
    untouched = src.read_bytes()
    dest = folder / src.name
    Image.new("RGB", (300, 200), "blue").save(dest, quality=75)
    report = send("Scan")
    (item,) = report["files"]
    assert "JPEG" in str(item["warnings"]) and item["suggested"] == 0
    pair = {
        "index": 0,
        "selection": {"name": dest.name, "digest": item["digest"]},
        "watch": report["watch"],
    }
    images = send("Compare", **pair)
    assert images["source"]["jpeg"] != images["returned"]["jpeg"]
    args = {"ticket": report["ticket"], "watch": report["watch"], "confirm": True}
    with pytest.raises(ValueError):
        send("Register", **(args | {"ticket": "old"}))
    registered = send("Register", **args)
    assert registered["version"] == 1 and src.read_bytes() == untouched
    with pytest.raises(ValueError):
        send("Compare", **pair)
    other, inbox, other_output = batch()
    assert inbox != folder and other_output != output
    with pytest.raises(ValueError):
        send("Scan")
    (inbox / "renamed.jpg").write_bytes(dest.read_bytes())
    again = other("Scan")
    (item,) = again["files"]
    assert item["suggested"] is None and "改名" in str(item["warnings"])
    assert "其他已登记批次" in str(item["warnings"])
    assert not list(inbox.parent.glob("revision-*"))


def test_batch_rejects_alias_replaced_export_and_changed_return(batch, tmp_path):
    send, folder, output = batch()
    for extra in (
        {"variant": True},
        {"variant": 1},
        {"group": "old"},
        {"revision": 2},
        {"itemOrder": "wrong"},
    ):
        with pytest.raises(ValueError):
            send("Scan", **extra)
    dest = folder / "retouched.jpg"
    dest.symlink_to(output / "item0.jpg")
    with pytest.raises(ValueError, match="链接"):
        send("Scan")
    dest.unlink()
    Image.new("RGB", (300, 200), "green").save(dest)
    report = send("Scan")
    args = {"ticket": report["ticket"], "watch": report["watch"], "confirm": True}
    dest.rename(folder / "retouched2.jpg")
    with pytest.raises(ValueError):
        send("Register", **args)
    new = send("Scan")
    (output / "item1.jpg").write_bytes(b"changed")
    with pytest.raises(ValueError, match="成品"):
        send("Register", confirm=True, ticket=new["ticket"], watch=new["watch"])
    assert not list(folder.parent.glob("revision-*"))


def test_export_changed_during_return_copy_cancels_new_revision(batch, monkeypatch):
    from pixcull import studio_returns

    send, folder, output = batch()
    Image.new("RGB", (300, 200), "orange").save(folder / "again.jpg")
    report = send("Scan")
    copy = studio_returns.shutil.copyfileobj

    def changed(src, dst, *args, **kwargs):
        copy(src, dst, *args, **kwargs)
        (output / "item0.jpg").write_bytes(b"mutated")

    monkeypatch.setattr(studio_returns.shutil, "copyfileobj", changed)
    with pytest.raises(ValueError, match="成品"):
        send("Register", confirm=True, ticket=report["ticket"], watch=report["watch"])
    assert not list(folder.parent.glob("revision-*"))
    assert (folder / "again.jpg").exists()
