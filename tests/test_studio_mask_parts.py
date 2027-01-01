import numpy as np
import pytest

from pixcull import studio_edit as edit

BASE = {"x": 0.25, "y": 0.5, "rx": 0.16, "ry": 0.2, "feather": 0.25}
MASK = BASE | {"amount": 100, "tool": "dodge"}


@pytest.mark.parametrize(
    ("op", "left", "right"),
    [("add", True, True), ("subtract", True, False), ("intersect", False, False)],
)
def test_boolean_masks_use_cropped_coordinates(op, left, right):
    part = BASE | {"op": op, "x": 0.75}
    data = edit.validate({"masks": [MASK | {"parts": [part]}]})
    pixels = np.full((48, 80, 3), 20000, np.uint16)
    edit._adjust(pixels, data)
    assert (pixels[24, 20, 0] > 20000) == left
    assert (pixels[24, 60, 0] > 20000) == right
    assert pixels[24, 40, 0] == 20000


def test_same_shape_once_and_no_hidden_negative_or_unsupported_operations():
    base = np.full((48, 80, 3), 20000, np.uint16)
    twice = edit._adjust(base.copy(), {"masks": [MASK | {"parts": [BASE | {"op": "add"}]}]})
    once = edit._adjust(base.copy(), {"masks": [MASK]})
    assert np.array_equal(twice, once)
    for invalid in (
        {"parts": [BASE | {"op": "bad"}]},
        {"parts": [BASE | {"op": "add"}] * 13},
        {"parts": [BASE | {"op": "add", "rx": -1}]},
        {"region": "hair", "tool": "spot"},
    ):
        with pytest.raises(ValueError):
            edit.validate({"masks": [MASK | invalid]})


def test_curve_all_65536_codes_and_matching_native_export(tmp_path):
    from pathlib import Path

    import tifffile
    from PIL import Image

    path = tmp_path / "ramp.tif"
    ramp = np.arange(65536, dtype="uint16").reshape((256, 256))
    pixels = np.stack([ramp, ramp[::-1], ramp.T], axis=-1)
    tifffile.imwrite(path, pixels, photometric="rgb")
    recipe = {"curve": [0, 0, 30000, 65535, 65535]}
    report = edit.curve_proof(path, recipe)
    result = edit.export(tmp_path, [(path.name, path, recipe)], "TIFF16", 65535, {"space": "sRGB"})
    target = Path(result["directory"]) / result["mapping"][path.name]
    actual = tifffile.imread(target)
    expected = np.rint(np.interp(pixels, [0, 16384, 32768, 49152, 65535], recipe["curve"])).astype(
        "uint16"
    )
    np.testing.assert_array_equal(actual, expected)
    assert report["low"] == (actual == 0).sum(axis=(0, 1)).tolist()
    assert report["high"] == (actual == 65535).sum(axis=(0, 1)).tolist()
    with Image.open(target) as photo:
        assert photo.info.get("icc_profile")
    for points in [[0, 1, 2, 1, 3], [True, 1, 2, 3, 4], [0] * 4, [0, 2, 4, 6, 65536]]:
        with pytest.raises(ValueError):
            edit.validate({"curve": points})


@pytest.mark.parametrize("orientation", range(1, 9))
@pytest.mark.parametrize("mirror", [True, False])
def test_anchored_mask_exact_original_oriented_pixels_after_recrop(tmp_path, orientation, mirror):
    from PIL import Image

    path = tmp_path / "oriented.jpg"
    exif = Image.Exif()
    exif[274] = orientation
    Image.new("RGB", (240, 160), (120, 80, 45)).save(path, exif=exif)
    base = edit._decode(path)
    mask = MASK | {
        "x": 0.45,
        "y": 0.59,
        "rx": 0.25,
        "ry": 0.085,
        "parts": [BASE | {"x": 0.5, "rx": 0.04, "op": "subtract"}],
    }
    full = edit._adjust(base.copy(), {"masks": [mask]})
    mask["anchor"] = {}
    mask["parts"][0]["anchor"] = {}
    for aspect in ("1:1", "16:9", "4:5"):
        v = {
            "aspect": aspect,
            "mirror": mirror,
            "rotate": orientation % 4,
            "x": -41,
            "y": 15,
            "masks": [mask],
        }
        actual = edit.develop(path, v, 65535)
        expected = edit._geometry(full, v, 65535)
        np.testing.assert_allclose(actual.astype(int), expected.astype(int), atol=1)
    assert mask["anchor"] == {}


def test_shape_external_to_new_crop_does_not_wrap_and_returns_deterministically(tmp_path):
    from PIL import Image

    path = tmp_path / "gray.png"
    Image.new("RGB", (640, 120), "gray").save(path)
    original = {"aspect": "1:1", "x": -100}
    anchored = MASK | {"anchor": original}
    moved = {"aspect": "1:1", "x": 100, "masks": [anchored]}
    assert np.all(edit.develop(path, moved, 65535) == 128 * 257)
    expected = edit.develop(path, original | {"masks": [MASK]}, 65535)
    restored = edit.develop(path, original | {"masks": [anchored]}, 65535)
    np.testing.assert_allclose(restored.astype(int), expected.astype(int), atol=1)
    with pytest.raises(ValueError):
        edit.validate({"masks": [MASK | {"anchor": {"masks": []}}]})


@pytest.mark.parametrize("kind", ["png", "tif"])
@pytest.mark.parametrize("orientation", range(1, 9))
def test_native_depth_orientation_precedes_mask_and_crop(tmp_path, kind, orientation):
    """A labelled ramp must point the same way in the gallery and native edit."""
    import tifffile
    from PIL import Image, ImageOps

    path = tmp_path / f"test.{kind}"
    codes = (np.arange(80 * 120, dtype=np.uint16) * 5 + 23).reshape(80, 120)
    if kind == "png":
        exif = Image.Exif()
        exif[274] = orientation
        Image.fromarray(codes).save(path, exif=exif)
    else:
        tifffile.imwrite(
            path, np.repeat(codes[:, :, None], 3, axis=2),
            photometric="rgb", extratags=[(274, "H", 1, orientation, False)],
        )
    before = path.read_bytes()
    ref = Image.fromarray(codes)
    ref.getexif()[274] = orientation
    expected = np.repeat(np.asarray(ImageOps.exif_transpose(ref))[:, :, None], 3, axis=2)
    actual = edit._decode(path)
    assert actual.dtype == np.uint16
    np.testing.assert_array_equal(actual, expected)
    for mirror in (False, True):
        for aspect in ("16:9", "4:5", "1:1"):
            view = {"aspect": aspect, "rotate": 1, "mirror": mirror}
            masked = edit._adjust(expected.copy(), {"masks": [MASK]})
            target = edit._geometry(masked, view, 65535)
            recipe = view | {"masks": [MASK | {"anchor": {}}]}
            result = edit.develop(path, recipe, 65535)
            np.testing.assert_allclose(result.astype(int), target.astype(int), atol=1)
    assert before == path.read_bytes()


def test_all_native_gray_values_and_profile(tmp_path):
    """Independent integer oracle, including exact half ties and the shorter last interval."""
    from io import BytesIO
    from pathlib import Path

    import tifffile
    from PIL import Image, ImageCms

    ramp = np.arange(65536, dtype="uint16").reshape((256, 256))
    path = tmp_path / "neutral.tif"
    tifffile.imwrite(path, np.repeat(ramp[..., None], 3, axis=2), photometric="rgb")
    original = path.read_bytes()
    spaces = {"sRGB": "srgb"}
    if Path("/System/Library/ColorSync/Profiles/Display P3.icc").is_file():
        spaces["P3"] = "display p3"
    x = [0, 16384, 32768, 49152, 65535]
    for y in (x, [0, 0, 27001, 65535, 65535], [1, 1001, 2001, 47111, 65534]):
        codes = []
        for i in range(4):
            width = x[i + 1] - x[i]
            for step in range(width):
                q, r = divmod(y[i] * width + step * (y[i + 1] - y[i]), width)
                codes.append(q + int(2 * r > width or (2 * r == width and q % 2)))
        codes.append(y[-1])
        expected = np.array(codes, dtype="uint16").reshape((256, 256))
        proof = edit.curve_proof(path, {"curve": y})
        assert proof["low"] == [codes.count(0)] * 3
        assert proof["high"] == [codes.count(65535)] * 3
        for space, description in spaces.items():
            exported = edit.export(
                tmp_path, [(path.name, path, {"curve": y})], "TIFF16", 65535, {"space": space}
            )
            output = Path(exported["directory"]) / exported["mapping"][path.name]
            data = tifffile.imread(output)
            assert data.dtype == np.uint16 and data.shape == (256, 256, 3)
            with Image.open(output) as image:
                profile = ImageCms.ImageCmsProfile(BytesIO(image.info["icc_profile"]))
                assert description in ImageCms.getProfileDescription(profile).lower()
            for channel in range(3):
                np.testing.assert_array_equal(data[:, :, channel], expected)
            assert path.read_bytes() == original


def test_lossless_png_decode_failure_never_falls_back_to_eight_bits(tmp_path, monkeypatch):
    from PIL import Image

    ramp = np.arange(8 * 12, dtype=np.uint16).reshape(8, 12) + 2048
    path = tmp_path / "depth.png"
    Image.fromarray(ramp).save(path)
    before = path.read_bytes()
    monkeypatch.setattr(edit.cv2, "imread", lambda *_: None)
    with pytest.raises(ValueError, match="高位深 PNG"):
        edit._decode(path)
    assert path.read_bytes() == before
    normal = tmp_path / "normal.png"
    Image.new("RGB", (12, 8), (10, 30, 90)).save(normal)
    assert edit._decode(normal)[0, 0].tolist() == [2570, 7710, 23130]


@pytest.mark.parametrize("layout", ["planar", "rgb", "gray"])
def test_native_oriented_tiff_preserves_channels_and_rejects_missing_codec(
    tmp_path, monkeypatch, layout
):
    import tifffile

    ramp = np.arange(24 * 32, dtype=np.uint16).reshape(24, 32)
    rgb = np.stack([ramp, ramp + 1021, ramp + 58017], axis=2)
    path = tmp_path / "channel.tiff"
    kw = {"extratags": [(274, "H", 1, 6, False)]}
    if layout == "gray":
        tifffile.imwrite(path, ramp, photometric="minisblack", **kw)
        rgb = np.repeat(ramp[:, :, None], 3, axis=2)
    elif layout == "planar":
        tifffile.imwrite(
            path, rgb.transpose(2, 0, 1), photometric="rgb", planarconfig="separate", **kw
        )
    else:
        tifffile.imwrite(path, rgb, photometric="rgb", compression="deflate", **kw)
    before = path.read_bytes()
    np.testing.assert_array_equal(edit._decode(path), np.rot90(rgb, -1))

    def unavailable(*args, **kwargs):
        raise ValueError("missing decoder")

    monkeypatch.setattr(tifffile.TiffPage, "asarray", unavailable)
    with pytest.raises(ValueError, match="无法无损读取"):
        edit._decode(path)
    assert path.read_bytes() == before


def test_color_png_with_different_channel_low_bits_needs_a_native_decoder(tmp_path, monkeypatch):
    rgb = np.arange(9 * 12 * 3, dtype=np.uint16).reshape(9, 12, 3) + 8192
    path = tmp_path / "channels.png"
    assert edit.cv2.imwrite(str(path), rgb[:, :, ::-1])
    before = path.read_bytes()
    np.testing.assert_array_equal(edit._decode(path), rgb)
    monkeypatch.setattr(edit.cv2, "imread", lambda *_: (rgb >> 8).astype(np.uint8))
    with pytest.raises(ValueError, match="高位深 PNG"):
        edit._decode(path)
    assert path.read_bytes() == before


@pytest.mark.parametrize("orientation", range(1, 9))
@pytest.mark.parametrize("mirror", [True, False])
def test_inverse_brush_step_matches_native_projection_and_cache(tmp_path, orientation, mirror):
    from PIL import Image

    path = tmp_path / "asymmetric.jpg"
    exif = Image.Exif()
    exif[274] = orientation
    Image.new("RGB", (319, 207), "gray").save(path, exif=exif)
    native = (207, 319) if orientation > 4 else (319, 207)
    original = {"aspect": "3:2", "rotate": 3, "mirror": not mirror, "straighten": -3}
    part = BASE | {"x": 0.5, "anchor": original, "op": "subtract"}
    for index, aspect in enumerate(("1:1", "4:5", "16:9")):
        recipe = {
            "aspect": aspect, "x": -20, "y": 15, "mirror": mirror,
            "rotate": (orientation + index) % 4, "straighten": 2,
            "masks": [MASK | {"anchor": {}, "parts": [part]}],
        }
        delta = []
        data = edit.jpeg(path, recipe, 200, motion=delta)
        cached = []
        assert edit.jpeg(path, recipe, 200, motion=cached) == data and cached == delta
        transform = np.array(delta).reshape(2, 3)
        here = edit._placed(recipe, native)["masks"][0]["parts"][0]
        centre = np.array([here["x"], here["y"]])
        np.testing.assert_allclose(transform @ [*centre, 1], [0.5, 0.5], atol=1e-10)
        for step in ([0.05, 0], [0, -0.005]):
            x, y = transform @ [*(centre + step), 1]
            moved = part | {"x": x, "y": y}
            updated = recipe | {"masks": [MASK | {"anchor": {}, "parts": [moved]}]}
            result = edit._placed(updated, native)["masks"][0]["parts"][0]
            np.testing.assert_allclose([result["x"], result["y"]], centre + step, atol=1e-10)
    assert part["x"] == part["y"] == 0.5 and part["anchor"] == original
