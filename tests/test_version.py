"""v2.19 — pyproject version and pixcull.__version__ stay in lockstep."""

import re
from pathlib import Path


def test_version_single_source():
    repo = Path(__file__).resolve().parent.parent
    py = (repo / "pyproject.toml").read_text()
    m = re.search(r'^version = "([^"]+)"', py, re.M)
    assert m, "pyproject version missing"
    init = (repo / "pixcull" / "__init__.py").read_text()
    f = re.search(r'__version__ = "([^"]+)"', init)
    assert f, "fallback literal missing"
    assert f.group(1) == m.group(1), (
        f"bump both: pyproject={m.group(1)} vs __init__ fallback={f.group(1)}"
    )


def test_previews_cannot_masquerade_as_stable():
    import pytest

    from pixcull.product_version import ProductVersion

    order = [
        "3.175.0",
        "4.0.0.dev1",
        "4.0.0.dev2",
        "4.0.0a1",
        "4.0.0b1",
        "4.0.0rc1",
        "4.0.0",
        "4.0.1.dev1",
        "4.0.1",
        "4.1.0",
        "5.0.0",
        "10.0.0",
    ]
    nums = []
    for v in order:
        p = ProductVersion.parse(v)
        assert p.raw == v
        nums.append(tuple(map(int, p.mac_build.split("."))))
        if p.channel:
            with pytest.raises(ValueError):
                p.require_release("v" + v)
        else:
            assert p.require_release("v" + v) == v
    assert nums == sorted(set(nums))
    for bad in [
        "04.0.0",
        "4.0",
        "4.0.0.1",
        "v4.0.0",
        "4.0.0rc0",
        "4.0.0dev1",
        "4.0.0.dev01",
        "4.0.0+demo",
        "4.0.0\n",
    ]:
        with pytest.raises(ValueError):
            ProductVersion.parse(bad)
    with pytest.raises(ValueError):
        ProductVersion.parse("4.0.0").require_release("v4.0.1")


def test_runtime_matches_loaded_code_even_when_another_dist_is_installed():
    import subprocess
    import sys

    from scripts.product_version import current

    command = """import importlib.metadata as m
old=m.version
m.version=lambda package: '2.19.0' if package=='pixcull' else old(package)
import pixcull
print(pixcull.__version__)"""
    assert (
        subprocess.check_output([sys.executable, "-c", command], text=True).strip() == current().raw
    )


def test_inconsistent_checkout_and_wheel_are_rejected(tmp_path):
    import zipfile

    import pytest

    from scripts.product_version import check_wheel, current

    (tmp_path / "pixcull").mkdir()
    (tmp_path / "pixcull" / "__init__.py").write_text('__version__ = "4.0.0.dev1"')
    (tmp_path / "pyproject.toml").write_text('[project]\nversion="4.0.0"')
    with pytest.raises(ValueError):
        current(tmp_path)
    v = current()
    archive = tmp_path / f"pixcull-{v.raw}-py3-none-any.whl"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("pixcull-2.19.0.dist-info/METADATA", "Name: pixcull\nVersion: 2.19.0\n")
    with pytest.raises(ValueError):
        check_wheel(archive, v)


def test_stable_mac_update_feed_uses_same_build_as_bundle():
    import pytest

    from pixcull.product_version import ProductVersion
    from scripts.build_appcast import render_appcast

    item = {"version": "4.0.2", "url": "https://example.invalid/pixcull.dmg", "size_bytes": 12}
    text = render_appcast({"releases": [item]})
    assert (
        "<sparkle:version>" + ProductVersion.parse("4.0.2").mac_build + "</sparkle:version>" in text
    )
    assert "<sparkle:shortVersionString>4.0.2</sparkle:shortVersionString>" in text
    with pytest.raises(SystemExit):
        render_appcast({"releases": [item | {"version": "4.0.2.dev1"}]})
