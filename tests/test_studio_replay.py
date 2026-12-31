"""Local session metrics must keep the cold and warm populations separate."""

import json

import pytest
from PIL import Image

pytest.importorskip("playwright.sync_api")

from scripts import studio_replay as replay


def test_cold_warm_round_trip_includes_verified_state_and_no_source_paths(tmp_path):
    for i in range(3):
        Image.new("RGB", (80, 60), (10, 60 * i, 145)).save(tmp_path / f"private{i}.jpg")
    data = replay.benchmark(tmp_path, 2, 3, cache_pairs=True)
    assert data["failures"] == 0
    assert [run["primed"] for run in data["runs"]] == [0, 3]
    assert data["runs"][1]["cacheHitsAtFirst"] > 0
    for kind in ["cold", "warm"]:
        metrics = data["summary"][kind]
        assert metrics["import"]["n"] == 1
        assert metrics["import"]["median"] == next(
            r["import"] for r in data["runs"] if r["cache"] == kind
        )
        assert metrics["offlineRecovery"]["n"] == 1
        assert metrics["next"]["n"] == 2
        assert metrics["first"]["p95"] > 0
    assert "private" not in json.dumps(data)
    assert data["serverPeakMiB"] > 0
    for repeats, priority in [(3, False), (4, True)]:
        with pytest.raises(ValueError):
            replay.benchmark(tmp_path, repeats, 3, cache_pairs=True, compare_priority=priority)
