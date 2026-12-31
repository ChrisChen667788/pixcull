"""A series is a review aid, never an implicit delivery approval."""

import pytest

from pixcull.studio_product_series import archive, reconcile, review


def test_light_gaps_keep_alternates():
    entries = [
        {"role": s, "frame": n}
        for n, s in enumerate(("brightLeft", "darkLeft", "darkRight", "brightLeft"))
    ]
    group = review({"assignments": entries}, range(4))["series"][0]
    assert group["missing"] == ["brightRight"]
    assert group["slots"][0] == {"role": "brightLeft", "first": 0, "alternates": [3]}


def test_menu_and_stage_have_independent_identity():
    entries = [
        {"dish": "汤", "menu": "01", "frame": 5, "role": "base"},
        {"dish": "汤", "menu": "01", "frame": 6, "role": "served"},
        {"dish": "汤", "menu": "02", "frame": 7, "role": "served"},
        {"dish": "面", "menu": "02", "frame": 8, "role": "served"},
    ]
    result = review({"assignments": entries}, [5, 6, 7, 8])["series"]
    assert [g["menu"] for g in result] == ["01", "02", "02"]
    assert [g["slots"][2]["first"] for g in result] == [6, 7, 8]


@pytest.mark.parametrize(
    "case",
    [
        [],
        [None],
        [{"frame": 0, "role": "base", "dish": " ", "menu": "01"}],
        [{"frame": False, "role": "brightLeft"}],
        [{"frame": 0, "role": "wrong"}],
        [{"frame": 0, "role": "darkLeft"}, {"frame": 0, "role": "darkRight"}],
        [{"frame": 1, "role": "brightLeft"}],
    ],
)
def test_invalid_scope_never_produces_plan(case):
    with pytest.raises(ValueError):
        review({"assignments": case}, [0])


def _plates(menu="春"):
    rows = [
        {"frame": i, "dish": "芦笋", "menu": menu, "role": role}
        for i, role in enumerate(("base", "garnish", "served", "served", "cut"))
    ]
    return review({"assignments": [*rows, {"frame": 5, "role": "darkLeft"}]}, range(6))["series"]


def _hash(i):
    return f"{i:064x}"


def test_cross_project_menu_retains_stages_and_unique_alternates():
    first = archive(_plates(), None, _hash)
    assert len(first["versions"][0]["rows"]) == 5
    assert first == archive(_plates(), first, _hash)
    second = archive(_plates("夏"), first, _hash)
    assert len(second["versions"]) == 2 and len(first["versions"]) == 1
    assert second["versions"][1]["previous"] == first["versions"][0]["ref"]
    assignments = [
        {"frame": 4, "role": "darkRight"},
        {"frame": 2, "role": "served", "menu": "春", "dish": "芦笋"},
    ]
    request = {"history": second, "version": 0, "assignments": assignments}
    source = [4, 4, 2, 0, 1, 7]
    result = reconcile(request, range(6), lambda i: _hash(source[i]))
    matches = result["matches"]
    assert [r["status"] for r in matches] == [
        "available",
        "occupied",
        "same",
        "missing",
        "ambiguous",
    ]
    assert matches[0]["frame"] == 3 and "frame" not in matches[-1]
    assert all(row["entry"]["menu"] == "春" for row in matches)
    assert len(assignments) == 2
    with pytest.raises(ValueError, match="分配超出"):
        reconcile(request, [0, 1, 2], _hash)
    with pytest.raises(ValueError, match="重复"):
        archive(_plates(), first, lambda i: _hash(0))


@pytest.mark.parametrize(
    "change", ["payload", "order", "extra", "selection", "duplicate", "missing"]
)
def test_malformed_menu_is_rejected_before_opening_any_photo(change):
    records = archive(_plates("夏"), archive(_plates(), None, _hash), _hash)
    versions = records["versions"]
    rows = versions[0]["rows"]
    if change == "payload":
        rows[0]["dish"] = "变化"
    elif change == "order":
        versions.reverse()
    elif change == "extra":
        rows[0]["path"] = "/arbitrary"
    elif change == "duplicate":
        rows.append(rows[0])
    elif change == "missing":
        versions.pop(0)
    request = {
        "history": records,
        "version": False if change == "selection" else 0,
        "assignments": [],
    }
    with pytest.raises(ValueError):
        reconcile(request, [1], lambda i: pytest.fail("unexpected read"))


def test_full_menu_history_still_allows_redownload_without_discarding_old_versions():
    records = None
    for i in range(48):
        records = archive(_plates(str(i)), records, _hash)
    assert archive(_plates("47"), records, _hash) == records
    with pytest.raises(ValueError, match="48"):
        archive(_plates("48"), records, _hash)
