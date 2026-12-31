import json
from zipfile import ZipFile

import pytest

from scripts import release_plan
from scripts import studio_readiness as audit


def wheel(root, name, files):
    path = root / (name + ".whl")
    with ZipFile(path, "w") as z:
        z.writestr("pixcull.dist-info/METADATA", f"Name: pixcull\nVersion: {name}\n")
        for key, data in files.items():
            z.writestr("pixcull/" + key, data)
    return audit.inspect_wheel(path)


def test_package_evidence_separates_source_drift_models_and_product_readiness(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[project]\nversion="4.0.0.dev1"')
    (tmp_path / "pixcull").mkdir()
    (tmp_path / "pixcull/studio.py").write_text("ok")
    (tmp_path / "pixcull/studio_ingest.py").write_text("also required")
    old = wheel(tmp_path, "3.170.0", {"studio.py": "old", "models/one.task": "1"})
    new = wheel(tmp_path, "4.0.0.dev1", {"studio.py": "ok", "models/one.task": "2"})
    delta = audit.compare(old, new, root=tmp_path)
    assert delta["modelChanges"] == ["pixcull/models/one.task"]
    assert delta["studioMismatch"] == ["pixcull/studio_ingest.py"]
    rows = release_plan.development_batch(release_plan.targets())
    result = audit.matrix(rows, delta)
    assert len(result["checklist"]) == 100 and result["support"] == "未冻结"
    assert sum(sum(group["counts"].values()) for group in result["audiences"].values()) == 100
    assert str(tmp_path) not in json.dumps(result)
    with pytest.raises(ValueError):
        audit.compare(new, old, root=tmp_path)
    with pytest.raises(ValueError):
        audit.matrix(rows[:-1], delta)


def test_reject_package_with_unsafe_or_missing_studio(tmp_path):
    for bad in ("../studio.py", "unknown.py"):
        with pytest.raises(ValueError):
            wheel(tmp_path, "0", {bad: "no"})


def test_wheel_metadata_manifest_binds_the_packaged_files_and_shared_studio_assets(tmp_path):
    import base64
    import hashlib

    root = tmp_path / "pixcull"
    (root / "report/templates").mkdir(parents=True)
    (root / "studio.py").write_bytes(b"ok")
    (root / "report/templates/interface.js").write_text("required")
    (tmp_path / "pyproject.toml").write_text('[project]\nversion="4.0.0.dev1"')
    older = wheel(tmp_path, "3.170.0", {"studio.py": "ok"})
    assert not older["packageRecord"]["present"]
    digest = base64.urlsafe_b64encode(hashlib.sha256(b"ok").digest()).decode().rstrip("=")
    row = f"pixcull/studio.py,sha256={digest},2\n"
    artifact = tmp_path / "demo.whl"

    def inspect(manifest):
        with ZipFile(artifact, "w") as z:
            z.writestr("pixcull.dist-info/METADATA", "Name: pixcull\nVersion: 4.0.0.dev1\n")
            z.writestr("pixcull/studio.py", b"ok")
            z.writestr("pixcull.dist-info/RECORD", manifest)
        return audit.inspect_wheel(artifact)

    current = inspect(row)
    assert current["packageRecord"] == {"present": True, "checked": 1, "mismatched": []}
    delta = audit.compare(older, current, root=tmp_path)
    assert delta["studioMismatch"] == ["pixcull/report/templates/interface.js"]
    assert inspect(row.replace(",2", ",8"))["packageRecord"]["mismatched"] == ["pixcull/studio.py"]
    assert inspect(row.replace(digest, "x"))["packageRecord"]["mismatched"] == ["pixcull/studio.py"]
    missing = "pixcull/removed.py"
    assert inspect(row + f"{missing},,0\n")["packageRecord"]["mismatched"] == [missing]
    with pytest.raises(ValueError, match="重复"):
        inspect(row + row)


def _installed_fixture(tmp_path, *, bad_metadata=False):
    import base64
    import hashlib

    root = tmp_path / "site"
    meta = "pixcull-4.0.0.dev1.dist-info"
    files = {
        "pixcull/studio.py": b"ok",
        "pixcull/report/templates/studio.js": b"new",
        f"{meta}/METADATA": b"Name: pixcull\nVersion: 4.0.0.dev1\n",
        f"{meta}/WHEEL": b"Wheel-Version: 1.0",
        f"{meta}/entry_points.txt": b"[console_scripts]\npixcull=pixcull.cli:main",
        f"{meta}/licenses/LICENSE": b"text",
    }
    wheel_path = tmp_path / "bundle.whl"
    with ZipFile(wheel_path, "w") as archive:
        manifest = []
        for name, content in files.items():
            path = root / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(content)
            digest = base64.urlsafe_b64encode(hashlib.sha256(content).digest()).decode().rstrip("=")
            manifest.append(f"{name},sha256={digest},{len(content)}\n")
            if bad_metadata and name.endswith("entry_points.txt"):
                content += b"unexpected"
            archive.writestr(name, content)
        manifest.append(f"{meta}/RECORD,,\n")
        archive.writestr(f"{meta}/RECORD", "".join(manifest))
    return root, audit.inspect_wheel(wheel_path)


def test_installed_probe_checks_packaged_files_without_importing_them(tmp_path):
    root, bundle = _installed_fixture(tmp_path)
    result = audit.verify_tree(bundle, root)
    assert result["matches"] and result["checked"] == 6
    assert bundle["archiveRecord"]["checked"] == 6
    cache = root / "pixcull/__pycache__"
    cache.mkdir()
    (cache / "studio.cpython-313.pyc").write_bytes(b"temporary")
    assert audit.verify_tree(bundle, root)["matches"]
    (root / "pixcull/studio.py").write_text("raise Exception('do not import')")
    (root / "pixcull/report/templates/studio.js").unlink()
    (root / "pixcull/private-client.py").write_bytes(b"stale")
    result = audit.verify_tree(bundle, root)
    assert not result["matches"] and result["extra"] == 1
    assert result["changed"] == ["pixcull/studio.py"]
    assert result["missing"] == ["pixcull/report/templates/studio.js"]
    assert "private-client" not in json.dumps(result) and str(tmp_path) not in json.dumps(result)


def test_install_probe_rejects_external_links_and_modified_entry_points(tmp_path):
    root, bundle = _installed_fixture(tmp_path, bad_metadata=True)
    assert bundle["packageRecord"]["mismatched"] == []
    assert bundle["archiveRecord"]["mismatched"] == [
        "pixcull-4.0.0.dev1.dist-info/entry_points.txt"
    ]
    file = root / "pixcull/studio.py"
    local = file.rename(tmp_path / "not-installed")
    file.symlink_to(local)
    result = audit.verify_tree(bundle, root)
    assert result["missing"] == ["pixcull/studio.py"] and not result["matches"]


@pytest.mark.parametrize(
    "other", ["../probe", "/file", "pixcull//a", "other.pth", "pixcull/Studio.py"]
)
def test_disallow_ambiguous_or_non_product_install_payloads(tmp_path, other):
    artifact = tmp_path / "demo.whl"
    with ZipFile(artifact, "w") as z:
        z.writestr("pixcull.dist-info/METADATA", "Name: pixcull\nVersion: 4.0.0.dev1\n")
        z.writestr("pixcull/studio.py", b"ok")
        z.writestr(other, b"extra")
    with pytest.raises(ValueError):
        audit.inspect_wheel(artifact)


def test_readiness_detects_nested_preview_helpers_and_omitted_modules(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[project]\nversion="4.0.0.dev1"')
    package = tmp_path / "pixcull"
    (package / "io").mkdir(parents=True)
    (package / "studio.py").write_text("ok")
    (package / "io/studio_preview.py").write_text("updated")
    (package / "io/omitted.py").write_text("needed")
    new = wheel(tmp_path, "4.0.0.dev1", {"studio.py": "ok", "io/studio_preview.py": "stale"})
    delta = audit.compare(new, new, root=tmp_path)
    assert delta["studioMismatch"] == []
    assert delta["sourceMismatch"] == ["pixcull/io/omitted.py", "pixcull/io/studio_preview.py"]
