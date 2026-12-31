"""The same EXIF tag can be valid on input and a contract violation on output."""
import base64
import hashlib
import io

import pytest
from PIL import Image

from pixcull import studio_exchange, studio_orders, studio_returns, studio_space_review
from pixcull.studio_proof import digest


@pytest.mark.parametrize("orientation", range(1, 9))
def test_preview_preserves_orientation_while_handoff_requires_upright_pixels(tmp_path, orientation):
    src = tmp_path / "portrait.jpg"
    im = Image.new("RGB", (96, 48), "black")
    im.paste("red", (0, 0, 48, 24))
    tags = Image.Exif()
    tags[274] = orientation
    im.save(src, quality=98, exif=tags)
    size = [48, 96] if orientation >= 5 else [96, 48]
    fingerprint = digest(src)
    record = {"digest": fingerprint, "size": size}
    view = studio_space_review.inspect_view(src, record, fingerprint, True)
    with Image.open(io.BytesIO(base64.b64decode(view["preview"]))) as proof:
        assert list(proof.size) == size
        assert not proof.getexif()
        right, bottom = [(0, 0), (1, 0), (1, 1), (0, 1), (0, 0), (1, 0), (1, 1), (0, 1)][orientation - 1]
        assert proof.getpixel((size[0] * (1 + 2 * right) // 4, size[1] * (1 + 2 * bottom) // 4))[0] > 220
    assert studio_returns._info(src)["compare"] is (orientation == 1)
    if orientation != 1:
        with pytest.raises(ValueError, match="方向"):
            studio_exchange._preview_info(src.read_bytes(), None)
    else:
        assert studio_exchange._preview_info(src.read_bytes(), None)["size"] == size
    output = dict(record, icc=hashlib.sha256(b"").hexdigest(), size=list(im.size))
    spec = {"kind": "JPEG", "side": 128, "white": False}
    report = studio_orders._inspect(src, spec, output)
    assert report["issues"] == ([] if orientation == 1 else ["成品方向未归一"])
    assert digest(src) == fingerprint
