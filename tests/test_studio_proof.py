"""Delivery and editor acceptance tests use temporary files, never client data."""

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import tifffile
from PIL import Image

from pixcull import studio
from pixcull import studio_assistant as assistant
from pixcull import studio_edit as edit
from pixcull.scoring.studio_calibration import batch
from pixcull.studio_proof import digest


@pytest.fixture
def job(tmp_path, monkeypatch):
    tmp_path = tmp_path.resolve()
    monkeypatch.setattr(studio, "_base", lambda: tmp_path / "work")
    a = tmp_path / "raw"
    b = tmp_path / "done"
    b.mkdir()
    for folder, n in (("a", 50), ("b", 180)):
        (a / folder).mkdir(parents=True)
        arr = np.full((128, 192, 3), n, np.uint8)
        arr[10:90, 60:100] = [255, 10, n]
        Image.fromarray(arr).save(a / folder / "1.jpg")
    return (
        a,
        b,
        {
            "action": "delivery",
            "project": "event",
            "version": 1,
            "originals": str(a),
            "folder": str(b),
            "confirmed": ["a/1.jpg", "b/1.jpg"],
            "cancelled": [],
            "mapping": [["a/1.jpg", "L.jpg"], ["b/1.jpg", "R.jpg"]],
        },
    )


def test_crossed_same_names_banned_duplicates_and_missing(job):
    a, b, req = job
    shutil.copy(a / "b/1.jpg", b / "L.jpg")
    state = studio.command(req)
    assert [r["status"] for r in state["rows"]] == ["wrong", "missing"] and not state["ready"]
    with pytest.raises(ValueError):
        studio.command(req | {"approve": state["rows"][0]["reviewId"]})
    shutil.copy(b / "L.jpg", b / "R.jpg")
    assert studio.command(req)["rows"][1]["status"] == "ambiguous"
    state = studio.command(req | {"version": 2, "cancelled": ["b/1.jpg"]})
    assert all(r["status"] == "cancelled_present" for r in state["rows"])
    assert state["issues"] == 2


def test_reencode_requires_human_and_revision_guards(job):
    a, b, req = job
    for file, target in req["mapping"]:
        Image.open(a / file).crop((8, 5, 184, 123)).save(b / target, quality=83)
    result = studio.command(req)
    assert not result["ready"] and all(r["status"] == "review" for r in result["rows"])
    assert "L.jpg" in result["rows"][0]["suggestions"]
    for row in result["rows"]:
        studio.command(req | {"approve": row["reviewId"]})
    assert studio.command(req)["ready"]
    newer = studio.command(req | {"version": 2})
    assert newer["ready"] and not any(r["changed"] for r in newer["rows"])
    Image.open(a / "a/1.jpg").save(b / "L.jpg", quality=65)
    changed = studio.command(req | {"version": 2})
    assert changed["issues"] == 1 and changed["rows"][0]["changed"]
    assert changed["rows"][1]["status"] == "reviewed"
    with pytest.raises(ValueError):
        studio.command(req | {"version": 2, "approve": result["rows"][0]["reviewId"]})


def test_expected_digest_identity_and_rename(job):
    a, b, req = job
    (b / "a").mkdir()
    shutil.copy(a / "a/1.jpg", b / "a/1.jpg")
    shutil.copy(a / "b/1.jpg", b / "R.jpg")
    spec = req | {"mapping": [["b/1.jpg", "R.jpg", "0" * 64]]}
    state = studio.command(spec)
    assert [r["status"] for r in state["rows"]] == ["identical", "stale"]
    spec.update(version=2, mapping=[["b/1.jpg", "R.jpg", digest(b / "R.jpg")]])
    assert studio.command(spec)["rows"][1]["status"] == "review"
    with pytest.raises(ValueError):
        studio.command(spec | {"mapping": [["b/1.jpg", "R.jpg", "abc"]]})


def test_receipt_output_change_and_preview_cache(job):
    a, _, req = job
    uid = studio.create("personal", a)
    out = studio.command(
        {
            "id": uid,
            "action": "export",
            "revision": 0,
            "indices": [0, 1],
            "kind": "PNG",
            "side": 2048,
        }
    )
    spec = req | {
        "folder": out["directory"],
        "mapping": [list(it) for it in out["mapping"].items()],
    }
    assert studio.command(spec)["ready"]
    p = Path(out["directory"]) / out["mapping"]["a/1.jpg"]
    first = edit.jpeg(p, {}, 640)
    assert edit.jpeg(p, {}, 640) is first
    Image.new("RGB", (190, 140), "blue").save(p)
    assert edit.jpeg(p, {}, 640) != first
    result = studio.command(spec)
    assert result["issues"] == 1 and result["rows"][0]["status"] == "stale"


def test_high_precision_and_feathered_portrait_masks(tmp_path):
    ramp = np.repeat(np.arange(0, 65536, 10, dtype=np.uint16)[None, :, None], 12, axis=0)
    ramp = np.repeat(ramp, 3, axis=2)
    p = tmp_path / "source.tif"
    tifffile.imwrite(p, ramp, photometric="rgb")
    before = digest(p)
    res = edit.export(tmp_path, [(p.name, p, {})], "TIFF16", 65535)
    actual = tifffile.imread(Path(res["directory"]) / res["mapping"][p.name])
    np.testing.assert_array_equal(actual, ramp)
    frame = edit.develop(p, {"temperature": 14, "exposure": -0.7}, 65535)
    assert np.unique(frame[..., 1]).size > 4000 and digest(p) == before
    noise = tmp_path / "skin.png"
    Image.fromarray(
        np.random.default_rng(91).integers(100, 125, (80, 120, 3), dtype=np.uint8)
    ).save(noise)
    mask = {"x": 0.5, "y": 0.5, "rx": 0.2, "ry": 0.27, "feather": 0.3, "amount": 80}
    ref = edit.develop(noise, {}, 2048)
    for tool in ("skin", "dodge", "detail", "warm"):
        rgb = edit.develop(noise, {"masks": [mask | {"tool": tool}]}, 2048)
        np.testing.assert_array_equal(rgb[:10], ref[:10])
        assert not np.array_equal(rgb[39:43, 59:65], ref[39:43, 59:65])
        if tool == "skin":
            assert rgb[35:45, 55:65].std() < ref[35:45, 55:65].std()
    with pytest.raises(ValueError):
        edit.validate({"masks": [mask | {"tool": "skin", "rx": 0}]})


@pytest.mark.parametrize("kind", ["JPEG", "TIFF", "TIFF16", "PNG"])
def test_output_pixels_and_dimensions(job, kind):
    a, b, _ = job
    source = a / "a/1.jpg"
    ref = digest(source)
    recipe = {"exposure": 0.5, "rotate": 1, "mirror": True, "aspect": "4:5", "shadows": 12}
    res = edit.export(b, [("1.jpg", source, recipe)], kind, 90)
    with Image.open(Path(res["directory"]) / res["mapping"]["1.jpg"]) as output:
        assert (
            output.size == (72, 90)
            and 34853 not in output.getexif()
            and output.info.get("icc_profile")
        )
        delta = np.abs(
            np.asarray(output).astype(float) - np.asarray(edit.render(source, recipe, 90))
        )
        assert delta.mean() < (4 if kind == "JPEG" else 1)
        if kind not in ("JPEG",):
            assert delta.max() <= 1
    assert digest(source) == ref


@pytest.mark.parametrize("failure", ["disk", "stop", "permission", "case"])
def test_abort_does_not_publish_partial_copies(job, monkeypatch, failure):
    a, b, _ = job
    records = [("a.jpg", a / "a/1.jpg", {}), ("b.jpg", a / "b/1.jpg", {})]
    original = [digest(p) for _, p, _ in records]
    if failure == "disk":
        monkeypatch.setattr(shutil, "disk_usage", lambda _: SimpleNamespace(free=1))
    if failure == "case":
        records[1] = ("A.jpg", records[1][1], {})
    if failure == "permission":

        def denied(**_):
            raise PermissionError

        monkeypatch.setattr(edit.tempfile, "mkdtemp", denied)
    if failure == "stop":
        develop = edit.develop

        def fail(p, *args):
            if p == records[1][1]:
                raise KeyboardInterrupt
            return develop(p, *args)

        monkeypatch.setattr(edit, "develop", fail)
    with pytest.raises((KeyboardInterrupt, PermissionError, ValueError)):
        edit.export(b, records, "JPEG", 2048)
    assert not list(b.iterdir()) and original == [digest(p) for _, p, _ in records]


def test_batch_annotation_is_bound_and_explicit(job):
    a, _, _ = job
    rows = [{"name": "1.jpg", "metrics": {"over": 20, "people": [{"box": [0, 0, 0.5, 0.5]}]}}]

    def source(_):
        return a / "a/1.jpg"

    packet = batch(rows, source, {})["samples"]
    assert batch(rows, source, {}, packet) == {}
    packet[0]["decisions"]["eyes"].update(shoot="A", person=0, risk=False)
    labels = batch(rows, source, {}, packet)
    assert not labels["0"]["eyes"]["risk"]
    with pytest.raises(ValueError):
        batch(rows, source, {}, packet * 2)
    packet[0]["decisions"]["eyes"]["risk"] = True
    with pytest.raises(ValueError):
        batch(rows, source, labels, packet)
    shutil.copy(a / "b/1.jpg", source(0))
    with pytest.raises(ValueError):
        batch(rows, source, {}, packet)


def test_provider_schema_and_data_boundary(monkeypatch):
    messages = []

    class Connection:
        status = 200

        def __init__(self, *args, **kwargs):
            pass

        def request(self, verb, path, payload, headers):
            assert verb == "POST" and path == "/v1/chat/completions"
            messages.append(json.loads(payload)["messages"][-1]["content"])

        def getresponse(self):
            return self

        def read(self, n):
            expected = dict(assistant.PROBES).get(messages[-1])
            answer = {"intent": expected} if expected else plan
            return json.dumps({"choices": [{"message": {"content": json.dumps(answer)}}]}).encode()

        def close(self):
            pass

    monkeypatch.setattr("http.client.HTTPSConnection", Connection)
    cfg = {"endpoint": "https://example.org/v1", "model": "m", "secret": "temporary"}
    result = studio.command({"action": "probe", "config": cfg, "allowSynthetic": True})
    assert result["passed"] == 4 and cfg["secret"] not in json.dumps(result)
    messages.clear()
    req = {
        "action": "translate",
        "handle": result["handle"],
        "prompt": "find fuzzy shots",
        "photos": ["private"],
    }
    plan = {"intent": "blur"}
    assert studio.command(req)["command"] == "Show blurry photos"
    assert messages == ["find fuzzy shots"]
    for value in ("delete", "/private/client", ""):
        with pytest.raises(ValueError):
            studio.command(req | {"prompt": value})
    assert len(messages) == 1
    for payload in ({"intent": "send"}, {"intent": "eyes", "args": "x"}):
        plan = payload
        with pytest.raises(ValueError, match="请求失败"):
            studio.command(req)
    with pytest.raises(ValueError):
        studio.command({"action": "probe", "config": cfg | {"endpoint": "http://example.org"}})
    with pytest.raises(ValueError, match="授权已失效"):
        studio.command(req | {"id": "different"})
    studio.command({"action": "forget", "handle": result["handle"]})
    with pytest.raises(ValueError, match="授权已失效"):
        studio.command(req)
    with pytest.raises(ValueError):
        studio.command(req | {"action": "hear", "pcm": "AA=="})


def test_unreadable_output_is_a_hard_error(job):
    _, b, req = job
    (b / "L.jpg").write_bytes(b"bad jpeg")
    result = studio.command(req)
    assert result["rows"][0]["status"] == "unreadable" and not result["ready"]
    with pytest.raises(ValueError):
        studio.command(req | {"approve": result["rows"][0]["reviewId"]})


def test_location_watermark_gamut_and_invalid_raw(job):
    a, b, _ = job
    source = a / "test.jpg"
    exif = Image.Exif()
    exif[34853] = {1: "N", 2: (5.0, 10.0, 0.0)}
    Image.new("RGB", (640, 480), (68, 105, 112)).save(source, exif=exif)
    original = digest(source)
    for flag in ("strip", "gps"):
        res = edit.export(
            b, [("test.jpg", source, {})], "JPEG", 2048, {"location": flag, "watermark": "PixCull"}
        )
        with Image.open(Path(res["directory"]) / res["mapping"]["test.jpg"]) as frame:
            assert bool(frame.getexif().get_ifd(34853)) == (flag == "gps")
            assert np.asarray(frame)[-60:, -160:].max() > 130
    if Path("/System/Library/ColorSync/Profiles/Display P3.icc").is_file():
        import io

        from PIL import ImageCms

        res = edit.export(b, [("test.jpg", source, {})], "TIFF16", 2048, {"space": "P3"})
        with Image.open(Path(res["directory"]) / res["mapping"]["test.jpg"]) as frame:
            assert "P3" in ImageCms.getProfileName(
                ImageCms.ImageCmsProfile(io.BytesIO(frame.info["icc_profile"]))
            )
            converted = ImageCms.profileToProfile(
                frame,
                ImageCms.ImageCmsProfile(io.BytesIO(frame.info["icc_profile"])),
                ImageCms.createProfile("sRGB"),
            )
            assert (
                np.max(
                    abs(
                        np.array(converted.getpixel((15, 15)))
                        - np.array(Image.open(source).getpixel((15, 15)))
                    )
                )
                <= 2
            )
    assert digest(source) == original
    raw = a / "broken.cr3"
    raw.write_bytes(b"broken")
    with pytest.raises(ValueError, match="RAW"):
        edit.develop(raw, {}, 2048)


@pytest.mark.parametrize("paired", [False, True])
def test_reopen_output_and_verify_every_size(job, paired):
    a, _, request = job
    uid = studio.create("personal", a)
    export = {
        "id": uid,
        "action": "export",
        "revision": 0,
        "indices": [0, 1],
        "kind": "PNG",
        "side": 160,
    }
    if paired:
        export["secondSide"] = 96
    saved = studio.command(export)
    current = studio.command({"id": uid, "action": "open"})["recentExport"]
    assert current == saved["recentExport"]
    assert current["sides"] == ([160, 96] if paired else [160])
    restore = {"id": uid, "action": "restoreExport", "revision": 0, "batch": current["batch"]}
    for i, result in enumerate(saved.get("variants") or [saved]):
        recovered = studio.command(restore | {"variant": i})
        assert recovered["directory"] == result["directory"]
        check = request | {
            "folder": recovered["directory"],
            "originals": recovered["originals"],
            "mapping": [list(it) for it in recovered["mapping"].items()],
        }
        report = studio.command(check)
        assert report["ready"] and {r["status"] for r in report["rows"]} == {"rendered"}
        file = Path(check["folder"]) / recovered["mapping"]["a/1.jpg"]
        Image.new("RGB", (32, 64), "blue").save(file)
        assert studio.command(check)["rows"][0]["status"] == "stale"
        file.unlink()
        assert studio.command(check)["rows"][0]["status"] == "missing"
    for n in [-1, True, "0", 2]:
        with pytest.raises(ValueError):
            studio.command(restore | {"variant": n})
    receipt = edit.receipt_path(Path(saved["directory"]))
    receipt.write_text("{}")
    with pytest.raises(ValueError, match="凭据"):
        studio.command(restore | {"variant": 0})
    studio.command(export)
    with pytest.raises(ValueError, match="批次"):
        studio.command(restore | {"variant": 0})


def test_index_save_failure_keeps_published_files(job, monkeypatch):
    a, _, _ = job
    uid = studio.create("personal", a)

    def full(*args):
        raise OSError("disk full")

    monkeypatch.setattr(studio, "_save", full)
    result = studio.command(
        {"id": uid, "action": "export", "revision": 0, "indices": [0], "kind": "PNG", "side": 192}
    )
    assert result["warning"] and "recentExport" not in result
    assert (Path(result["directory"]) / result["mapping"]["a/1.jpg"]).is_file()


def test_restore_rejects_moved_outputs_and_symlinks(job):
    a, b, _ = job
    uid = studio.create("personal", a)
    result = studio.command(
        {"id": uid, "action": "export", "revision": 0, "indices": [0], "kind": "PNG", "side": 192}
    )
    folder = Path(result["directory"])
    folder.rename(b / "moved")
    restore = {
        "id": uid,
        "action": "restoreExport",
        "revision": 0,
        "batch": result["recentExport"]["batch"],
        "variant": 0,
    }
    with pytest.raises(ValueError, match="目录"):
        studio.command(restore)
    folder.symlink_to(b / "moved", target_is_directory=True)
    with pytest.raises(ValueError, match="目录"):
        studio.command(restore)


def test_output_names_preserve_pairs_and_do_not_create_double_extensions():
    names = ["a/01.JPG", "a/01.cr3", "a/01-cr3.jpg", "b/01.jpg", "a/final.v2.tif"]
    expected = {
        "a/01.JPG": "a/01-jpg.jpg",
        "a/01.cr3": "a/01-cr3-2.jpg",
        "a/01-cr3.jpg": "a/01-cr3.jpg",
        "b/01.jpg": "b/01.jpg",
        "a/final.v2.tif": "a/final.v2.jpg",
    }
    assert edit.output_names(names, ".jpg") == expected
    assert edit.output_names(reversed(names), ".jpg") == expected


def test_portrait_protection_and_disabled_layers_are_exact_at_16_bits(tmp_path):
    path = tmp_path / "detail.png"
    pixels = np.random.default_rng(31).integers(90, 145, (96, 120, 3), dtype=np.uint8)
    pixels[48, 60] = 5
    Image.fromarray(pixels).save(path)
    original = path.read_bytes()
    base = edit.develop(path, {}, 2048)
    spot = {
        "x": 0.5,
        "y": 0.5,
        "rx": 0.4,
        "ry": 0.4,
        "amount": 100,
        "feather": 0.25,
        "tool": "spot",
    }
    preserve = spot | {"tool": "protect", "rx": 0.1, "ry": 0.1}

    def render(*masks):
        return edit.develop(path, {"masks": list(masks)}, 2048)

    bare = render(spot)
    assert bare[48, 60, 0] != base[48, 60, 0]
    assert np.array_equal(render(spot | {"enabled": False}), base)
    assert np.array_equal(render(preserve), base)
    assert np.array_equal(render(preserve | {"enabled": False}, spot), bare)
    protected = render(spot, preserve)
    assert np.array_equal(protected, render(preserve, spot))
    assert np.array_equal(protected[46:51, 58:63], base[46:51, 58:63])
    assert np.array_equal(protected[40:50, 85:95], bare[40:50, 85:95])
    assert not np.array_equal(protected, base)
    assert np.array_equal(
        render(spot | {"tool": "dodge"}, preserve), render(spot | {"tool": "dodge"})
    )
    assert np.array_equal(render(spot | {"tool": "skin"}, preserve)[48, 60], base[48, 60])
    for bad in ({"amount": -3}, {"enabled": "false"}, {"unchecked": True}):
        with pytest.raises(ValueError):
            render(preserve | bad)
    assert path.read_bytes() == original


@pytest.mark.parametrize("paired", [False, True])
@pytest.mark.parametrize("wildlife", ["off", "sensitive"])
def test_output_retry_survives_index_failure_and_never_renders_twice(job, monkeypatch, paired, wildlife):
    folder, _, _ = job
    uid = studio.create("personal", folder)
    initial = {p: p.read_bytes() for p in folder.rglob("*.jpg")}
    project = studio._project(uid)
    request = {
        "id": uid, "action": "export", "revision": 0, "indices": [0, 1],
        "kind": "JPEG", "side": 128, "output": {"wildlife": wildlife},
        "outputAttempt": "7" * 32,
    }
    if paired:
        request["secondSide"] = 96

    def full(*args):
        raise OSError("disk full")

    with monkeypatch.context() as fake:
        fake.setattr(studio, "_save", full)
        first = studio.command(request)
        assert first["warning"] and "recentExport" not in first
    dirs = [Path(v["directory"]) for v in first.get("variants", [first])]
    outputs = {p: p.stat().st_ino for d in dirs for p in d.rglob("*.jpg")}
    assert len(outputs) == (4 if paired else 2)
    files = set(project.iterdir())
    journal, = project.glob(".pixcull-export-*.json")
    assert not any(s in journal.read_text() for s in ("a/1.jpg", "b/1.jpg", str(folder)))
    monkeypatch.setattr(edit, "export", lambda *_a, **_kw: pytest.fail("rerendered"))
    second = studio.command(request)
    assert second["recovered"] and second["recentExport"]["batch"] == request["outputAttempt"]
    assert second["mapping"] == first["mapping"]
    assert [Path(v["directory"]) for v in second.get("variants", [second])] == dirs
    assert set(project.iterdir()) == files
    assert all(p.stat().st_ino == ino for p, ino in outputs.items())
    expected = (project / "state.json").stat().st_ino
    assert studio.command(request)["recovered"]
    assert (project / "state.json").stat().st_ino == expected
    for change in [{"side": 320}, {"indices": [1]}, {"outputAttempt": "../escape"}]:
        with pytest.raises(ValueError):
            studio.command(request | change)
    last = list(outputs)[-1]
    last.write_bytes(b"damaged")
    with pytest.raises(ValueError, match="成品内容已变化"):
        studio.command(request)
    assert last.read_bytes() == b"damaged"
    assert initial == {p: p.read_bytes() for p in folder.rglob("*.jpg")}


def test_output_retry_rejects_old_batch_and_staging_only(job, monkeypatch):
    folder, _, _ = job
    uid = studio.create("personal", folder)
    request = {
        "id": uid, "action": "export", "revision": 0, "indices": [0],
        "kind": "PNG", "side": 128, "outputAttempt": "a" * 32,
    }
    root = studio._project(uid)
    def interrupt(*args):
        raise OSError("lost device")

    with monkeypatch.context() as fake:
        fake.setattr(Path, "rename", interrupt)
        with pytest.raises(OSError):
            studio.command(request)
    assert not list(root.glob("develop-*"))
    with pytest.raises(ValueError, match="不可用"):
        studio.command(request)
    b = request | {"outputAttempt": "b" * 32}
    studio.command(b)
    c = studio.command(request | {"outputAttempt": "c" * 32})
    with pytest.raises(ValueError, match="已有更新"):
        studio.command(b)
    assert studio.command({"action": "open", "id": uid})["recentExport"] == c["recentExport"]
    assert len(list(root.glob("develop-*"))) == 2


@pytest.mark.parametrize("reason", ["pressure", "disk"])
@pytest.mark.parametrize("wildlife", ["off", "sensitive"])
def test_output_guard_releases_lane_rolls_back_both_sizes_and_retries(job, monkeypatch, reason, wildlife):
    from pixcull.studio_resources import Budget

    folder, _, _ = job
    for i in range(2):
        Image.new("RGB", (160, 96), (32, i, 128)).save(folder / f"copy-{i}.jpg")
    initial = {p: digest(p) for p in folder.rglob("*.jpg")}
    uid = studio.create("personal", folder)
    project = studio._project(uid)
    existing = set(project.iterdir())
    request = {
        "id": uid, "action": "export", "revision": 0, "indices": [0, 1, 2, 3],
        "kind": "JPEG", "side": 128, "secondSide": 64, "output": {"wildlife": wildlife},
        "outputAttempt": "a" * 32,
    }
    lanes = Budget(probe=lambda: (0, 1))
    lanes.configure(project, "quiet")
    monkeypatch.setattr(studio, "budget", lanes)
    samples, breaks = [], []

    def pause(p):
        assert p == project and lanes._large == 1
        samples.append(p)
        return reason if len(samples) == 5 else None

    def rest(mode, elapsed):
        assert mode == "quiet" and lanes._active == lanes._large == 0
        breaks.append(elapsed)
        return 0

    monkeypatch.setattr(studio, "_analysis_pause", pause)
    monkeypatch.setattr(studio, "rest_ms", rest)
    with pytest.raises(ValueError, match="磁盘空间不足" if reason == "disk" else "资源紧张"):
        studio.command(request)
    assert set(project.iterdir()) == existing
    assert len(breaks) == 4 and lanes._active == 0
    result = studio.command(request)
    assert len(samples) == 13 and len(breaks) == 11
    assert len(result["variants"]) == 2
    for variant in result["variants"]:
        assert len(list(Path(variant["directory"]).glob("**/*.jpg"))) == 4
    assert studio.command(request)["recovered"]
    assert len(samples) == 13 and lanes._active == 0
    assert initial == {p: digest(p) for p in folder.rglob("*.jpg")}


def test_output_guard_includes_large_single_without_attempt(job, monkeypatch):
    folder, _, _ = job
    source = folder / "a" / "1.jpg"
    with source.open("ab") as stream:
        stream.truncate(32 * 1024**2)
    uid = studio.create("personal", folder)
    monkeypatch.setattr(studio, "_analysis_pause", lambda p: "pressure")
    monkeypatch.setattr(edit, "develop", lambda *_: pytest.fail("decoded under pressure"))
    with pytest.raises(ValueError, match="资源紧张"):
        studio.command({
            "id": uid, "action": "export", "revision": 0, "indices": [0],
            "kind": "JPEG", "side": 128,
        })
