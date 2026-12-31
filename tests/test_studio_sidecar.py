"""Incremental metadata copies, unrelated vendor fields, ambiguity and stale sources."""

import base64
import io
import zipfile

import pytest
from PIL import Image

from pixcull import studio
from pixcull.studio_sidecar import CRS, RDF, XMP, document, field, update


def packet(rating="3", extra=""):
    return f"""<?xpacket begin=""?><x:xmpmeta xmlns:x="adobe:ns:meta/">
      <rdf:RDF xmlns:rdf="{RDF}" xmlns:u="urn:unknown" xmlns:foo="{XMP}" xmlns:crs="{CRS}">
      <rdf:Description rdf:about="" foo:Rating="{rating}" crs:Version="16.5" u:Value="历史">
      <foo:Label></foo:Label><u:Note>保留原文 &amp; 备注</u:Note>{extra}</rdf:Description>
      </rdf:RDF></x:xmpmeta><?xpacket end="w"?>""".encode()


def test_attribute_element_and_third_party():
    data, changes, raw = update(packet(), "★★★★★")
    assert changes["Rating"] == {"before": "3", "after": "5", "conflict": True}
    assert changes["Label"]["after"] == ""
    assert raw == ["Version"]
    assert b'<?xpacket end="w"?>' in data
    data, changes, _ = update(data, "Red")
    assert changes["Label"]["conflict"]
    doc, targets = document(data)
    assert field(targets, "Label")[1] == "Red" and field(targets, "Rating")[1] == "5"
    assert targets[0].getAttributeNS("urn:unknown", "Value") == "历史"
    assert doc.getElementsByTagNameNS("urn:unknown", "Note")[0].firstChild.data == "保留原文 & 备注"
    assert update(data, "⚑")[0] == data


@pytest.mark.parametrize(
    "payload", [b"<!DOCTYPE x><x/>", b"broken", packet(extra="<foo:Rating>2</foo:Rating>"), b""]
)
def test_unsafe_or_conflicting_data(payload):
    with pytest.raises(ValueError):
        update(payload, "★★")


def test_project_preview_and_explicit_conflict_copy(tmp_path, monkeypatch):
    monkeypatch.setattr(studio, "_base", lambda: tmp_path / "local")
    root = tmp_path / "images"
    root.mkdir()
    for i in [0, 1]:
        Image.new("RGB", (70, 80), "red").save(root / f"photo{i}.jpg")
    existing = root / "photo0.XMP"
    existing.write_bytes(packet())
    uid = studio.create("personal", root)
    for i, tag in enumerate(["★★★★", "Blue"]):
        studio.command({"action": "label", "id": uid, "revision": i, "indices": [i], "value": tag})
    req = {"id": uid, "revision": 2, "indices": [0, 1]}
    preview = studio.command(req | {"action": "sidecarPreview"})
    commit = req | {"action": "sidecarCopies", "token": preview["token"], "confirm": True}
    with pytest.raises(ValueError):
        studio.command(commit)
    commit["resolve"] = [0]
    data = studio.command(commit)
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(data["archive"]))) as z:
        assert sorted(z.namelist()) == ["photo0.xmp", "photo1.xmp", "pixcull-sidecars.json"]
        assert field(document(z.read("photo1.xmp"))[1], "Label")[1] == "Blue"
        assert field(document(z.read("photo0.xmp"))[1], "Rating")[1] == "4"
    assert existing.read_bytes() == packet()
    assert not (root / "photo1.xmp").exists()
    existing.write_bytes(packet("1"))
    with pytest.raises(ValueError):
        studio.command(commit)
    existing.unlink()
    other = tmp_path / "private.xmp"
    other.write_bytes(packet())
    existing.symlink_to(other)
    with pytest.raises(ValueError, match="链接"):
        studio.command(commit)


def test_camera_raw_recipe_and_mixed_preserve_replace(tmp_path):
    import json

    from pixcull.studio_sidecar import plan

    raw = packet(
        extra="""<crs:ProcessVersion>15.4</crs:ProcessVersion>
    <crs:LensProfileEnable>1</crs:LensProfileEnable>
    <crs:MaskGroupBasedCorrections><rdf:Seq><rdf:li crs:LocalExposure2012="0.3"/></rdf:Seq></crs:MaskGroupBasedCorrections>
    <crs:Exposure2012>+0.40</crs:Exposure2012>"""
    )
    paths = []
    for i in range(2):
        path = tmp_path / f"img{i}.jpg"
        Image.new("RGB", (64, 64), "white").save(path)
        path.with_suffix(".xmp").write_bytes(raw)
        paths.append(path)
    state = {
        "root": str(tmp_path),
        "revision": 3,
        "id": "demo",
        "edits": {"0": {"exposure": 0.75, "mirror": True}},
        "labels": {"0": "★★★★", "1": "★★★★★"},
    }

    def run(**req):
        return plan(state, [0, 1], paths.__getitem__, req)

    proof = run(action="sidecarPreview")
    c = proof["rows"][0]["comparison"]
    assert c["version"] == "16.5" and c["process"] == "15.4" and c["local"] and c["lens"]
    assert c["parameters"][0]["existing"] == "+0.40" and c["parameters"][0]["proposed"] == 0.75
    req = {"action": "sidecarCopies", "confirm": True, "token": proof["token"]}
    for bad in ([[0], [0, 1]], [[True], [0]], [[], [1]]):
        with pytest.raises(ValueError):
            run(**req, resolve=bad[0], preserve=bad[1])
    data = run(**req, preserve=[0], resolve=[1])
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(data["archive"]))) as z:
        assert z.read("img0.xmp") == raw
        assert field(document(z.read("img1.xmp"))[1], "Rating")[1] == "5"
        assert b"LocalExposure2012" in z.read("img1.xmp")
        report = json.loads(z.read("pixcull-sidecars.json"))["items"]
        assert [r["decision"] for r in report] == ["preserve", "replace"]
        assert report[0]["fields"]["Rating"]["after"] == "3"
        assert report[0]["fields"]["Rating"]["requested"] == "4"
    assert all(p.with_suffix(".xmp").read_bytes() == raw for p in paths)


def test_changed_scalar_preserves_vendor_packet_bytes_bom_quotes_and_cdata():
    extra = """<u:Tree xmlns:u='urn:other' u:item='x > y'><![CDATA[<foo:Rating>]]></u:Tree>"""
    blob = b"\xef\xbb\xbf" + packet(extra=extra).replace(
        b'foo:Rating="3"', b"foo:Rating  = '3'"
    ).replace(b"\n", b"\r\n")
    report = {}
    updated = update(blob, "★★★★", comparison=report)[0]
    assert updated == blob.replace(b"foo:Rating  = '3'", b"foo:Rating  = '4'")
    assert report["opaqueNamespaces"] == 2
    data = update(updated, "Green")[0]
    assert data == updated.replace(b"<foo:Label></foo:Label>", b"<foo:Label>Green</foo:Label>")


def test_xmp_add_to_empty_description_and_keep_foreign_prefix():
    from pixcull.studio_sidecar import EMPTY

    xml = EMPTY.replace(
        b'rdf:about=""', b"""rdf:about="" xmlns:pcxmp='urn:vendor' pcxmp:Label='special'"""
    )
    patched = update(xml, "Red")[0]
    assert b"pcxmp:Label='special'" in patched
    assert field(document(patched)[1], "Label")[1] == "Red"
    empty = packet().replace(b"<foo:Label></foo:Label>", b"<foo:Label/>")
    assert update(empty, "Blue")[0] == empty.replace(
        b"<foo:Label/>", b"<foo:Label>Blue</foo:Label>"
    )


def test_nested_camera_values_never_become_global_and_target_is_bound(tmp_path):
    import json

    from pixcull.studio_sidecar import plan

    image = tmp_path / "private.jpg"
    image.touch()
    raw = packet(
        extra="""<crs:ProcessVersion>15.4</crs:ProcessVersion>
    <crs:MaskGroupBasedCorrections><rdf:Seq>
    <rdf:li crs:Exposure2012="7.55" crs:Temperature="9876" crs:ProcessVersion="17.5"/>
    </rdf:Seq></crs:MaskGroupBasedCorrections><crs:Tint>+8</crs:Tint>"""
    )
    image.with_suffix(".XmP").write_bytes(raw)
    state = {
        "id": "local",
        "root": str(tmp_path),
        "revision": 1,
        "labels": {"0": "★★★★★"},
        "reviewFlags": {"0": "拒绝"},
        "edits": {"0": {"exposure": 1.5, "temperature": 42, "tint": 3}},
    }

    def run(version, **extra):
        return plan(
            state,
            [0],
            lambda i: image,
            {"action": "sidecarPreview", "targetProcess": version, **extra},
        )

    for bad in [False, [], "15.x", "-1", "15.4\n", "1.1.2", "1" + "0" * 40]:
        with pytest.raises(ValueError, match="目标处理版本"):
            run(bad)
    prev = run("15.4")
    c = prev["rows"][0]["comparison"]
    assert c["process"] == "15.4" and c["targetStatus"] == "same" and c["local"]
    assert c["nested"] == 3
    assert {v["key"]: v["existing"] for v in c["parameters"]} == {
        "exposure": None,
        "temperature": None,
        "tint": "+8",
    }
    assert all(x not in str(prev) for x in ["9876", "7.55", "17.5"])
    assert run("15.40")["rows"][0]["comparison"]["targetStatus"] == "different"
    assert run("16.0")["rows"][0]["comparison"]["targetStatus"] == "different"
    args = {"action": "sidecarCopies", "resolve": [0], "confirm": True, "token": prev["token"]}
    with pytest.raises(ValueError, match="变更"):
        run("16.0", **args)
    result = run("15.4", **args)
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(result["archive"]))) as z:
        assert z.read("private.xmp") == raw.replace(b'Rating="3"', b'Rating="5"')
        entry = json.loads(z.read("pixcull-sidecars.json"))["items"][0]
        assert entry["flag"] == "拒绝" and entry["comparison"]["targetStatus"] == "same"
    assert image.with_suffix(".XmP").read_bytes() == raw


def test_sixty_sidecars_scan_directory_once_and_reopen_for_stale_check(tmp_path, monkeypatch):
    from pathlib import Path

    from pixcull.studio_sidecar import plan

    photos = []
    for i in range(60):
        photo = tmp_path / f"item-{i:02d}.jpg"
        photo.touch()
        photo.with_suffix(".XMP").write_bytes(packet())
        photos.append(photo)
    state = {"id": "local", "root": str(tmp_path), "revision": 0}
    scans = []
    real = Path.iterdir

    def catalog(path):
        if path == tmp_path:
            scans.append(path)
        return real(path)

    monkeypatch.setattr(Path, "iterdir", catalog)

    def run(**req):
        return plan(state, list(range(60)), photos.__getitem__, req)

    view = run(action="sidecarPreview")
    assert len(scans) == 1 and len(view["rows"]) == 60
    copy = {"action": "sidecarCopies", "token": view["token"], "confirm": True}
    scans.clear()
    assert run(**copy)["archive"] and len(scans) == 2

    def mutate(path):
        if path == tmp_path and len(scans) == 1:
            photos[-1].with_suffix(".XMP").write_bytes(packet("5"))
        return catalog(path)

    monkeypatch.setattr(Path, "iterdir", mutate)
    scans.clear()
    with pytest.raises(ValueError, match="检查期间"):
        run(**copy)
