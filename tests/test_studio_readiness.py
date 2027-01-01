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


def test_followup_support_exact_queue_and_unverified_model_files(tmp_path):
    from dataclasses import replace

    (tmp_path / "pyproject.toml").write_text('[project]\nversion="4.0.0.dev1"')
    (tmp_path / "pixcull").mkdir()
    (tmp_path / "pixcull/studio.py").write_text("new")
    old = wheel(tmp_path, "3.170.0", {"studio.py": "old", "former.task": "1"})
    new = wheel(tmp_path, "4.0.0.dev1", {
        "studio.py": "new", "speaker.GGUF": "1", "color.ONNX.data": "2", "models/head.pt": "3",
    })
    delta = audit.compare(old, new, root=tmp_path)
    group = release_plan.development_batch(release_plan.targets(), 150)
    result = audit.matrix(group, delta)
    assert result["targetCount"] == 150
    assert sorted(i for item in result["audiences"].values() for i in item["targets"]) == [
        row.index for row in group
    ]
    assert result["unverifiedRedistribution"] == [
        "pixcull/color.ONNX.data", "pixcull/models/head.pt", "pixcull/speaker.GGUF",
    ]
    for altered in (group[::-1], group[1:] + [group[-1]],
                    [replace(group[0], version="7.0.1")] + group[1:]):
        with pytest.raises(ValueError):
            audit.matrix(altered, delta)


def test_model_clearance_binds_exact_artifact_and_notice_bytes():
    import hashlib

    detector, bundle = audit.MEDIAPIPE
    assets = {name: sha for name, (sha, _) in audit.MEDIAPIPE.items()}
    assets.update(audit.MODEL_NOTICES)
    for name, digest in assets.items():
        assert hashlib.sha256((audit.ROOT / name).read_bytes()).hexdigest() == digest
    assert audit.model_evidence(detector, assets)["redistribution"] == "documented"
    assert audit.model_evidence(bundle, assets)["reason"] == "compound-archive-review"
    for altered in [detector, *audit.MODEL_NOTICES]:
        row = audit.model_evidence(detector, assets | {altered: "bad"})
        assert row["redistribution"] == "unverified"
    for name in ("pixcull/_models/x", "model.mlpackage/weights", "x.TFLITE", "x.NPZ", "head.pt"):
        assert audit.is_weight(name)
        assert audit.model_evidence(name, {name: assets[detector]})["redistribution"] == "unverified"


def test_no_weight_stage_keeps_runtime_and_excludes_even_unusual_names(tmp_path):
    from scripts.studio_distribution import stage

    target = tmp_path / "staged"
    target.mkdir()
    files = stage(audit.ROOT, target)
    assert "pixcull/studio.py" in files and set(audit.MODEL_NOTICES) <= set(files)
    assert not any(audit.is_weight(name) or name.startswith("pixcull/models/") for name in files)
    assert not (target / "pixcull/models").exists()


def test_no_weight_pair_rejects_sdist_only_asset_and_silent_wheel_injection(tmp_path):
    import io
    import tarfile

    from scripts.studio_distribution import verify_pair

    expected = {"pixcull/studio.py": "not-a-real-digest"}
    with pytest.raises(ValueError, match="清单"):
        verify_pair(None, None, expected | {"pixcull/models/trainer.joblib": "bad"})
    _, clean = _installed_fixture(tmp_path)
    sdist = tmp_path / "src.tar.gz"
    with tarfile.open(sdist, "w:gz") as archive:
        bad = tarfile.TarInfo("pixcull-" + clean["version"] + "/pixcull/data/new.bin")
        archive.addfile(bad, io.BytesIO(b""))
    candidate = next(tmp_path.glob("*.whl"))
    with pytest.raises(ValueError, match="源码包"):
        verify_pair(candidate, sdist, clean["assets"])
    with pytest.raises(ValueError, match="wheel"):
        verify_pair(candidate, sdist, expected)


def test_fixed_support_matrix_rejects_stale_or_fabricated_status_and_contract():
    from dataclasses import replace

    queue = release_plan.development_batch(release_plan.targets(), 150)
    delta = {"sourceMismatch": [], "archiveRecord": {"present": True, "mismatched": []}}
    result = audit.matrix(queue, delta)
    assert sum(result["targetStatuses"].values()) == 150
    assert result["queueDigest"] == audit.matrix(queue, delta)["queueDigest"]
    assert any(group["nextReview"] for group in result["audiences"].values())
    for item in (replace(queue[0], status="已验收"), replace(queue[0], acceptance="")):
        with pytest.raises(ValueError, match="验收条件"):
            audit.matrix([item, *queue[1:]], delta)

def test_task_component_manifest_is_bound_to_bundle_and_does_not_clear_it(tmp_path, monkeypatch):
    import hashlib
    import io

    task = audit.LANDMARK_TASK
    asset = task.removeprefix("pixcull/")
    detector = "pixcull/detectors/_models/blaze_face_short_range.tflite"
    outer = {"studio.py": "ok"}
    damaged = wheel(tmp_path, "4.0.0", outer | {asset: b"not a zip"})
    assert damaged["landmarkComponents"] == []
    assert audit.model_evidence(task, damaged["assets"])["reason"] == "unexpected-weights"

    def pin(name, data):
        monkeypatch.setitem(
            audit.MEDIAPIPE, name, (hashlib.sha256(data).hexdigest(), audit.MEDIAPIPE[name][1])
        )

    buf = io.BytesIO()
    with ZipFile(buf, "w") as z:
        for name in audit.LANDMARK_REFERENCES:
            z.writestr(name, name.encode())
    pin(task, buf.getvalue())
    pin(detector, b"face_detector.tflite")
    checked = wheel(tmp_path, "4.0.1", outer | {asset: buf.getvalue()})
    parts = {r["member"]: r for r in checked["landmarkComponents"]}
    assert parts["face_detector.tflite"]["basis"] == "same-detector-bytes"
    assert parts["face_blendshapes.tflite"]["basis"] == "family-card-only"
    assert parts["face_landmarks_detector.tflite"]["reference"].endswith("V2.pdf")
    assert parts["geometry_pipeline_metadata_landmarks.binarypb"]["reference"] is None
    row = audit.model_evidence(task, checked["assets"] | audit.MODEL_NOTICES)
    assert row["redistribution"] == "unverified" and row["reason"] == "compound-archive-review"
    with ZipFile(buf, "a") as z:
        z.writestr("unexpected", "no")
    pin(task, buf.getvalue())
    with pytest.raises(ValueError, match="组件清单"):
        wheel(tmp_path, "4.0.2", outer | {asset: buf.getvalue()})

def test_detached_local_assets_require_known_bytes_and_snapshot_before_use(tmp_path, monkeypatch):
    import hashlib

    from pixcull import model_assets as assets

    monkeypatch.chdir(tmp_path)
    root = tmp_path / "assets"
    monkeypatch.setenv("PIXCULL_LOCAL_ASSETS", str(root))
    monkeypatch.setattr(assets, "PACKAGED_MODELS", tmp_path / "empty")
    package = tmp_path / "pkg"
    package.mkdir()
    monkeypatch.setattr(assets, "__file__", str(package / "model_assets.py"))
    key = "models/rescorer_v1.joblib"
    face = "detectors/_models/face_landmarker.task"
    known = b"fixture-only"
    for k in (key, face):
        monkeypatch.setitem(assets._LOCAL_PINS, k, (len(known), hashlib.sha256(known).hexdigest()))
        source = root / k
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(known)
    try:
        local = assets.resolve(key)
        assert local != root / key and local.read_bytes() == known
        assert assets.face_asset("face_landmarker.task").read_bytes() == known
        (root / key).write_bytes(b"replaced")
        assert local.read_bytes() == known
        assets._private_copy.cache_clear()
        assert not assets.resolve(key).exists()
        assert not assets.resolve("models/extra.joblib").exists()
        (root / key).unlink()
        (root / key).symlink_to(root / face)
        assets._private_copy.cache_clear()
        assert not assets.resolve(key).exists()
        monkeypatch.setenv("PIXCULL_LOCAL_ASSETS", "assets")
        assert not assets.face_asset("face_landmarker.task").exists()
        assert assets.resolve(tmp_path / "personal") == tmp_path / "personal"
    finally:
        assets._private_copy.cache_clear()


def test_all_targets_matrix_and_candidate_share_exact_queue_and_generations():
    from scripts.studio_acceptance import review

    rows = release_plan.targets()
    result = audit.matrix(rows, {"sourceMismatch": [], "archiveRecord": {"present": False}})
    assert result["queueDigest"] == review(rows)["queueDigest"]
    assert result["targetCount"] == 200 and result["support"] == "未冻结"
    ids = [n for group in result["audiences"].values() for n in group["targets"]]
    assert sorted(ids) == list(range(1, 201))
    assert result["audiences"]["模型、语音与跨代迁移"]["targets"][-1] == 200
    with pytest.raises(ValueError):
        audit.matrix(rows[::-1], {"sourceMismatch": []})


def test_wheel_cannot_change_between_inventory_and_fingerprint(tmp_path, monkeypatch):
    wheel(tmp_path, "4.0.0", {"studio.py": "test"})
    candidate = tmp_path / "4.0.0.whl"
    original = audit.hashlib.file_digest

    def during_read(stream, algorithm):
        result = original(stream, algorithm)
        if getattr(stream, "name", None) == str(candidate):
            candidate.write_bytes(b"changed")
        return result

    monkeypatch.setattr(audit.hashlib, "file_digest", during_read)
    with pytest.raises(ValueError, match="安装包发生变化"):
        audit.inspect_wheel(candidate)
