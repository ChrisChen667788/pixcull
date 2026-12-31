import json
from pathlib import Path

import pytest
from PIL import Image, ImageCms

from pixcull import studio_color as color

SPEC = {
    "point": [0.5, 0.5],
    "role": "source",
    "use": "check",
    "camera": 1,
    "covered": 0,
    "segment": 1,
    "subject": 0,
}


def images(folder, values, profile=None):
    result = []
    if profile is None:
        profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    for i, value in enumerate(values):
        path = folder / f"{i}.png"
        Image.new("RGB", (150, 100), value).save(path, icc_profile=profile)
        result.append(path)
    return result


def proof(files, settings=None):
    indices = list(range(len(files)))
    req = {
        "target": "srgb",
        "frame": 0,
        "samples": [SPEC | x for x in (settings or [{} for _ in files])],
    }
    return color.inspect(req, indices, files.__getitem__)["rows"]


def test_missing_invalid_raw_proxies_are_never_guessed(tmp_path):
    files = images(tmp_path, ["gray"] * 4)
    Image.new("RGB", (100, 100), "tan").save(files[1])
    Image.new("RGB", (100, 100), "tan").save(files[2], icc_profile=b"invalid")
    files[-1] = tmp_path / "synthetic.cr3"
    files[-1].write_bytes(b"Not a TIFF ICC container")
    data = proof(files, [{}, {"role": "proxy"}, {"role": "output"}, {}])
    assert [row["role"] for row in data] == ["source", "proxy", "output", "raw"]
    assert [row["state"] for row in data] == ["embedded", "unknown", "invalid", "unknown"]
    assert data[0]["risk"] == 0 and data[0]["overlay"]
    assert all(row["risk"] is None and row["sample"] is None for row in data[1:])
    assert str(tmp_path) not in json.dumps(data)


def test_tagged_wide_gamut_synthetic_chart_and_no_file_changes(tmp_path):
    path = Path("/System/Library/ColorSync/Profiles/AdobeRGB1998.icc")
    if not path.exists():
        pytest.skip("Apple system Adobe RGB test profile not installed")
    files = images(tmp_path, [(0, 255, 0), (128, 128, 128)], path.read_bytes())
    before = [p.read_bytes() for p in files]
    wide, neutral = proof(files)
    assert wide["risk"] == 100 and neutral["risk"] == 0
    assert before == [p.read_bytes() for p in files]


def test_grey_binding_and_no_stale_reference(tmp_path):
    files = images(tmp_path, [(140, 132, 120)] * 8)
    data = proof(
        files,
        [
            {"use": "grey"},
            {"camera": 2},
            {"camera": 2, "use": "grey"},
            {},
            {"segment": 2},
            {},
            {"use": "intent"},
            {"camera": 0},
        ],
    )
    assert [row["reference"] for row in data] == [0, None, 2, 0, None, None, None, None]
    data = proof(
        files,
        [
            {"use": "grey"},
            {"use": "intent"},
            {},
            {"use": "grey", "covered": 10},
            {},
            {"use": "grey", "point": [0, 0]},
            {},
            {},
        ],
    )
    assert all(row["reference"] is None for row in data[1:])


def test_face_jump_is_subject_specific_and_occlusion_blocks_comparison(tmp_path):
    files = images(
        tmp_path, [(112, 80, 50), (158, 81, 51), (110, 80, 51), (154, 84, 60), (100, 81, 50)]
    )
    sample = {"use": "face", "subject": 1}
    data = proof(files, [sample, sample, sample | {"subject": 2}, sample | {"covered": 10}, sample])
    assert data[1]["faceDelta"] == {"from": 0, "rgb": [46, 1, 1], "flag": True}
    assert all(row["faceDelta"] is None for row in data[2:])


@pytest.mark.parametrize(
    "spec",
    [{"point": [-1, 0]}, {"segment": True}, {"covered": 101}, {"role": "raw"}, {"subject": 50}],
)
def test_invalid_sampling_stops_before_read(spec):
    with pytest.raises(ValueError, match="取样"):
        proof([None], [spec])


def test_unknown_target_does_not_fallback(monkeypatch, tmp_path):
    monkeypatch.setattr(color, "_P3", tmp_path / "missing.icc")
    with pytest.raises(ValueError, match="目标"):
        color._destination("p3")


def test_print_proof_requires_output_device_profile(tmp_path):
    import base64
    import io

    files = images(tmp_path, ["tomato"])
    srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    for value in (None, "notbase64", base64.b64encode(srgb).decode()):
        with pytest.raises(ValueError):
            color.soft_proof({"paper": value}, [0], files.__getitem__)
    print_icc = Path("/System/Library/ColorSync/Profiles/Generic CMYK Profile.icc")
    if not print_icc.is_file():
        pytest.skip("CMYK fixture unavailable")
    req = {"paper": base64.b64encode(print_icc.read_bytes()).decode()}
    before = files[0].read_bytes()
    proof = color.soft_proof(req, [0], files.__getitem__)
    assert proof["web"] != proof["print"]
    for k in ("web", "print"):
        with Image.open(io.BytesIO(base64.b64decode(proof[k]))) as image:
            assert image.size == (150, 100) and image.info.get("icc_profile")
            assert not image.getexif()
    assert files[0].read_bytes() == before
    Image.new("RGB", (55, 55)).save(files[0])
    with pytest.raises(ValueError, match="嵌入"):
        color.soft_proof(req, [0], files.__getitem__)


def _dng(path, entries, *, thumbnail=False, sub=None):
    import numpy as np
    import tifffile

    def tags(data):
        return [(code, 7, len(blob), blob, False) for code, blob in data]

    with tifffile.TiffWriter(path) as file:
        if thumbnail:
            file.write(
                np.zeros((16, 24, 3), np.uint8),
                photometric="rgb",
                subfiletype=1,
                subifds=1 if sub else None,
                metadata=None,
                extratags=tags(entries),
            )
        if not thumbnail or sub:
            file.write(
                np.zeros((32, 48), np.uint16),
                photometric=32803,
                metadata=None,
                extratags=tags(sub or entries),
            )
    return path


def test_capture_and_current_dng_profiles_are_separate_from_thumbnail(tmp_path):
    srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    lab = ImageCms.ImageCmsProfile(ImageCms.createProfile("LAB")).tobytes()
    files = [
        _dng(tmp_path / "thumb.dng", [(34675, srgb)], thumbnail=True),
        _dng(tmp_path / "sensor.dng", [(34675, srgb)], thumbnail=True, sub=[(34675, lab)]),
        _dng(tmp_path / "pair.dng", [(50831, lab), (50833, srgb)]),
        _dng(tmp_path / "invalid.dng", [(50831, srgb), (50833, b"not ICC")]),
        _dng(tmp_path / "conflict.dng", [(50831, srgb)], thumbnail=True, sub=[(50831, lab)]),
    ]
    data = proof(files)
    assert data[0]["state"] == "unknown" and data[0]["reason"] == "previewOnly"
    assert data[1]["state"] == "embedded" and data[1]["directory"] == "SubIFD 1"
    assert [r["kind"] for r in data[2]["profiles"]] == ["current", "capture"]
    assert data[2]["profiles"][1]["sha256"] == data[1]["sha256"] != data[2]["sha256"]
    assert data[3]["state"] == "invalid"
    assert data[4]["state"] == "unknown" and data[4]["reason"] == "conflict"
    assert all(
        row["role"] == "raw" and row["risk"] is None and row["gamut"] is None for row in data
    )


def test_icc_alarm_known_chart_neutral_axis_bounds_and_transforms_once(tmp_path, monkeypatch):
    import base64
    import io

    import numpy as np

    wide = Path("/System/Library/ColorSync/Profiles/AdobeRGB1998.icc")
    if not wide.is_file():
        pytest.skip("Need a tagged wide gamut chart")
    profile = wide.read_bytes()
    files = images(tmp_path, ["gray"] * 3, profile)
    chart = Image.new("RGB", (192, 128), (127, 127, 127))
    chart.paste((0, 255, 0), (48, 32, 144, 96))
    chart.save(files[0], icc_profile=profile)
    original = [p.read_bytes() for p in files]
    called = []
    build = color._converters

    def instrument(p, d):
        called.append(1)
        return build(p, d)

    monkeypatch.setattr(color, "_converters", instrument)
    first, second, third = proof(files)
    assert len(called) == 1
    assert first["gamut"] == 25 and first["bounds"] == [0.25, 0.25, 0.75, 0.75]
    assert first["gamutPixels"] == 96 * 64
    assert second["gamut"] == third["gamut"] == 0
    assert "simulation" not in second and "overlay" not in third

    def layer(key):
        with Image.open(io.BytesIO(base64.b64decode(first[key]))) as im:
            assert im.format == "PNG" and not im.getexif()
            return np.asarray(im)

    mask = np.any(layer("overlay") != layer("screen"), axis=2)
    assert mask.sum() == 96 * 64 and mask[32:96, 48:144].all()
    assert layer("simulation").shape == layer("screen").shape
    assert (layer("drift")[64, 96] == [255, 187, 40]).all()
    assert original == [p.read_bytes() for p in files]


def test_body_segments_order_missing_metadata_and_no_serial_leak(tmp_path):
    from contextlib import nullcontext

    from PIL.ExifTags import IFD

    files = images(tmp_path, ["gray"] * 8)
    for n, (body, clock, zone) in enumerate(
        [
            ("unit-A", "10:00", "+08:00"),
            ("unit-B", "10:01", "+08:00"),
            ("unit-A", "10:16", "+08:00"),
            ("unit-A", "10:32", "+08:00"),
            ("unit-B", "10:10", "+08:00"),
            ("unit-A", "10:11", None),
            ("00000", "10:12", None),
            ("unit-B", None, None),
        ]
    ):
        ex = Image.Exif()
        ex[272] = "camera"
        ex[306] = "2025:01:01 10:01:02"
        fields = {42033: body}
        if zone:
            fields[36881] = zone
        if clock:
            fields[36867] = "2025:01:01 " + clock + ":00"
        ex[IFD.Exif] = fields
        Image.new("RGB", (90, 70), "gray").save(files[n], exif=ex)
    result = color.suggest({"minutes": 15}, list(range(8)), files.__getitem__, nullcontext)
    assert "unit-" not in json.dumps(result) and "+08:00" not in json.dumps(result)
    rows = result["groups"]
    assert [r["camera"] for r in rows] == [1, 2, 1, 1, 2, 1, 0, 2]
    assert [r["segment"] for r in rows] == [1, 1, 1, 2, 3, 4, 5, 6]
    assert [r["reason"] for r in rows] == [
        "start",
        None,
        None,
        "gap",
        "reverse",
        "zone",
        "noBody",
        "noTime",
    ]
    with pytest.raises(ValueError):
        color.suggest({"minutes": True}, [0], files.__getitem__, nullcontext)


def test_grey_relative_neutral_and_scene_rebinding(tmp_path):
    files = images(
        tmp_path,
        [
            (134, 125, 110),
            (130, 130, 130),
            (138, 122, 117),
            (128, 129, 130),
            (160, 80, 66),
            (128, 130, 129),
            (120, 121, 120),
        ],
    )
    grey = {"use": "grey"}
    data = proof(
        files,
        [grey, {"camera": 2}, grey | {"camera": 2}, {}, grey, {}, {"camera": 2, "segment": 2}],
    )
    assert [r["reference"] for r in data] == [0, None, 2, 0, None, None, None]
    first = data[3]["grey"]
    assert first["frame"] == 0 and first["relative"][0] < 1 < first["relative"][2]
    assert first["relative"][1] == 1 and data[4]["greyIssue"] == "uneven"


def test_coverage_and_matching_cheek_width_and_clipping(tmp_path):
    files = images(
        tmp_path, [(108, 87, 52), (138, 78, 54)] + [(121, 106, 71)] * 6 + [(255, 122, 132)]
    )
    spec = {"use": "face", "subject": 2, "width": 12, "area": "left"}
    data = proof(
        files,
        [
            spec,
            spec,
            spec | {"mask": 5},
            spec,
            spec | {"area": "right"},
            spec | {"width": 7, "area": "right"},
            spec | {"segment": 2},
            spec | {"point": [1, 0]},
            spec,
        ],
    )
    assert data[1]["facePair"]["previous"]["size"] == 13
    assert data[1]["faceDelta"]["flag"]
    assert data[2]["coverage"] == 22.2 and data[2]["faceIssue"] == "covered"
    assert [r["faceIssue"] for r in data[3:]] == [
        "priorBlocked",
        "region",
        "region",
        "scene",
        "edge",
        "clip",
    ]
    assert all(r["faceDelta"] is None for r in data[2:])
    for bad in ({"mask": 512}, {"mask": True}, {"area": "other"}, {"width": 6}):
        with pytest.raises(ValueError):
            proof(files, [spec | bad] * len(files))

def test_raw_capture_groups_use_camera_container_not_preview_or_filesystem(tmp_path, monkeypatch):
    from contextlib import nullcontext

    import numpy as np
    import tifffile

    from pixcull import studio_field

    def box(kind, payload):
        return (len(payload) + 8).to_bytes(4, "big") + kind + payload

    def exif(tags):
        data = Image.Exif()
        data.update(tags)
        return data.tobytes()[6:]

    header = box(b"ftyp", b"crx ") + box(b"CMT1", exif({272: "camera"}))
    extra = box(b"CMT2", exif({42033: "body-77", 36867: "2024:08:21 12:05:00"}))
    false = box(b"PRVW", box(b"CMT2", exif({42033: "other", 36867: "2025:12:12 05:00:00"})))
    raw = tmp_path / "body.cr3"
    raw.write_bytes(header + extra + false)
    thumb = tmp_path / "preview-only.cr3"
    thumb.write_bytes(header + false)
    digital = tmp_path / "body.dng"
    tifffile.imwrite(
        digital,
        np.zeros((32, 32), np.uint16),
        photometric=32803,
        metadata=None,
        extratags=[
            (272, "s", 0, "camera", False),
            (50735, "s", 0, "body-77", False),
            (36867, "s", 0, "2024:08:21 12:06:00", False),
        ],
    )
    monkeypatch.setattr(studio_field, "load_preview", lambda *a: pytest.fail("decoded a RAW"))
    result = color.suggest(
        {"minutes": 10}, [0, 1, 2], [raw, digital, thumb].__getitem__, nullcontext
    )
    assert [(r["camera"], r["segment"]) for r in result["groups"]] == [(1, 1), (1, 1), (0, 2)]
    assert result["groups"][2]["reason"] == "noBody"
    assert "body-77" not in str(result)
    assert all(row["state"] == "unknown" for row in proof([raw, thumb]))


def test_alarm_does_not_label_neutral_greys_or_untagged_copies(tmp_path):
    import numpy as np

    values = np.tile(np.arange(256, dtype=np.uint8)[None, :, None], (16, 1, 3))
    srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    paths = [tmp_path / "embedded.png", tmp_path / "stripped.png"]
    for p, profile in zip(paths, [srgb, None], strict=True):
        Image.fromarray(values).save(p, icc_profile=profile)
    known, missing = proof(paths)
    assert known["gamutPixels"] == 0 and known["risk"] == 0
    assert missing["gamut"] is None and missing["risk"] is None

def test_cr3_capture_profile_is_independent_from_embedded_jpeg_and_camera_is_readable(tmp_path):
    from io import BytesIO

    from pixcull.studio_field import capture_info

    def box(kind, body):
        return (len(body) + 8).to_bytes(4, "big") + kind + body

    def tags(values):
        ex = Image.Exif()
        ex.update(values)
        return ex.tobytes()[6:]

    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    jpeg = BytesIO()
    Image.new("RGB", (900, 600), "red").save(jpeg, "JPEG", icc_profile=profile)
    preview = box(b"PRVW", bytes(12) + len(jpeg.getvalue()).to_bytes(4, "big") + jpeg.getvalue())
    capture = box(b"CMT2", tags({42033: "body-7", 36867: "2024:03:01 23:04:01"}))
    paths = [tmp_path / "thumbnail.cr3", tmp_path / "tagged.cr3"]
    for path, extra in zip(paths, [{}, {34675: profile}], strict=True):
        path.write_bytes(
            box(b"ftyp", b"crx ")
            + box(b"CMT1", tags({272: "PC", 274: 8, **extra}))
            + capture
            + preview
        )
    assert capture_info(paths[0]) == capture_info(paths[1])
    untagged, tagged = proof(paths)
    assert untagged["state"] == "unknown" and not untagged["profiles"]
    assert tagged["state"] == "embedded" and tagged["profiles"][0]["directory"] == "CMT1"
    assert not any(
        row.get(k) for k in ("overlay", "sample", "screen") for row in (untagged, tagged)
    )


@pytest.mark.parametrize("target", ["srgb", "p3"])
def test_srgb_grid_has_no_gamut_warnings_in_srgb_and_display_p3(tmp_path, target):
    import numpy as np

    if target == "p3" and not Path("/System/Library/ColorSync/Profiles/Display P3.icc").is_file():
        pytest.skip("Display P3 profile required")
    grid = np.stack(np.meshgrid(*([np.linspace(0, 255, 17, dtype="uint8")] * 3)), axis=-1).reshape(
        17, 289, 3
    )
    path = tmp_path / "ramp.png"
    Image.fromarray(grid).save(
        path, icc_profile=ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    )
    result = color.inspect({"target": target, "frame": 0, "samples": [SPEC]}, [0], lambda _: path)[
        "rows"
    ][0]
    assert result["gamutPixels"] == 0 and result["bounds"] is None

def test_matching_proof_layers_share_one_lossless_encoding_on_request(tmp_path, monkeypatch):
    files = images(tmp_path, [(128, 128, 128)])
    legacy = proof(files)[0]
    seen = []
    original = color._png

    def count(a):
        seen.append(a.shape)
        return original(a)

    monkeypatch.setattr(color, "_png", count)
    req = {"target": "srgb", "frame": 0, "samples": [SPEC], "shareLayers": True}
    compact = color.inspect(req, [0], files.__getitem__)["rows"][0]
    assert seen == [(100, 150, 3)]
    assert set(compact["sameAsScreen"]) == {"simulation", "overlay", "drift"}
    for k in compact.pop("sameAsScreen"):
        assert k not in compact
        compact[k] = compact["screen"]
    assert compact == legacy

def test_cached_transforms_match_cold_layers_and_never_cache_images(tmp_path, monkeypatch):
    monkeypatch.setattr(color, "_PROOFS", {})
    calls = []
    original = color._converters

    def build(p, d):
        calls.append(1)
        return original(p, d)

    monkeypatch.setattr(color, "_converters", build)
    files = images(tmp_path, ["green", "red"])
    req = {"frame": 0, "samples": [SPEC, SPEC], "target": "srgb", "shareLayers": True}
    initial = color.inspect(req, [0, 1], files.__getitem__)
    view = dict(req, frame=1, action="colorView", binding=initial["binding"], stamp="test")
    row = color.inspect(view, [0, 1], files.__getitem__)["rows"][0]
    assert len(calls) == 1 and row["screen"] != initial["rows"][0]["screen"]
    assert row["screen"] == proof(files[1:])[0]["screen"]
    assert len(calls) == 2
    for i in range(3):
        blob = bytearray(ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes())
        blob[80:84] = f"test{i}"[-4:].encode("ascii")
        Image.new("RGB", (60, 60), "red").save(files[0], icc_profile=bytes(blob))
        color.inspect(req, [0, 1], files.__getitem__)
    assert len(color._PROOFS) == 2 and len(calls) >= 5
