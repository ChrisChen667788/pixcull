"""Review metadata classes without publishing or printing a location."""

import json
from pathlib import Path

import pytest
from PIL import Image, PngImagePlugin

from pixcull import studio
from pixcull.studio_privacy import inspect, verify_stripped


@pytest.mark.parametrize("kind", ["JPEG", "PNG", "TIFF", "TIFF16"])
def test_preflight_output_and_reread(kind, tmp_path, monkeypatch):
    monkeypatch.setattr(studio, "_base", lambda: tmp_path / "home")
    folder = tmp_path / "photos"
    folder.mkdir()
    image = Image.new("RGB", (120, 100), "blue")
    path = folder / "a.jpg"
    private = Image.Exif()
    private[270] = "secret-street"
    private[34853] = {1: "N", 2: (31.0, 20.0, 0.0), 3: "E", 4: (120.0, 55.0, 0.0)}
    image.save(path, exif=private)
    before = path.read_bytes()
    project = studio.create("personal", folder)
    req = {"id": project, "indices": [0], "revision": 0}
    check = studio.command(req | {"action": "locationReview"})
    assert set(check["rows"][0]["hints"]) == {"description", "gps"}
    assert "secret-street" not in json.dumps(check)
    result = studio.command(
        req | {"action": "export", "side": 100, "kind": kind, "output": {"location": "strip"}}
    )
    target = Path(result["directory"]) / result["mapping"]["a.jpg"]
    with Image.open(target) as im:
        im.load()
        verify_stripped(im)
    assert path.read_bytes() == before


def test_png_and_packet_residue(tmp_path):
    im = Image.new("RGB", (90, 64))
    meta = PngImagePlugin.PngInfo()
    meta.add_text("XML:com.adobe.xmp", "<city>hidden</city>")
    p = tmp_path / "info.png"
    im.save(p, pnginfo=meta)
    with Image.open(p) as png:
        assert "xmp" in inspect(png)
        with pytest.raises(ValueError):
            verify_stripped(png)


def test_location_values_require_single_confirmed_frame_and_clear_on_source_change(
    tmp_path, monkeypatch
):
    folder = tmp_path / "cards"
    folder.mkdir()
    monkeypatch.setattr(studio, "_base", lambda: tmp_path / "local")
    exif = Image.Exif()
    exif[270] = "Sample City"
    exif[34853] = {1: "S", 2: (12.0, 30.0, 0.0), 3: "E", 4: (35.0, 0.0, 0.0)}
    path = folder / "a.jpg"
    Image.new("RGB", (120, 80)).save(path, exif=exif)
    uid = studio.create("personal", folder)
    order = studio.command({"id": uid, "action": "open"})["itemOrder"]
    req = {
        "id": uid,
        "revision": 0,
        "itemOrder": order,
        "indices": [0],
        "action": "locationDetail",
        "confirm": True,
    }
    result = studio.command(req)
    assert result["places"] == ["Sample City"] and result["coordinates"] == [-12.5, 35]
    for invalid in ({"indices": [0, 0]}, {"confirm": 1}, {"itemOrder": None}, {"revision": False}):
        with pytest.raises(ValueError):
            studio.command(req | invalid)
    path.write_bytes(b"invalid")
    with pytest.raises(ValueError, match="变更"):
        studio.command(req)


def test_embedded_thumbnail_only_decodes_a_bounded_jpeg():
    import base64
    import io
    import struct

    from pixcull.studio_privacy import _embedded

    payload = io.BytesIO()
    Image.new("RGB", (32, 20)).save(payload, format="JPEG", comment=b"hidden")
    thumb = payload.getvalue()

    def sample(off):
        raw = b"Exif\0\0II" + struct.pack("<HIHIH", 42, 8, 0, 14, 2)
        raw += struct.pack("<HHIIHHIII", 513, 4, 1, off, 514, 4, 1, len(thumb), 0) + thumb
        buf = io.BytesIO()
        Image.new("RGB", (60, 30)).save(buf, "JPEG", exif=raw)
        return Image.open(buf)

    with sample(44) as im:
        assert "thumbnail" in inspect(im)
        data = base64.b64decode(_embedded(im))
        assert b"hidden" not in data and Image.open(io.BytesIO(data)).size == (32, 20)
    with sample(90000) as im:
        assert _embedded(im) is None


@pytest.mark.parametrize("level", ["habitat", "sensitive"])
@pytest.mark.parametrize("kind", ["JPEG", "PNG", "TIFF", "TIFF16"])
def test_wildlife_no_private_names_metadata_or_receipts_in_shared_tree(
    level, kind, tmp_path, monkeypatch
):
    import xml.etree.ElementTree as ET

    from pixcull.studio_edit import receipt_path

    monkeypatch.setattr(studio, "_base", lambda: tmp_path / "local")
    folder = tmp_path / "photos"
    folder.mkdir()
    name = "DemoPark_31.2500N_120.7500E"
    exif = Image.Exif()
    exif[270] = name
    exif[34853] = {1: "N", 2: (31.0, 15.0, 0.0), 3: "E", 4: (120.0, 45.0, 0.0)}
    photo = folder / (name + ".jpg")
    Image.new("RGB", (145, 103), "green").save(photo, exif=exif)
    sidecar = photo.with_suffix(".xmp")
    sidecar.write_text("<location>" + name + "</location>")
    originals = {p.name: p.read_bytes() for p in folder.iterdir()}
    project = studio.create("personal", folder)
    base = {"id": project, "indices": [0], "revision": 0}
    result = studio.command(
        base
        | {
            "action": "export",
            "kind": kind,
            "side": 120,
            "secondSide": 88,
            "output": {"wildlife": level},
        }
    )
    root = Path(result["directory"]).parent
    assert len(list(root.iterdir())) == 2
    for number, item in enumerate(result["variants"]):
        directory = Path(item["directory"])
        assert receipt_path(directory).parent == root.parent
        assert receipt_path(directory).is_file()
        recovered = studio.command(
            base
            | {
                "action": "restoreExport",
                "batch": result["recentExport"]["batch"],
                "variant": number,
            }
        )
        assert recovered["mapping"] == result["mapping"] == item["mapping"]
        target = directory / item["mapping"][photo.name]
        assert target.stem.startswith("frame-") == (level == "habitat")
        with Image.open(target) as im:
            im.load()
            verify_stripped(im)
            assert max(im.size) == item["side"]
            assert json.loads((directory / "manifest.json").read_text()) == [
                {"file": target.name, "width": im.width, "height": im.height}
            ]
        packets = list(directory.glob("*.xmp"))
        assert len(packets) == int(level == "habitat")
        for packet in packets:
            attrs = ET.parse(packet).getroot()[0][0].attrib
            assert len(attrs) == 3 and set(attrs.values()) == {"", str(im.width), str(im.height)}
    for path in root.rglob("*"):
        assert name not in path.name
        if path.is_file():
            assert b"DemoPark" not in path.read_bytes()
    assert originals == {p.name: p.read_bytes() for p in folder.iterdir()}


def test_wildlife_invalid_policy_gps_watermark_and_injected_files_rollback(tmp_path, monkeypatch):
    from pixcull import studio_edit as edit

    source = tmp_path / "frame.jpg"
    Image.new("RGB", (120, 90)).save(source)
    records = [("frame.jpg", source, {})]
    for extra in ({"location": "gps"}, {"watermark": "private"}, {"wildlife": False}):
        with pytest.raises(ValueError, match="生态"):
            edit.export(tmp_path, records, "JPEG", 100, {"wildlife": "habitat"} | extra)
    inventory = edit._public_inventory
    calls = []

    def intruder(folder, proof, level):
        calls.append(level)
        if len(calls) == 2:
            (folder / "private.xmp").write_text("private")
        inventory(folder, proof, level)

    monkeypatch.setattr(edit, "_public_inventory", intruder)
    with pytest.raises(ValueError, match="未核对"):
        edit.export_pair(tmp_path, records, "JPEG", 92, 88, {"wildlife": "sensitive"})
    assert list(tmp_path.iterdir()) == [source]
