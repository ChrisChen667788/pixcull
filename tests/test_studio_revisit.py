import json

import numpy as np
import pytest
from PIL import Image

from pixcull.studio_revisit import compare
from pixcull.studio_shots import PREFIX


def shot(floor="1F", time="白天", direction="西"):
    return PREFIX + json.dumps(
        ["space", floor, "客厅", "01", direction, time, "作品集", "必拍", "1", ""]
    )


def request():
    return {"views": [shot(), shot(time="夜景")], "lights": ["day", "night"]}


@pytest.mark.parametrize("floor", ["2F", "—", "?"])
def test_reject_different_floors(floor):
    with pytest.raises(ValueError, match="楼层"):
        compare(request() | {"views": [shot(), shot(floor)]}, [0, 1], lambda i: pytest.fail())


def test_manual_overlap_and_window_unknown_for_weak_control(tmp_path):
    def src(i):
        return tmp_path / f"{i}.png"

    pixels = np.full((240, 320), 120, np.uint8)
    Image.fromarray(pixels).save(src(0))
    pixels[60:120, 80:160] = 220
    Image.fromarray(pixels).save(src(1))
    req = request() | {"window": [[0.5, 0.5], [0.25, 0.25]]}
    assert compare(req, [0, 1], src)["changed"] is None
    req["controls"] = [[0.2, 0.2]] * 6
    assert compare(req, [0, 1], src)["overlap"] is None
    req["controls"] = [[0.2, 0.2]] * 2 + [[0.8, 0.2]] * 2 + [[0.8, 0.8]] * 2
    result = compare(req, [0, 1], src)
    assert result["overlap"] == 100 and result["windowChange"] == 100
    assert 6 < result["changed"] < 7
    assert str(tmp_path) not in json.dumps(result) and "客厅" not in str(result)
    with pytest.raises(ValueError):
        compare(req | {"controls": [[True, 0]] * 6}, [0, 1], src)


def test_auto_revisit_overlap_on_shifted_views(tmp_path):
    source = np.random.default_rng(106).integers(0, 255, (360, 540), dtype=np.uint8)
    images = [tmp_path / "first.png", tmp_path / "second.png"]
    Image.fromarray(source).save(images[0])
    Image.fromarray(np.roll(source, 24, axis=1)).save(images[1])
    result = compare(request(), [0, 1], images.__getitem__)
    assert 94 < result["overlap"] < 97 and result["method"] == "auto"
    assert result["outline"] and result["windowChange"] is None


@pytest.fixture
def history(tmp_path, monkeypatch):
    from pixcull import studio

    monkeypatch.setattr(studio, "_base", lambda: tmp_path.resolve() / "studio")

    def build(name):
        folder = tmp_path / name
        folder.mkdir()
        Image.new("RGB", (110, 82), "red" if name == "old" else "silver").save(folder / "one.jpg")
        uid = studio.create("personal", folder.resolve())
        job = studio.command({"action": "open", "id": uid})
        return {
            "id": uid,
            "action": "viewSave",
            "location": "建筑 17",
            "view": shot(),
            "light": "day",
            "frame": 0,
            "itemOrder": job["itemOrder"],
            "revision": 0,
            "confirm": True,
        }

    old = build("old")
    entry = studio.command(old)
    new = build("new") | {"action": "viewOpen", "ref": entry["ref"], "view": shot(time="夜景")}
    return studio, old, new


def test_historical_view_from_other_project_keeps_consent_and_revalidates(history):
    studio, old, new = history
    listing = studio.command(new | {"action": "viewList"})["entries"]
    assert len(listing) == 1 and not listing[0]["here"] and listing[0]["light"] == "day"
    path = studio._project(old["id"]) / "viewpoints.json"
    for name in ("建筑 17", "客厅", "one.jpg", "preview", str(path.parent)):
        assert name not in path.read_text()
    with pytest.raises(ValueError, match="已登记"):
        studio.command(old)
    with pytest.raises(ValueError, match="同一原片"):
        studio.command(old | {"ref": new["ref"], "action": "viewOpen"})
    preview = studio.command(new)
    assert preview["preview"].startswith("/9j/")
    params = new | {"action": "viewCompare", "stamp": preview["stamp"], "lights": ["day", "night"]}
    assert studio.command(params)["changed"] is None
    params["controls"] = [[0.1, 0.1]] * 2 + [[0.8, 0.2]] * 2 + [[0.7, 0.8]] * 2
    proof = studio.command(params)
    assert proof["overlap"] == 100 and proof["changed"] == 0 and "ref" not in proof
    assert studio.command(params | {"action": "viewVerify"}) == {"stamp": proof["stamp"]}
    with pytest.raises(ValueError, match="确认"):
        studio.command(new | {"action": "viewForget", "confirm": False})
    studio.command(new | {"action": "viewForget"})
    with pytest.raises(ValueError, match="撤回"):
        studio.command(params | {"action": "viewVerify"})
    assert not studio.command(new | {"action": "viewList"})["entries"]
    for uid in (old["id"], new["id"]):
        assert studio.command({"action": "open", "id": uid})["revision"] == 0


@pytest.mark.parametrize(
    "mismatch",
    [{"view": shot("2F")}, {"location": "另一栋楼"}, {"view": shot(direction="东")}],
)
def test_history_never_pairs_different_spaces(history, mismatch):
    studio, _, new = history
    assert not studio.command(new | mismatch | {"action": "viewList"})["entries"]
    with pytest.raises(ValueError, match="不符"):
        studio.command(new | mismatch)


@pytest.mark.parametrize("side", ["old", "new"])
@pytest.mark.parametrize(
    "block",
    [{"manual": {"0": "cull"}}, {"brief": {"forbidden": [0]}}, {"night": {"0": {"role": "dark"}}}],
)
def test_historical_comparison_blanks_restricted_photos(history, side, block):
    studio, old, new = history
    preview = studio.command(new)
    root = studio._project((old if side == "old" else new)["id"])
    studio._save(root, studio._load(root / "state.json") | block)
    for action in ("viewOpen", "viewVerify", "viewCompare"):
        with pytest.raises(ValueError, match="禁发|暗场"):
            studio.command(new | {"action": action, "stamp": preview["stamp"]})


def test_offline_replacement_and_withdraw_during_compare(history, monkeypatch):
    import os

    from pixcull import studio_revisit

    studio, old, new = history
    prior = studio.source_for(old["id"], 0)
    stamp = prior.stat()
    ref = studio.command(new)["stamp"]

    def revoke(*args):
        studio.command(new | {"action": "viewForget"})
        return {"overlap": 100}

    monkeypatch.setattr(studio_revisit, "compare", revoke)
    with pytest.raises(ValueError, match="撤回"):
        studio.command(new | {"action": "viewCompare", "stamp": ref, "lights": ["day", "night"]})
    new["ref"] = studio.command(old)["ref"]
    replacement = prior.with_name("other.jpg")
    prior.rename(replacement)
    with pytest.raises(ValueError, match="缺失"):
        studio.command(new)
    prior.write_bytes(replacement.read_bytes())
    os.utime(prior, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    with pytest.raises(ValueError, match="历史原片"):
        studio.command(new)
    studio.command(new | {"action": "viewForget"})


def test_view_rechecks_prior_light_and_ignores_linked_index(history):
    studio, old, new = history
    stamp = studio.command(new)["stamp"]
    with pytest.raises(ValueError, match="历史灯光"):
        studio.command(
            new | {"action": "viewCompare", "stamp": stamp, "lights": ["flash", "night"]}
        )
    with pytest.raises(ValueError, match="机位记录"):
        studio.command(new | {"action": "viewSave", "confirm": False})
    with pytest.raises(ValueError, match="已变化"):
        studio.command(new | {"action": "viewSave", "itemOrder": "stale"})
    directory = studio._project(old["id"])
    original = directory / "viewpoints.json"
    parked = directory / "retained"
    original.rename(parked)
    original.symlink_to(parked)
    assert studio.command(new | {"action": "viewList"}) == {"entries": [], "unreadable": 1}
    with pytest.raises(ValueError, match="链接"):
        studio.command(new | {"action": "viewForget"})
    assert parked.stat().st_size > 0


def test_one_inventory_parse_per_project_rechecks_even_same_revision(history, monkeypatch):
    from collections import Counter

    from pixcull import studio_revisit

    studio, old, new = history
    params = new | {
        "action": "viewCompare",
        "stamp": studio.command(new)["stamp"],
        "lights": ["day", "night"],
    }
    seen = Counter()
    load = studio._load

    def read(path):
        if path.name == "inventory.json":
            seen[path.parent.name] += 1
        return load(path)

    monkeypatch.setattr(studio, "_load", read)
    assert studio.command(params)["overlap"] is None
    assert seen == {old["id"]: 1, new["id"]: 1}

    def replace_inventory(*args):
        path = studio._project(new["id"]) / "inventory.json"
        studio._write(path, path.read_bytes())
        return {"overlap": 100}

    monkeypatch.setattr(studio_revisit, "compare", replace_inventory)
    with pytest.raises(ValueError, match="图库已变化"):
        studio.command(params)
