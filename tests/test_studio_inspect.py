"""Synthetic focus, exposure and geometry checks. All evidence comes from local previews."""

import json

import cv2
import numpy as np
import pytest
from PIL import Image

from pixcull import studio
from pixcull import studio_inspect as lab


@pytest.mark.parametrize("levels", [[-2, 0, 2], [-2, -1, 0, 1, 2]])
def test_cycles_and_manual_splits(levels):
    series = levels + [x for x in levels if x] + [levels[-1]]
    frames = [
        {"i": i, "ev": ev, "camera": "A", "focal": 20, "local": i} for i, ev in enumerate(series)
    ]
    a, b = lab.brackets(frames, levels, 3, [])
    assert not a["missing"] and b["missing"] == [0] and b["repeat"] == [levels[-1]]
    assert len(lab.brackets(frames, levels, 3, [len(levels) + 1])) == 3
    frames[1]["focal"] = 50
    assert lab.brackets(frames, levels, 3, [])[1]["indices"] == [1]
    frames[0]["ev"] = None
    assert lab.brackets(frames, levels, 3, [])[0]["unknown"] == [0]


@pytest.mark.parametrize("shape", [(2, 1, 4), (2, 4)])
def test_architecture_lines_match_both_opencv_layouts(monkeypatch, shape):
    raw = np.array([[5, 10, 5, 90], [5, 10, 185, 10]], dtype=np.int32)
    monkeypatch.setattr(cv2, "HoughLinesP", lambda *a, **kw: raw.reshape(shape))
    lines = lab.lines(np.zeros((100, 200), np.uint8))
    assert [r["length"] for r in lines] == [180, 80]
    assert [r["vertical"] for r in lines] == [False, True]
    assert lines[0]["endX"] == 0.925 and lines[1]["endY"] == 0.9


def test_alignment_and_motion():
    raw = np.random.default_rng(1).integers(20, 225, (380, 500), np.uint8)
    shifted = cv2.warpAffine(raw, np.float32([[1, 0, 14], [0, 1, 8]]), (500, 380))
    shifted[170:260, 200:310] = 30
    matched = lab.analyze(cv2.cvtColor(shifted, cv2.COLOR_GRAY2RGB), [0.5, 0.5], 0.05, raw)
    assert matched["mapping"]["overlap"] > 90
    assert matched["point"] == pytest.approx([0.528, 0.521], abs=0.003)
    assert max(matched["change"]) > 0.6
    drift = np.roll(raw, 220, axis=1)
    assert lab.registration(raw, drift) is None
    blur = cv2.GaussianBlur(raw, (9, 9), 2)

    def contrast(image):
        return lab.sample(cv2.cvtColor(image, cv2.COLOR_GRAY2RGB), [0.5, 0.5], 0.08)["sharp"]

    assert contrast(raw) > contrast(blur)


def test_clipped_and_low_texture_unknown():
    rgb = np.full((260, 350, 3), 255, np.uint8)
    assert not lab.border(rgb)["box"]
    assert lab.sample(rgb, [0.4, 0.5], 0.08)["sharp"] is None
    rgb[80:, 90:250] = 0
    report = lab.analyze(rgb, [0.5, 0.5], 0.08)
    assert report["top"]["white"] > report["bottom"]["white"]
    assert report["border"]["touches"] and report["edges"]
    assert not lab.registration(rgb[:, :, 0], np.zeros_like(rgb[:, :, 0]))


def test_readonly_scene_analysis(tmp_path, monkeypatch):
    monkeypatch.setattr(studio, "_base", lambda: tmp_path / "local")
    folder = tmp_path / "scene"
    folder.mkdir()
    for i in range(3):
        Image.new("RGB", (90, 140), (228, i * 30, 0)).save(folder / f"sample{i}.png")
    uid = studio.create("personal", folder)
    req = {"action": "inspectScene", "id": uid, "revision": 0, "indices": [0, 1, 2], "reference": 1}
    result = studio.command(req)
    assert result["rows"][1]["mapping"] and not result["rows"][2]["mapping"]
    assert result["groups"][0]["unverified"]
    assert "sample" not in result["rows"][0]["border"]
    assert str(folder) not in json.dumps(result)
    for bad in [
        {"indices": [-1]},
        {"levels": [2, 0, 2]},
        {"point": [float("nan"), 0]},
        {"reference": 4},
        {"revision": 1},
    ]:
        with pytest.raises(ValueError):
            studio.command(req | bad)
    assert studio.command({"action": "open", "id": uid})["revision"] == 0


def test_cache_reuses_only_unchanged_images(tmp_path):
    import os

    path = tmp_path / "preview.png"
    Image.new("RGB", (120, 130), "white").save(path)
    before = path.stat()
    req = {}
    original = lab.run(req, [0], lambda _: path)
    hits = lab.measured.cache_info().hits
    lab.run({"point": [0.23, 0.78]}, [0], lambda _: path)
    assert hits + 1 == lab.measured.cache_info().hits
    other = path.with_name("other.png")
    Image.new("RGB", (120, 130), "black").save(other)
    os.utime(other, ns=(before.st_atime_ns, before.st_mtime_ns))
    other.replace(path)
    changed = lab.run(req, [0], lambda _: path)
    assert original["rows"][0]["top"]["white"] == 100
    assert changed["rows"][0]["top"]["black"] == 100


def test_panorama_reverse_missing_position_and_ambiguous():
    from pixcull.studio_panorama import layout

    req = {"width": 3, "height": 2, "sweep": "reverse"}
    assert layout(req, 5) == [2, 1, 0, 3, 4, None]
    assert layout(req | {"sweep": "snake"}, 5) == [0, 1, 2, None, 4, 3]
    assert layout(req | {"slots": [None, 1, 0, 2, 3, 4]}, 5)[0] is None
    with pytest.raises(ValueError):
        layout(req | {"slots": [1, 1, 0, 2, 3, 4]}, 5)
    with pytest.raises(ValueError):
        layout(req, 7)


def test_real_panorama_pixels_overlap_and_gap(tmp_path):
    from pixcull.studio_panorama import plan

    pixels = np.random.default_rng(817).integers(0, 255, (520, 640, 3), np.uint8)
    paths = [tmp_path / f"{i}.png" for i in range(3)]
    Image.fromarray(pixels[:, :400]).save(paths[0])
    Image.fromarray(pixels[:, 200:600]).save(paths[1])
    Image.new("RGB", (400, 520), "white").save(paths[2])
    req = {"width": 2, "height": 2, "sweep": "right"}
    data = plan(req, [0, 1, 2], paths.__getitem__)
    assert data["deliveryCount"] == 0
    assert data["cells"][3]["state"] == "gap"
    assert data["edges"][0]["measurement"]["overlap"] == pytest.approx(50, abs=2)
    assert data["edges"][1]["state"] == "unknown"
    swapped = plan(req | {"slots": [1, 0, 2, None]}, [0, 1, 2], paths.__getitem__)
    assert swapped["edges"][0]["state"] == "checkDirection"


def test_single_pano_position_missing_ev(tmp_path, monkeypatch):
    from pixcull.studio_panorama import plan

    files = [tmp_path / f"{i}.jpg" for i in range(5)]
    for f in files:
        Image.new("RGB", (80, 90), "blue").save(f)

    def metadata(p):
        i = int(p.stem)
        return {"local": i, "camera": "measured", "focal": 24, "ev": [-2, 0, 2, -2, 2][i]}

    monkeypatch.setattr(lab, "describe", metadata)
    data = plan({"width": 2, "height": 1, "bracket": True}, list(range(5)), files.__getitem__)
    assert [c["state"] for c in data["cells"]] == ["candidate", "missingEV"]
    assert data["cells"][1]["missing"] == [0]


@pytest.mark.parametrize("orientation", [1, 3, 6, 8])
def test_gallery_reduced_decode_is_upright_and_local(tmp_path, orientation):
    import io

    from PIL import ImageOps

    shape = (2600, 700)
    path = tmp_path / "test.jpg"
    picture = Image.new("RGB", shape, "red")
    picture.paste("green", (0, 0, 1200, 700))
    ex = Image.Exif()
    ex[274] = orientation
    ex[270] = "private"
    picture.save(path, quality=96, exif=ex)
    raw = path.read_bytes()
    with Image.open(path) as im:
        reference = ImageOps.exif_transpose(im)
        reference.thumbnail((420, 420), Image.Resampling.LANCZOS)
    with Image.open(io.BytesIO(studio._thumb(path, 1))) as card:
        assert max(card.size) == 420 and not card.getexif()
        assert (card.height > card.width) == (orientation in (6, 8))
        assert max(abs(a - b) for a, b in zip(card.size, reference.size, strict=True)) <= 1
        assert (
            np.mean(
                np.abs(np.asarray(card.resize(reference.size), dtype=float) - np.asarray(reference))
            )
            < 3
        )
    assert path.read_bytes() == raw


def test_ev_frame_membership_and_incomplete_cycle_is_never_guessed():
    sequence = [-2, 2, -2, 0, 2, None]
    records = [
        {"ev": ev, "i": i, "camera": "A", "focal": 20, "local": i}
        for i, ev in enumerate(sequence)
    ]
    cycle = lab.brackets(records, [-2, 0, 2], 4, [])
    assert cycle[0]["repeat"] == [-2] and cycle[0]["evFrames"][0]["indices"] == [0, 2]
    a, b, c = lab.brackets(records, [-2, 0, 2], 4, [2])
    assert a["missing"] == [0] and a["evFrames"][1]["indices"] == []
    assert b["boundary"] == "split" and b["indices"] == [2, 3, 4]
    assert c["boundary"] == "cycle" and c["unknown"] == [5]
    records[1]["local"] = -1
    assert lab.brackets(records, [-2, 0, 2], 4, [])[1]["boundary"] == "rewind"
    with pytest.raises(ValueError):
        lab.run({}, [], None)


def test_scene_download_rejects_reordered_and_identical_size_replacement(tmp_path, monkeypatch):
    import os

    monkeypatch.setattr(studio, "_base", lambda: tmp_path / "test")
    folder = tmp_path / "cards"
    folder.mkdir()
    for i in range(2):
        Image.new("RGB", (110, 80), "black").save(folder / f"{i}.jpg")
    uid = studio.create("personal", folder)
    query = {"action": "inspectScene", "id": uid, "revision": 0, "indices": [0, 1]}
    stamp = studio.command(query)["stamp"]
    verify = query | {"action": "sceneVerify", "stamp": stamp}
    assert studio.command(verify) == {"stamp": stamp}
    for bad in ({"indices": [1, 0]}, {"indices": [0, 0]}, {"stamp": None}, {"revision": False}):
        with pytest.raises(ValueError):
            studio.command(verify | bad)
    path = folder / "0.jpg"
    st = path.stat()
    copy = tmp_path / "copy.jpg"
    copy.write_bytes(path.read_bytes())
    os.utime(copy, ns=(st.st_atime_ns, st.st_mtime_ns))
    copy.replace(path)
    with pytest.raises(ValueError, match="选片顺序"):
        studio.command(verify)
    with pytest.raises(ValueError, match="选片顺序"):
        studio.command(verify | {"action": "panorama", "width": 2, "height": 1})


def test_horizon_recalculates_both_histograms_without_polluting_cached_geometry(tmp_path):
    path = tmp_path / "sky.png"
    img = Image.new("RGB", (150, 100), "black")
    img.paste("white", (0, 0, 150, 33))
    img.save(path)

    def inspect(horizon):
        return lab.run({"horizon": horizon}, [0], lambda _: path)["rows"][0]

    before = inspect(50)
    after = inspect(33)
    assert after["previewOrigin"] == "image" and after["boundaryY"] == 33
    assert after["top"]["white"] == after["bottom"]["black"] == 100
    assert sum(after["top"]["hist"] + after["bottom"]["hist"]) == 15000
    assert inspect(50) == before and before["top"]["white"] == 66
    for bad in (False, None, 2, 100, "33", 33.0):
        with pytest.raises(ValueError, match="分界线"):
            inspect(bad)


@pytest.mark.parametrize("embedded", [False, True])
def test_preview_origin_distinguishes_raw_thumbnail_and_development(tmp_path, monkeypatch, embedded):
    from types import SimpleNamespace

    from pixcull.io import loader

    class Raw:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def extract_thumb(self):
            if not embedded:
                raise loader.rawpy.LibRawNoThumbnailError("no preview")
            return SimpleNamespace(format="bitmap", data=self.postprocess())

        def postprocess(self, **kwargs):
            return np.full((80, 100, 3), 127, dtype=np.uint8)

    path = tmp_path / "test.nef"
    path.write_bytes(b"simulated")
    monkeypatch.setattr(loader.rawpy, "imread", lambda path: Raw())
    monkeypatch.setattr(lab, "describe", lambda path: {"raw": True})
    row = lab.run({}, [0], lambda _: path)["rows"][0]
    assert row["previewOrigin"] == ("embedded" if embedded else "developed")


def _sweep(depths, exposures=None):
    return [
        {
            "i": i,
            "focus": distance,
            "local": 100 + i,
            "camera": "c1",
            "focal": 90,
            "ev": exposures[i] if exposures else 0,
            "mapping": {"overlap": 100},
            "sample": {"sharp": 100 - 10 * abs(i - 2)},
        }
        for i, distance in enumerate(depths)
    ]


def test_focus_split_restart_reverse_exposure_and_unknown():
    from pixcull.studio_focus import sweeps

    frames = _sweep([1, 2, 3, 1, 2, 3, 2, 1, 0.5])
    groups = sweeps(frames, 6, [])
    assert [g["boundary"] for g in groups] == ["start", "restart", "reverse"]
    assert [g["direction"] for g in groups] == [1, 1, -1]
    assert [i for g in groups for i in g["indices"]] == list(range(9))
    assert sweeps(_sweep([1, 1, 1]), 6, [])[0]["kind"] == "burst"
    assert sweeps(_sweep([1, 1, 1], [-2, 0, 2]), 6, [])[0]["kind"] == "exposure"
    assert sweeps(_sweep([1, 2, 3], [-2, 0, 2]), 6, [])[0]["kind"] == "mixed"
    for v in (0, None, 0xFFFFFFFF):
        group = sweeps(_sweep([v, v, v]), 6, [])[0]
        assert group["kind"] == "unknown" and group["unverified"]
    assert sweeps(frames, 6, [1])[1]["boundary"] == "split"


@pytest.mark.parametrize(
    ("attr", "value", "reason"),
    [
        ("local", 150, "gap"),
        ("local", 85, "rewind"),
        ("camera", "c2", "camera"),
        ("focal", 65, "focal"),
        ("zone", "+08:00", "zone"),
    ],
)
def test_focus_sweep_boundaries(attr, value, reason):
    frames = _sweep([1, 2, 3, 4, 5])
    frames[-1][attr] = value
    assert lab.sweeps(frames, 6, [])[1]["boundary"] == reason
    for frame in frames:
        frame["focal"] = None
    assert lab.sweeps(frames, 6, [])[0]["unverified"]


def test_focus_coverage_layer_omission_endpoints_and_low_information():
    frames = _sweep([10, 11, 12, 13, 14, 15, 16])

    def assess(rows, excluded=()):
        group = lab.sweeps(rows, 6, [])[0]
        return lab.coverage(group, {r["i"]: r for r in rows}, excluded)

    assert assess(frames)["state"] == "interior"
    assert assess(frames, [2])["gaps"] == [{"kind": "excluded", "refs": [1, 3]}]
    assert assess(frames, [2])["loss"] == 10
    assert assess(frames[:2] + frames[3:])["gaps"] == [{"kind": "step", "refs": [1, 3]}]
    assert assess(frames[:3])["gaps"][0]["kind"] == "end"
    assert assess(frames[2:])["gaps"][0]["kind"] == "start"
    frames[0]["sample"]["partial"] = True
    assert assess(frames)["state"] == "unknown"
    for frame in frames:
        frame["sample"] = {"sharp": 20}
    assert assess(frames)["best"] is None
    frames[1]["sample"] = {"sharp": 200}
    frames[1]["mapping"] = None
    assert assess(frames)["best"] is None


def test_focus_reads_real_exif_and_rejects_invalid_subsets(tmp_path):
    from PIL.TiffImagePlugin import IFDRational

    rng = np.random.default_rng(9)
    raw = rng.integers(0, 255, (360, 480, 3), dtype=np.uint8)
    paths = []
    for i in range(5):
        rgb = raw.copy()
        if i != 2:
            rgb[125:235, 185:295] = cv2.GaussianBlur(raw[125:235, 185:295], (5, 5), 1)
        tags = Image.Exif()
        tags[37382] = IFDRational(40 + i, 100)
        tags[37386] = IFDRational(100, 1)
        tags[37380] = IFDRational(0, 1)
        tags[42033] = "TEST-PRIVATE"
        tags[36867] = f"2025:01:01 12:00:0{i}"
        path = tmp_path / f"{i}.jpg"
        Image.fromarray(rgb).save(path, quality=96, exif=tags)
        paths.append(path)

    def analyze(**args):
        return lab.run(args, list(range(5)), paths.__getitem__)

    data = analyze()
    assert "TEST-PRIVATE" not in json.dumps(data)
    group = data["sequences"][0]
    assert group["kind"] == "focus" and not group["unverified"]
    assert group["coverage"]["best"] == 2
    assert analyze(focusExcluded=[2])["sequences"][0]["coverage"]["best"] != 2
    for args in [
        {"focusSplit": [0]},
        {"focusExcluded": [0]},
        {"focusGap": False},
        {"focusSplit": [1, 1]},
        {"focusExcluded": [77]},
    ]:
        with pytest.raises(ValueError):
            analyze(**args)


def _layer_files(folder):
    from PIL.TiffImagePlugin import IFDRational

    folder.mkdir(exist_ok=True)
    rng = np.random.default_rng(123)
    raw = rng.integers(0, 255, (360, 480, 3), dtype=np.uint8)
    for i in range(4):
        tags = Image.Exif()
        tags[37382] = IFDRational(50 + i, 100)
        tags[37386] = IFDRational(90, 1)
        tags[37380] = IFDRational(0, 1)
        tags[42033] = "PRIVATE"
        tags[36867] = f"2025:01:01 12:00:0{i}"
        pixel = raw.copy()
        if i != 1:
            pixel[130:230, 190:290] = cv2.GaussianBlur(raw[130:230, 190:290], (5, 5), 1)
        Image.fromarray(pixel).save(folder / f"{i:02}.jpg", quality=95, exif=tags)


@pytest.fixture
def available_stack_budget(monkeypatch):
    # File integrity and archive round trips need a successful render. Tests
    # below and in the browser suite separately inject and release pressure.
    from pixcull.studio_resources import Budget

    monkeypatch.setattr(studio, "budget", Budget(probe=lambda: (0, 1)))


def test_stack_export_scoped_readback_immutable_and_return(
    tmp_path, monkeypatch, available_stack_budget
):
    import shutil
    from pathlib import Path

    import tifffile

    monkeypatch.setattr(studio, "_base", lambda: tmp_path.resolve() / "local")
    folder = tmp_path.resolve() / "scene"
    _layer_files(folder)
    before = [p.read_bytes() for p in sorted(folder.iterdir())]
    uid = studio.create("personal", folder)
    view = studio.command({"action": "open", "id": uid})
    req = {
        "id": uid,
        "indices": [0, 1, 2, 3],
        "revision": 0,
        "itemOrder": view["itemOrder"],
        "reference": 0,
    }
    check = studio.command(req | {"action": "inspectScene"})
    req.update(stamp=check["stamp"], frame=1, order=[3, 2, 1, 0], direction="reverse", cropSide=128)

    def batch(action, **kwargs):
        return studio.command(req | {"action": "stack" + action} | kwargs)

    with pytest.raises(ValueError, match="确认"):
        batch("Export")
    for override in [{"order": [1, 2, 3]}, {"focusSplit": [2]}, {"stamp": "old"}, {"frame": False}]:
        with pytest.raises(ValueError):
            batch("Export", confirm=True, **override)
    out = batch("Export", confirm=True)
    root = Path(out["directory"])
    assert "PRIVATE" not in json.dumps(out) and str(folder) not in json.dumps(out)
    files = sorted((root / "layers").iterdir())
    assert len(files) == 4 and tifffile.imread(files[0]).dtype == np.uint16
    assert [r["i"] for r in out["manifest"]["layers"]] == [3, 2, 1, 0]
    assert out["manifest"]["reference"] == 0 and out["manifest"]["reference"] != req["frame"]
    inode = files[0].stat().st_ino
    assert batch("Export", confirm=True) == out and files[0].stat().st_ino == inode
    assert batch("Read") == out
    with pytest.raises(ValueError, match="result"):
        batch("Compare")
    path = root / "result.tif"
    shutil.copyfile(files[2], path)
    pair = batch("Compare")["pair"]
    assert pair["result"]["preview"] == pair["source"]["preview"]
    xy = [round(x * n) for x, n in zip(check["rows"][1]["point"], (479, 359), strict=True)]
    assert pair["source"]["pixel"] == xy
    assert pair["source"]["box"] == [xy[0] - 64, xy[1] - 64, xy[0] + 64, xy[1] + 64]
    path.unlink()
    path.symlink_to(files[2])
    with pytest.raises(ValueError, match="链接"):
        batch("Compare")
    path.unlink()
    Image.new("RGB", (480, 360), "white").save(path)
    assert batch("Compare")["pair"]["result"] is None
    second = batch("Export", confirm=True, direction="forward", order=[0, 1, 2, 3])
    assert out["directory"] != second["directory"]
    files[0].write_bytes(b"changed")
    with pytest.raises(ValueError, match="图层"):
        batch("Read")
    assert before == [p.read_bytes() for p in sorted(folder.iterdir())]


def test_perspective_preview_and_out_of_bounds_protection(tmp_path):
    from pixcull import studio_perspective as arch

    im = np.full((280, 400, 3), 202, np.uint8)
    cv2.line(im, (105, 39), (76, 260), (25, 25, 25), 4)
    cv2.line(im, (295, 39), (324, 260), (25, 25, 25), 4)
    quad = [[0.25, 0.1], [0.75, 0.1], [0.84, 0.95], [0.16, 0.95]]
    protect = [[0.36, 0.31], [0.62, 0.58]]
    report = arch.project(im, quad, protect)
    assert abs(report["loss"] - 49.85) < 0.01
    assert report["protected"]["intact"] and report["protected"]["roundTrip"] < 0.001
    assert report["after"]["vertical"] < report["before"]["vertical"]
    assert not arch.project(im, quad, [[0.05, 0.1], [0.6, 0.6]])["protected"]["intact"]
    p = tmp_path / "test.png"
    Image.fromarray(im).save(p)
    req = {"quad": quad, "protect": protect}
    for rotate in range(4):
        result = arch.check(
            p, {"rotate": rotate, "mirror": True, "aspect": "1:1", "straighten": 3}, req
        )
        assert len(result["protected"]["edited"]) == 4
    outside = arch.check(p, {"aspect": "1:1"}, req | {"protect": [[0.01, 0.4], [0.99, 0.7]]})
    assert outside["protected"]["edited"] is None
    for invalid in [
        quad[::-1],
        quad[:3],
        [[False, 0], *quad[1:]],
        [[0.95, 0.95], *quad[1:]],
        [[0.9, -1], *quad[1:]],
        [[float("nan"), 0], *quad[1:]],
    ]:
        with pytest.raises(ValueError):
            arch.project(im, invalid, None)
    with pytest.raises(ValueError):
        arch.project(im, quad, protect[::-1])


def test_interior_layer_checks_alignment_material_and_difference(tmp_path):
    from pixcull.studio_interior import compare
    from pixcull.studio_shots import preview

    base = np.random.default_rng(27).integers(30, 220, (300, 400, 3), dtype=np.uint8)
    paths = [tmp_path / f"{i}.png" for i in range(3)]
    Image.fromarray(base).save(paths[0])
    other = np.roll(base, 14, axis=1)
    other[45:80, 75:100] = 255
    Image.fromarray(other).save(paths[1])
    Image.fromarray(base + 5).save(paths[2])
    raw = preview(
        {"text": "楼层,房间,机位,朝向,时段,用途\n1F,书房,01,东,昼,施工", "kind": "space"}
    )["items"][0]["raw"]
    req = {
        "row": raw,
        "layers": {"room": 0, "window": 1, "flash": 2},
        "surface": "mirror",
        "point": [0.5, 0.5],
    }
    report = compare(req, [0, 1, 2], paths.__getitem__)
    assert report["limited"] and not report["windowSkipped"]
    assert "疑似移机或变焦" in report["layers"][1]["warnings"]
    assert report["layers"][2]["edge"]["percent"] == 0
    assert report["layers"][2]["rgb"] is not None
    with pytest.raises(ValueError, match="缺少窗景"):
        compare(req | {"layers": {"room": 0, "flash": 2}}, [0, 2], paths.__getitem__)
    for bad in [{"room": 0, "ambient": 0}, {"room": False, "window": 2}, {"room": 2, "fake": 0}]:
        with pytest.raises(ValueError):
            compare(req | {"layers": bad}, [0, 2], paths.__getitem__)


def test_return_register_aliases_revision_and_stale_review(tmp_path):
    import shutil

    from pixcull.studio_returns import register, scan, selected

    doc = {"group": "a" * 64, "reference": 0}
    root = tmp_path / "stack"
    folder = root / "returns"
    folder.mkdir(parents=True)
    first = folder / "shot.jpg"
    second = folder / "shot.tif"
    Image.new("RGB", (120, 90), "red").save(first)
    Image.new("RGB", (120, 90), "blue").save(second)
    old = first.read_bytes()

    def record(work):
        return register(root, work, work[0]["ticket"], {"confirm": True})

    snapshot = scan(root, doc)
    assert {r["format"] for r in snapshot[0]["files"]} == {"JPEG", "TIFF"}
    assert snapshot[0]["files"][1]["layers"] is None
    assert record(snapshot)["version"] == 1
    assert not scan(root, doc)[0]["changed"]
    with pytest.raises(ValueError):
        selected(root, {"name": "../shot.jpg", "digest": "a"})
    Image.new("RGB", (120, 90), "orange").save(first)
    changed = scan(root, doc)
    assert "JPEG" in changed[0]["files"][0]["warnings"][0]
    with pytest.raises(ValueError, match="重新检查"):
        selected(root, snapshot[0]["files"][0])
    second.rename(folder / "copy.tif")
    with pytest.raises(ValueError):
        record(changed)
    modified = scan(root, doc)
    assert modified[0]["missing"] == ["shot.tif"]
    assert "可能另存改名" in modified[0]["files"][0]["warnings"]
    assert record(modified)["version"] == 2
    first.write_bytes(old)
    assert "曾见旧版内容" in scan(root, doc)[0]["files"][1]["warnings"]
    shutil.copyfile(first, folder / "shot.psd")
    assert not scan(root, doc)[0]["files"][-1]["readable"]
    with pytest.raises(ValueError, match="格式"):
        record(scan(root, doc))
    (folder / "alias.tif").symlink_to(first)
    with pytest.raises(ValueError, match="链接"):
        scan(root, doc)


def test_scene_relative_time_no_clock_guessing():
    from pixcull.studio_inspect import capture_delta

    a = {"i": 0, "local": 10.125, "camera": "a"}
    b = {"i": 1, "local": 10.5, "camera": "a"}
    assert capture_delta(a, b) == {"seconds": 0.375, "basis": "body"}
    assert capture_delta(a, b | {"camera": "b"})["seconds"] is None
    assert capture_delta(a, b | {"zone": "+01:00"})["seconds"] is None
    assert capture_delta(a | {"utc": 3601}, b | {"utc": 3600.75, "camera": "b"}) == {
        "seconds": -0.25,
        "basis": "offset",
    }
    assert capture_delta({"i": 2}, {"i": 3})["seconds"] is None


def test_same_name_return_branches_keep_pixels_and_refuse_stale_registration(tmp_path, monkeypatch):
    from pixcull import studio_returns as returns

    root = tmp_path / "group"
    inbox = root / "returns"
    inbox.mkdir(parents=True)
    doc = {"group": "a" * 64}
    path = inbox / "retouch.tiff"

    def make(color):
        Image.new("RGB", (32, 24), color).save(path)
        return returns.scan(root, doc)

    def register(work, parent, pick=None):
        return returns.register(
            root, work, work[0]["ticket"], {"confirm": True, "parent": parent, "picked": pick}
        )

    first = make("red")
    original = path.read_bytes()
    v1 = register(first, 0, path.name)
    with pytest.raises(ValueError, match="版本有变"):
        register(first, 0)
    register(make("green"), 1)
    latest = register(make("blue"), 1)
    assert [v["parent"] for v in latest["versions"]] == [0, 1, 1]
    assert latest["lastPick"]["version"] == 1
    assert latest["versions"][-1]["changed"] == [path.name]
    assert (root / v1["versions"][0]["archive"] / path.name).read_bytes() == original
    work = make("yellow")

    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr(studio, "_write", fail)
    with pytest.raises(OSError):
        register(work, 3)
    assert len(list(root.glob("revision-*"))) == 3 and returns.scan(root, doc)[0]["version"] == 3
    assert (root / v1["versions"][0]["archive"] / path.name).read_bytes() == original


def test_same_name_psd_concurrent_registration(tmp_path):
    import struct
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from pixcull import studio_returns as returns

    root = tmp_path / "group"
    inbox = root / "returns"
    inbox.mkdir(parents=True)
    doc = {"group": "b" * 64}
    path = inbox / "retouch.psd"
    header = (
        b"8BPS" + struct.pack(">H6xHIIHH", 1, 3, 16, 32, 8, 3) + struct.pack(">IIIH", 0, 0, 0, 0)
    )
    path.write_bytes(header + bytes([70]) * (16 * 32 * 3))
    barrier = Barrier(2)

    def submit(_):
        work = returns.scan(root, doc)
        barrier.wait(timeout=3)
        try:
            return returns.register(
                root, work, work[0]["ticket"], {"confirm": True, "picked": path.name}
            )
        except ValueError as error:
            assert "正在写入" in str(error) or "有变" in str(error)
            return None

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(submit, range(2)))
    assert results.count(None) == 1
    archive = next(root.glob("revision-*")) / path.name
    path.write_bytes(header + bytes([80]) * (16 * 32 * 3))
    work = returns.scan(root, doc)
    result = returns.register(root, work, work[0]["ticket"], {"confirm": True})
    assert result["lastPick"]["version"] == 1
    assert result["versions"][1]["changed"] == [path.name]
    assert archive.read_bytes() != path.read_bytes()
    assert len(list(root.glob("revision-*"))) == 2


def test_archive_restored_stack_keeps_same_version_and_digest_after_repeat(
    tmp_path, monkeypatch, available_stack_budget
):
    from pathlib import Path

    monkeypatch.setattr(studio, "_base", lambda: tmp_path.resolve() / "studio")
    folder = tmp_path.resolve() / "scene"
    _layer_files(folder)
    uid = studio.create("personal", folder)

    def request(project):
        view = studio.command({"action": "open", "id": project})
        req = {
            "id": project,
            "indices": [0, 1, 2, 3],
            "revision": 0,
            "itemOrder": view["itemOrder"],
            "reference": 0,
        }
        check = studio.command(req | {"action": "inspectScene"})
        return req | {
            "stamp": check["stamp"],
            "frame": 1,
            "order": [0, 1, 2, 3],
            "direction": "forward",
            "confirm": True,
        }

    req = request(uid)
    root = Path(studio.command(req | {"action": "stackExport"})["directory"])
    path = root / "returns" / "v1.tif"
    Image.new("RGB", (300, 120), "orange").save(path)
    report = studio.command(req | {"action": "stackScan"})["returns"]
    studio.command(
        req
        | {"action": "stackRegister", "ticket": report["ticket"], "parent": 0, "picked": path.name}
    )
    key = studio.command(
        req | {"action": "archiveSave", "destination": str(tmp_path.resolve()), "rights": "私用"}
    )["key"]
    for reused in (False, True):
        restored = studio.command({"action": "archiveRestore", "confirm": True, "key": key})
        assert restored["reused"] is reused
        read = studio.command(request(restored["id"]) | {"action": "stackScan"})
        assert read["returns"]["lastPick"]["version"] == 1
        group = Path(read["directory"])
        assert group.name == root.name and group.parent != root.parent
        assert next(group.glob("revision-*/v1.tif")).read_bytes() == path.read_bytes()
        assert len(list(group.glob("revision-*"))) == 1

def _macro_regions(tmp_path):
    from PIL.TiffImagePlugin import IFDRational

    base = np.random.default_rng(345).integers(0, 255, (360, 480, 3), dtype=np.uint8)
    paths = []
    for i in range(7):
        rgb = base.copy()
        for x, peak in ((120, 2), (240, 4)):
            if i != peak:
                block = base[120:240, x - 52 : x + 52]
                sigma = 0.55 + 0.17 * abs(peak - i)
                rgb[120:240, x - 52 : x + 52] = cv2.GaussianBlur(block, (7, 7), sigma)
        rgb[120:240, 304:424] = 95
        tags = Image.Exif()
        tags[37382] = IFDRational(40 + i, 100)
        tags[37386] = IFDRational(100, 1)
        tags[37380] = IFDRational(0, 1)
        tags[42033] = "PRIVATE-CAMERA"
        tags[36867] = f"2025:01:01 12:00:0{i}"
        path = tmp_path / f"{i:02}.jpg"
        Image.fromarray(rgb).save(path, quality=98, exif=tags)
        paths.append(path)
    return paths


def test_local_probe_resists_scaling_and_tracks_native_pixels():
    base = np.random.default_rng(991).integers(0, 255, (400, 520, 3), dtype=np.uint8)
    shifted = base.copy()
    shifted[136:264, 194:326] = base[139:267, 187:319]
    mat = cv2.getRotationMatrix2D((260, 200), 0, 1.04)
    mat[:, 2] += [5, -3]
    source = cv2.warpAffine(shifted, mat, (520, 400))
    mapping = lab.registration(*[cv2.cvtColor(a, cv2.COLOR_RGB2GRAY) for a in (base, source)])
    assert mapping is not None
    result = lab._match_detail(source, base, [0.5, 0.5], 0.08, mapping)
    assert result["status"] == "aligned"
    assert result["offset"] == pytest.approx([7, -3], abs=1)
    assert result["point"] == pytest.approx([0.524, 0.485], abs=0.003)
    assert result["sample"] == lab.sample(source, result["point"], 32 / mapping["scale"] / 400)
    region = lab._overlap_polygon(mapping, (520, 400), base.shape[:2])
    assert len(region) >= 4 and np.all((np.array(region) >= 0) & (np.array(region) <= 1))


def test_local_probe_refuses_ambiguous_drift_and_cropped_anchors():
    base = np.random.default_rng(112).integers(0, 255, (400, 520, 3), dtype=np.uint8)
    m = {"matrix": [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], "scale": 1.0}
    repeat = np.tile(base[:6, :6], (66, 86, 1))
    for src, ref, pt, failure in [
        (repeat, repeat, [0.5, 0.5], "ambiguous"),
        (np.roll(base, 40, axis=1), base, [0.5, 0.5], "mismatch"),
        (np.roll(base, 10, axis=1), base, [0.5, 0.5], "drift"),
        (base, base, [0.05, 0.5], "edge"),
        (base, np.full_like(base, 90), [0.5, 0.5], "flat"),
    ]:
        assert lab._match_detail(src, ref, pt, 0.08, m) == {"status": failure}


def test_focus_three_areas_skip_different_peaks_and_reuse_cache(tmp_path):
    paths = _macro_regions(tmp_path)
    areas = [{"point": [x, 0.5], "radius": 0.08} for x in (0.25, 0.5, 0.75)]
    params = {"focusAlign": True, "focusAreas": areas}

    def inspect(ids, **changes):
        return lab.run(params | changes, ids, paths.__getitem__)

    ids = list(range(7))
    baseline = inspect(ids)
    assert "PRIVATE-CAMERA" not in json.dumps(baseline)

    def report(result):
        return [r["segments"][0]["coverage"] for r in result["focusAreas"]]

    a, b, c = report(baseline)
    assert (a["best"], b["best"], c["state"]) == (2, 4, "unknown")
    assert a["state"] == b["state"] == "interior"
    misses = lab._focus_probe.cache_info().misses
    for peak in [2, 4]:
        for mask, kind in [(True, "excluded"), (False, "step")]:
            out = (
                inspect(ids, focusExcluded=[peak])
                if mask
                else inspect([i for i in ids if i != peak])
            )
            a, b, c = report(out)
            risk, clear = (a, b) if peak == 2 else (b, a)
            assert risk["gaps"] == [{"kind": kind, "refs": [peak - 1, peak + 1]}]
            assert clear["state"] == "interior"
            assert c["state"] == "unknown" and c["best"] is None
    assert lab._focus_probe.cache_info().misses == misses
    for bad in (
        {"focusAlign": 1},
        {"focusAreas": [{}]},
        {"focusAreas": areas * 3},
        {"focusAreas": areas * 2},
        {"focusAreas": [{"point": [1, True], "radius": 0.08}]},
    ):
        with pytest.raises(ValueError):
            inspect(ids, **bad)


def test_focus_trial_checks_stamps_scope_reuse_and_no_mutation(tmp_path, monkeypatch):
    monkeypatch.setattr(studio, "_base", lambda: tmp_path / "local")
    folder = tmp_path / "scene"
    folder.mkdir()
    files = _macro_regions(folder)
    item = studio.create("personal", folder)
    job = studio.command({"action": "open", "id": item})
    base = {
        "id": item,
        "revision": 0,
        "indices": [0, 1, 3, 4, 5, 6],
        "focusAlign": True,
        "focusAreas": [{"point": [x, 0.5], "radius": 0.08} for x in (0.25, 0.5, 0.75)],
    }
    scene = studio.command(base | {"action": "inspectScene"})
    req = base | {
        "action": "focusTrial",
        "candidate": 2,
        "start": 0,
        "stamp": scene["stamp"],
        "itemOrder": job["itemOrder"],
    }
    misses = lab._focus_probe.cache_info().misses
    result = studio.command(req)
    assert lab._focus_probe.cache_info().misses == misses + 3
    assert result["order"] == list(range(7))
    a, b, c = result["regions"]
    assert a["before"]["state"] == "check" and a["after"]["state"] == "interior"
    assert b["after"]["best"] == b["before"]["best"] == 4
    assert c["after"]["state"] == c["before"]["state"] == "unknown"
    assert "PRIVATE-CAMERA" not in str(result) and str(folder) not in str(result)
    for change in (
        {"candidate": True},
        {"candidate": 1},
        {"start": 1},
        {"stamp": ""},
        {"itemOrder": "stale"},
        {"focusAreas": []},
        {"trialStamp": "stale"},
    ):
        with pytest.raises(ValueError):
            studio.command(req | change)
    for invalid in ({"camera": "another"}, {"focus": None}, {"focus": 0.41}, {"ev": 1}):
        with monkeypatch.context() as m:
            original = lab.describe
            m.setattr(
                lab,
                "describe",
                lambda path, read=original, bad=invalid: (
                    read(path) | (bad if path == files[2] else {})
                ),
            )
            with pytest.raises(ValueError):
                studio.command(req)
    separate = studio.command(req | {"focusSplit": [5]})
    assert separate["order"] == list(range(5))
    files[2].write_bytes(files[4].read_bytes())
    with pytest.raises(ValueError, match="原片已变更"):
        studio.command(req | {"trialStamp": result["trialStamp"]})
    assert studio.command({"action": "open", "id": item})["revision"] == 0


def test_focus_plane_shift_glint_and_error_floor_are_distinct():
    rng = np.random.default_rng(741)
    base = rng.integers(5, 220, (400, 520, 3), dtype=np.uint8)
    source = base.copy()
    source[144:256, 194:326] = cv2.GaussianBlur(base[144:256, 194:326], (7, 7), 1.4)
    m = {"matrix": [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], "scale": 1.0, "error": 0.4}

    def change(src, reference=base):
        return lab._match_detail(src, reference, [0.5, 0.5], 0.08, m)["change"]

    assert change(source) == "steady"
    assert change(np.roll(base, 5, axis=0)) == "shift"
    other = base.copy()
    base[190:194, 253:257] = 255
    other[202:206, 261:265] = 255
    assert change(other) == "glint"
    m["error"] = 2.2
    assert change(np.roll(base, 5, axis=0)) == "uncertain"

def test_missing_depth_survives_excluding_its_neighbor_or_trimming_away_peak(tmp_path):
    paths = _macro_regions(tmp_path)
    ids = [0, 1, 3, 4, 5, 6]
    params = {"focusAlign": True, "point": [0.25, 0.5]}

    def check(frames, exclusions, ref):
        outcome = lab.run(
            params | {"focusExcluded": exclusions, "reference": ref}, frames, paths.__getitem__
        )
        return outcome["sequences"][0]["coverage"]

    assert check(ids, [], 0)["gaps"] == [{"kind": "step", "refs": [1, 3]}]
    assert check(ids, [1], 0)["gaps"] == [{"kind": "step", "refs": [0, 3]}]
    assert check(ids, [3], 0)["gaps"] == [{"kind": "step", "refs": [1, 4]}]
    assert check(list(range(7)), [0, 1, 2], 4)["state"] != "interior"

def test_stack_consistent_reference_depth_order_shared_names_and_pressure_rollback(
    tmp_path, monkeypatch
):
    import shutil
    from pathlib import Path

    monkeypatch.setattr(studio, "_base", lambda: tmp_path / "session")

    def open_project(label):
        folder = tmp_path / label
        _layer_files(folder)
        uid = studio.create("personal", folder)
        view = studio.command({"action": "open", "id": uid})
        req = {
            "id": uid,
            "revision": 0,
            "indices": [0, 1, 2, 3],
            "reference": 0,
            "frame": 1,
            "itemOrder": view["itemOrder"],
            "direction": "farFirst",
            "order": [3, 2, 1, 0],
        }
        inspected = studio.command(req | {"action": "inspectScene"})
        return req | {"stamp": inspected["stamp"], "action": "stackExport", "confirm": True}

    a, b = open_project("group-a"), open_project("group-b")
    p = studio._project(a["id"])
    old = {file.name for file in p.iterdir()}
    signals = iter([False, True])
    with monkeypatch.context() as m:
        m.setattr(studio.budget, "suspend_analysis", lambda _: next(signals))
        with pytest.raises(ValueError, match="清理临时图层"):
            studio.command(a)
    assert old == {file.name for file in p.iterdir()}
    with monkeypatch.context() as m:
        m.setattr(studio.budget, "suspend_analysis", lambda _: False)
        first, second = studio.command(a), studio.command(b)
        near = studio.command(a | {"direction": "nearFirst", "order": [0, 1, 2, 3]})
    assert near["manifest"]["depthOrder"] == "nearFirst"
    assert first["manifest"]["depthOrder"] == "farFirst"
    assert first["manifest"]["reference"] == 0
    assert first["manifest"]["group"] != second["manifest"]["group"]
    assert first["manifest"]["layers"] == second["manifest"]["layers"]
    with pytest.raises(ValueError, match="不同参考帧"):
        studio.command(a | {"reference": 1})
    assert studio.command(a | {"reference": 1, "action": "stackRead"}) == first
    root = Path(first["directory"])
    shutil.copyfile(root / "layers/layer-03.tif", root / "result.tif")
    compare = {"action": "stackCompare", "cropSide": 128, "anchor": "95-5", "focusAlign": True}
    with pytest.raises(ValueError, match="result"):
        studio.command(b | compare)
    paired = studio.command(a | compare)["pair"]
    assert paired["reference"] == 0 and paired["frame"] == 1
    assert paired["source"]["pixel"] == [455, 18]
    assert paired["source"]["box"] == [391, 0, 480, 82]
    assert paired["source"]["preview"] == paired["result"]["preview"]
    for invalid in (1, [], "100-50", "edge"):
        with pytest.raises(ValueError, match="九个"):
            studio.command(a | compare | {"anchor": invalid})
    with pytest.raises(ValueError, match="当前段"):
        studio.command(a | {"focusSplit": [1], "order": [3, 2, 1]})


def test_facade_vanishing_directions_need_independent_spread_and_support():
    from pixcull.studio_perspective import directions

    def vertical(x, top):
        return {"vertical": True, "x": x, "y": 1.0, "endX": top, "endY": 0.0}

    edges = [vertical(x, x * 0.8 + 0.1) for x in [0.1, 0.35, 0.6, 0.9]]
    tilted = edges + [vertical(0.88, 0.99)]
    result = directions(tilted, (480, 360))["vertical"]
    assert result["state"] == "estimate" and result["point"] == pytest.approx([0.5, -4.0])
    assert result["support"] == [0, 1, 2, 3] and result["residual"] < 0.001
    rows = [
        {"vertical": False, "x": v["y"], "y": v["x"], "endX": v["endY"], "endY": v["endX"]}
        for v in edges
    ]
    assert directions(rows, (360, 480))["horizontal"]["point"] == pytest.approx([-4.0, 0.5])
    assert directions(edges[:2] * 7, (480, 360))["vertical"]["state"] == "sparse"
    lines = [vertical(x, x + 0.0002 * x) for x in [0.1, 0.3, 0.6, 0.95]]
    assert directions(lines, (480, 360))["vertical"]["state"] == "parallel"
    assert (
        "point"
        not in directions(
            [vertical(x, x * 0.8 + 0.1) for x in [0.4, 0.45, 0.50, 0.55]], (480, 360)
        )["vertical"]
    )


def test_facade_zone_round_trip_mirror_rotation_crop_and_malformed_input(tmp_path):
    from pixcull.studio_perspective import check

    path = tmp_path / "room.png"
    Image.new("RGB", (521, 330), "white").save(path)
    zones = [
        {"kind": "sign", "box": [[0.01, 0.03], [0.12, 0.15]]},
        {"kind": "furniture", "box": [[0.45, 0.49], [0.53, 0.55]]},
        {"kind": "facade", "box": [[0.25, 0.28], [0.72, 0.7]]},
    ]
    request = {"quad": [[0.15, 0.15], [0.85, 0.15], [0.91, 0.9], [0.09, 0.9]], "zones": zones}
    for turn in range(4):
        for mirror in [False, True]:
            edits = {"rotate": turn, "mirror": mirror, "aspect": "1:1", "straighten": -4, "y": -10}
            report = check(path, edits, request)
            first, second, third = report["zones"]
            assert first["edited"] is None and not first["intact"]
            assert second["intact"] and second["edited"] and third["intact"]
            assert all(
                max(row["editedRoundTrip"], row["roundTrip"]) < 0.001 for row in report["zones"]
            )
            assert report["protected"] == first
    for override in (
        {"zones": zones * 3},
        {"zones": [{"kind": "door", "box": zones[0]["box"]}]},
        {"zones": [None]},
        {"protect": zones[0]["box"]},
    ):
        with pytest.raises(ValueError):
            check(path, {}, request | override)


def _interior_series(folder):
    folder.mkdir(exist_ok=True)
    from PIL.TiffImagePlugin import IFDRational

    base = np.random.default_rng(17).integers(35, 200, (330, 460, 3), dtype=np.uint8)
    for i in range(6):
        rgb = base.copy()
        if i in (1, 3):
            rgb[60:110, 75:134] = 235
            rgb[160:212, 280:320] = 15
        if i in (2, 3):
            rgb[:, :, 0] += 24
        exif = Image.Exif()
        if i != 5:
            exif[37380] = IFDRational(i % 2, 1)
        Image.fromarray(rgb).save(folder / f"{i:02}.jpg", quality=99, exif=exif)


def test_interior_binding_precedes_decode_cross_view_and_confirmed_sheet(tmp_path, monkeypatch):
    from pixcull.studio_interior import verify_binding
    from pixcull.studio_shots import preview

    monkeypatch.setattr(studio, "_base", lambda: tmp_path / "local")
    folder = tmp_path / "site"
    _interior_series(folder)
    uid = studio.create("personal", folder)
    view = studio.command({"id": uid, "action": "open"})
    a, b, c, d = preview(
        {
            "kind": "space",
            "text": "楼层,房间,机位,朝向,时段,用途\n"
            "1F,展厅,01,东,白天,作品集\n1F,展厅,02,东,白天,作品集\n"
            "1F,展厅,01,东,夜景,作品集\n1F,展厅,01,东,白天,施工",
        }
    )["items"]
    req = {
        "action": "sceneInterior",
        "id": uid,
        "revision": 0,
        "itemOrder": view["itemOrder"],
        "indices": [0, 1],
        "layers": {"room": 0, "window": 1},
        "point": [0.5, 0.5],
        "surface": "glass",
        "row": a["raw"],
        "siteLinks": [a | {"indices": [0, 1]}, b | {"indices": [2, 3]}, d | {"indices": [0]}],
    }
    report = studio.command(req)
    assert "展厅" not in str(report) and "00.jpg" not in str(report)
    check = report["layers"][1]
    assert (
        check["confidence"] == "limited" and "窗景补偿不低于室内，请核对曝光" in check["warnings"]
    )
    assert len(check["marks"]) >= 2 and all(m["kind"] in {"edge", "change"} for m in check["marks"])
    assert check["marks"][0]["target"] == pytest.approx(check["marks"][0]["base"], abs=0.003)
    for extra in (
        {"siteLinks": [a | {"indices": [0]}, b | {"indices": [1]}]},
        {"siteLinks": [a | {"indices": [0, 1]}, c | {"indices": [1]}]},
        {"siteLinks": []},
        {"siteLinks": [a | {"indices": [False, 1]}]},
        {"itemOrder": "old"},
        {"skipWindow": True},
    ):
        with pytest.raises(ValueError):
            studio.command(req | extra)
    review = req | {"action": "sceneVerify", "stamp": report["stamp"]}
    assert studio.command(review)["stamp"] == report["stamp"]
    with pytest.raises(ValueError, match="冲突"):
        studio.command(review | {"siteLinks": [*req["siteLinks"], c | {"indices": [1]}]})
    state = {
        "revision": 0,
        "brief": {
            "ready": True,
            "revision": 0,
            "brief": {"items": [a | {"indices": [0]}, b | {"indices": [1]}]},
        },
    }
    with pytest.raises(ValueError, match="机位"):
        verify_binding(req, [0, 1], state, 6)
    with pytest.raises(ValueError, match="取消"):
        verify_binding(req, [0, 1], {"brief": {"brief": {"cancelled": [1]}}}, 6)
    assert studio.command({"id": uid, "action": "open"})["revision"] == 0


def test_return_listing_probe_is_read_only_and_identifies_rename_without_decode(
    tmp_path, monkeypatch
):
    from pixcull import studio_returns as returns

    root = tmp_path / "focus"
    folder = root / "returns"
    folder.mkdir(parents=True)
    doc = {"group": "a" * 64, "layers": [{"size": [90, 60]}]}
    a = folder / "view.jpg"
    b = folder / "view.tif"
    Image.new("RGB", (90, 60), "red").save(a)
    Image.new("RGB", (100, 100), "green").save(b)
    work = returns.scan(root, doc)
    before = work[0]
    assert all("同名不同格式" in str(f["warnings"]) for f in before["files"])
    assert "尺寸不同" in str(before["files"][1]["warnings"])
    result = returns.register(root, work, before["ticket"], {"confirm": True, "picked": b.name})
    assert before["watch"] != result["watch"]
    fresh = returns.scan(root, doc)[0]
    assert fresh["ticket"] == result["ticket"] and fresh["watch"] == result["watch"]
    monkeypatch.setattr(returns, "digest", lambda p: pytest.fail("probe read return bytes"))
    monkeypatch.setattr(returns, "_info", lambda p: pytest.fail("probe opened return image"))
    assert returns.watch(root, doc["group"]) == result["watch"]
    b.rename(folder / "revision.tif")
    assert returns.watch(root, doc["group"]) != result["watch"]


def test_large_return_pressure_refuses_first_decode_and_rolls_back_staging(tmp_path, monkeypatch):
    from pixcull import studio_returns as returns

    root = tmp_path / "focus"
    folder = root / "returns"
    folder.mkdir(parents=True)
    doc = {"group": "6" * 64}
    for name in ("a.png", "b.png"):
        Image.new("RGB", (30, 40), "green").save(folder / name)
    with (folder / "b.png").open("ab") as f:
        f.truncate(32 * 1024**2)
    with monkeypatch.context() as m:
        m.setattr(returns, "_info", lambda p: pytest.fail("high load attempted inspection"))
        with pytest.raises(ValueError, match="繁忙"):
            returns.scan(root, doc, pressured=lambda: True)
    work = returns.scan(root, doc)
    signals = iter((False, True))
    with pytest.raises(ValueError, match="繁忙"):
        returns.register(
            root, work, work[0]["ticket"], {"confirm": True}, pressured=lambda: next(signals)
        )
    assert not list(root.glob("revision-*")) and not list(tmp_path.glob(".returns-*.json"))
    assert [p.name for p in root.iterdir()] == ["returns"]
    assert len(list(folder.iterdir())) == 2

def test_srgb_profile_reused_without_sharing_frame_pixels(monkeypatch):
    import io

    from PIL import ImageCms

    from pixcull import studio_edit

    calls = []
    real = ImageCms.createProfile

    def track(space):
        calls.append(space)
        return real(space)

    monkeypatch.setattr(ImageCms, "createProfile", track)
    studio_edit._srgb_bytes.cache_clear()
    try:
        dark = np.zeros((20, 30, 3), "uint16")
        bright = np.full_like(dark, 65535)
        first = studio_edit._finish(dark, "", "sRGB")
        second = studio_edit._finish(bright, "", "sRGB")
        assert first is second and isinstance(first, bytes) and not calls
        assert (
            "srgb" in ImageCms.getProfileName(ImageCms.ImageCmsProfile(io.BytesIO(second))).lower()
        )
        assert not dark.any() and bright.min() == 65535
    finally:
        studio_edit._srgb_bytes.cache_clear()


def test_fixed_export_profile_preserves_builtin_srgb_color_and_immutable_bytes(monkeypatch):
    import hashlib
    import io

    from PIL import ImageCms

    from pixcull import studio_edit

    expected = "e7090962136d96db06f12093bef69811ebdf22c93e23308117125d1fa926367e"
    reference = ImageCms.createProfile("sRGB")
    lab = ImageCms.createProfile("LAB")
    # Include primaries, neutrals, dark values and an evenly spaced RGB cube.
    levels = np.unique(np.r_[0, 1, 2, 10, 11, 12, np.arange(0, 256, 15), 254]).astype(np.uint8)
    colors = np.stack(np.meshgrid(levels, levels, levels), axis=-1).reshape((-1, len(levels), 3))
    rgb = Image.fromarray(colors)
    baseline = ImageCms.profileToProfile(rgb, reference, lab, outputMode="LAB")

    def reject_dynamic(*args, **kwargs):
        pytest.fail("sRGB must not depend on the process start time")

    monkeypatch.setattr(ImageCms, "createProfile", reject_dynamic)
    for _ in range(2):
        studio_edit._srgb_bytes.cache_clear()
        fixed = studio_edit._srgb_bytes()
        assert hashlib.sha256(fixed).hexdigest() == expected
        profile = ImageCms.ImageCmsProfile(io.BytesIO(fixed))
        assert "No copyright, use freely" in ImageCms.getProfileInfo(profile)
        actual = ImageCms.profileToProfile(rgb, profile, lab, outputMode="LAB")
        delta = np.abs(np.asarray(actual).astype(np.int16) - np.asarray(baseline).astype(np.int16))
        assert delta.max() <= 1
