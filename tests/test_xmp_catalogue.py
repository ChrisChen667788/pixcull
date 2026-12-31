"""Work only on synthetic Lightroom packets. The original pixels must never change."""
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from pixcull.io.xmp import read_xmp, read_xmp_keywords, write_xmp

HISTORY = '<crs:Exposure2012>+0.75</crs:Exposure2012>\r\n<crs:ToneCurvePV2012><rdf:Seq><rdf:li>0, 5</rdf:li></rdf:Seq></crs:ToneCurvePV2012>'
PACKET = (
    '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
    '<rdf:Description rdf:about="" xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/" '
    'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:xmp="http://ns.adobe.com/xap/1.0/" '
    'xmlns:photoshop="http://ns.adobe.com/photoshop/1.0/" xmp:Rating="4" photoshop:Headline="Print">'
    '<!-- preserve this -->' + HISTORY +
    '<dc:description><rdf:Alt><rdf:li xml:lang="x-default">For print</rdf:li></rdf:Alt></dc:description>'
    '<dc:subject><rdf:Bag><rdf:li>A &amp; B</rdf:li><rdf:li>PixCull:cull</rdf:li></rdf:Bag></dc:subject>'
    '</rdf:Description></rdf:RDF></x:xmpmeta>'
)


@pytest.mark.parametrize("preserve", [True, False])
def test_lightroom_develop_history_survives_multiple_exports(tmp_path, preserve):
    image = tmp_path / "frame.CR3"
    image.write_bytes(b"original")
    side = image.with_suffix(".xmp")
    side.write_bytes(PACKET.encode())
    for _ in range(2):
        write_xmp(image, 2, "Green", ["PixCull:keep"], "Auto caption", "Auto title",
                  preserve_existing=preserve)
        raw = side.read_bytes()
        assert HISTORY.encode() in raw and b"<!-- preserve this -->" in raw
        assert b"For print" in raw and b'photoshop:Headline="Print"' in raw
        ET.fromstring(raw)
        assert read_xmp(image)["rating"] == (4 if preserve else 2)
        assert read_xmp(image)["color_label"] == "Green"
        assert read_xmp_keywords(image) == (["A & B", "PixCull:keep"] if preserve else ["PixCull:keep"])
        assert image.read_bytes() == b"original"


@pytest.mark.parametrize("packet", [
    PACKET[:-9],
    PACKET.replace("<rdf:Bag>", "<rdf:Bag custom='1'>"),
    PACKET.replace(HISTORY, "<xmp:Rating>3</xmp:Rating>"),
    PACKET.replace("A &amp; B", "<rdf:Description/>"),
])
def test_unmergeable_lightroom_packets_remain_intact(tmp_path, packet):
    image = tmp_path / "frame.CR3"
    side = image.with_suffix(".xmp")
    side.write_bytes(packet.encode())
    with pytest.raises(ValueError):
        write_xmp(image, 2, "Green", ["PixCull:keep"])
    assert side.read_bytes() == packet.encode()


def test_replaced_sidecar_is_not_clobbered(tmp_path, monkeypatch):
    image = tmp_path / "frame.CR3"
    side = image.with_suffix(".xmp")
    side.write_bytes(PACKET.encode())
    chmod = Path.chmod

    def competing_edit(self, mode, **kwargs):
        side.write_bytes(b"external edit")
        return chmod(self, mode, **kwargs)

    monkeypatch.setattr(Path, "chmod", competing_edit)
    with pytest.raises(ValueError, match="changed"):
        write_xmp(image, 2, "Green", ["PixCull:keep"])
    assert side.read_bytes() == b"external edit"
    assert list(tmp_path.iterdir()) == [side]


def test_new_properties_include_only_the_requested_namespaces(tmp_path):
    image = tmp_path / "frame.CR3"
    side = image.with_suffix(".xmp")
    # A develop-only packet from another editor, without any dc or xmp fields.
    bare = PACKET.split(' xmlns:dc=')[0] + '>' + HISTORY + '</rdf:Description></rdf:RDF></x:xmpmeta>'
    side.write_bytes(bare.encode())
    write_xmp(image, 4, "Blue", ["Bird & sky", "PixCull:keep"], "Dusk < dawn", "Winner")
    assert HISTORY.encode() in side.read_bytes()
    assert read_xmp_keywords(image) == ["Bird & sky", "PixCull:keep"]
    assert read_xmp(image)["rating"] == 4
    assert "Dusk < dawn" in "".join(ET.fromstring(side.read_bytes()).itertext())


def test_symlink_destination_is_never_replaced(tmp_path):
    image = tmp_path / "frame.CR3"
    link = image.with_suffix(".xmp")
    target = tmp_path / "catalogue.xml"
    target.write_bytes(PACKET.encode())
    link.symlink_to(target)
    with pytest.raises(ValueError):
        write_xmp(image, 5)
    assert link.is_symlink() and target.read_bytes() == PACKET.encode()
