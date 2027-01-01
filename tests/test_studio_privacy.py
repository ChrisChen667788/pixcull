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


def compound_metadata(path):
    """JPEG with separate EXIF, Photoshop IRB/IPTC-IIM and XMP APP segments."""
    import struct

    tags = Image.Exif()
    tags[270] = "EXIF-CITY-10"
    tags[34853] = {1: "S", 2: (40, 15, 0), 3: "E", 4: (131, 30, 0)}
    packet = (
        b'<rdf:Description xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" '
        b'xmlns:p="http://ns.adobe.com/photoshop/1.0/" '
        b'xmlns:c="http://iptc.org/std/Iptc4xmpCore/1.0/xmlns/" '
        b'p:City="XMP-CITY-11" p:Credit="PRIVATE-CREDIT">'
        b'<c:Location>XMP-PLACE-12</c:Location><p:City>  XMP-CITY-11 </p:City>'
        b'<p:State><other>PRIVATE-CREDIT</other></p:State></rdf:Description>'
    )
    im = Image.new("RGB", (153, 127), "green")
    im.save(path, format="JPEG", exif=tags, xmp=packet)
    city = b"IPTC-CITY-13"
    data = b"\x1c\x02\x5a" + struct.pack(">H", len(city)) + city
    irb = b"Photoshop 3.0\0" + b"8BIM\x04\x04\0\0" + struct.pack(">I", len(data)) + data
    irb += bytes(len(data) % 2)
    before = path.read_bytes()
    path.write_bytes(before[:2] + b"\xff\xed" + struct.pack(">H", 2 + len(irb)) + irb + before[2:])


@pytest.mark.parametrize("kind", ["JPEG", "PNG", "TIFF", "TIFF16"])
def test_mixed_markers_visible_only_on_request_and_absent_after_public_export(
    tmp_path, monkeypatch, kind
):
    from PIL import IptcImagePlugin

    monkeypatch.setattr(studio, "_base", lambda: tmp_path / "studio")
    folder = tmp_path / "cards"
    folder.mkdir()
    path = folder / "source.jpg"
    compound_metadata(path)
    original = path.read_bytes()
    uid = studio.create("personal", folder)
    project = studio.command({"id": uid, "action": "open"})
    req = {"id": uid, "revision": 0, "indices": [0], "itemOrder": project["itemOrder"]}
    hints = studio.command(req | {"action": "locationReview"})
    assert {"gps", "description", "xmp", "iptc"} <= set(hints["rows"][0]["hints"])
    assert "CITY" not in json.dumps(hints)
    detail = studio.command(req | {"action": "locationDetail", "confirm": True})
    assert detail["coordinates"] == [-40.25, 131.5]
    assert detail["places"] == ["EXIF-CITY-10", "IPTC-CITY-13", "XMP-CITY-11", "XMP-PLACE-12"]
    with Image.open(path) as source, pytest.raises(ValueError):
        verify_stripped(source)
    result = studio.command(
        req | {"action": "export", "side": 100, "kind": kind, "output": {"location": "strip"}}
    )
    public = Path(result["directory"]) / result["mapping"][path.name]
    payload = public.read_bytes()
    for marker in [*detail["places"], "PRIVATE-CREDIT", "Photoshop 3.0", "xap/1.0/"]:
        assert marker.encode() not in payload
    with Image.open(public) as image:
        image.load()
        assert not image.info.get("xmp") and not image.getexif().get(700)
        assert 34853 not in image.getexif() and 270 not in image.getexif()
        assert not IptcImagePlugin.getiptcinfo(image)
        assert image.info.get("icc_profile")
    assert path.read_bytes() == original


@pytest.mark.parametrize("packet", [
    b"<p:City>missing namespace",
    b"<City>outside approved namespace</City>",
    b'<!DOCTYPE x [<!ENTITY a "hidden">]><x>&a;</x>',
    b"<x>" + b" " * 262144 + b"</x>",
    b"\xff\xff",
])
def test_unreadable_packets_never_expand_or_disclose_location_text(packet):
    from pixcull.studio_privacy import _xmp_places

    im = Image.new("RGB", (5, 5))
    im.info["xmp"] = packet
    assert list(_xmp_places(im)) == []
