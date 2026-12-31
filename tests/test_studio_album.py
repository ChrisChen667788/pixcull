import pytest
from PIL import Image

from pixcull.studio_album import check


def test_album_per_page_gutter_bleed_and_recheck(tmp_path):
    path = tmp_path / "spread.jpg"
    Image.new("RGB", (2100, 1500)).save(path)
    sheet = {"width": 414, "height": 294, "bleed": 3, "gutter": 6, "safe": 5, "ppi": 120}
    bad = {"actual": 0, "faces": [[0.46, 0.4, 0.6, 0.6], [0.001, 0.1, 0.2, 0.4]]}
    ok = {"actual": 3, "faces": [[0.12, 0.12, 0.23, 0.23]]}
    req = {"sheet": sheet, "spreads": [bad, ok]}
    result = check(req, [2, 1], lambda _: path)["spreads"]
    assert result[0]["issues"] == ["bleed"]
    assert result[0]["faces"][0]["risks"] == ["gutter"]
    assert result[0]["faces"][1]["risks"] == ["margin"]
    assert result[1]["pages"] == [3, 4] and not result[1]["issues"]
    req["spreads"][0] = ok
    assert not check(req, [2, 1], lambda _: path)["spreads"][0]["issues"]
    req["spreads"][0] = {"actual": 3, "faces": [[0, 0.2, 1, 1.1]]}
    with pytest.raises(ValueError):
        check(req, [2, 1], lambda _: path)
