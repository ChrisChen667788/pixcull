import json

import pytest

from scripts.photographer_crossover import HEADER, summarize


def example():
    return [
        dict(
            zip(
                HEADER,
                f"wedding,P{i:04},{order},{arm},100,2,10,1,{40 + i + (arm == 'B')},4,yes".split(
                    ","
                ),
                strict=True,
            )
        )
        for i, order in enumerate(["AB", "BA"])
        for arm in order
    ]


def test_balanced_anonymous_study_reports_counterexamples_and_paired_intervals():
    rows = example()
    output = summarize(rows, 2)
    assert "P000" not in json.dumps(output)
    w = output["byGenre"]["wedding"]
    assert w["complete"] == 2 and w["balancedAndEnough"]
    seconds = w["metrics"]["seconds"]
    assert seconds["worseB"] == 2 and seconds["interval95"] == [1, 1]
    assert w["metrics"]["missRate"]["B"]["p95"] == 0.1
    assert summarize(rows[::-1], 2) == output


def test_withdrawal_filters_every_arm_and_incomplete_cannot_qualify():
    rows = example()
    rows.append(rows[0] | {"consent": "withdrawn"})
    assert summarize(rows, 2)["byGenre"]["wedding"]["complete"] == 1
    w = summarize(rows[:-2], 2)["byGenre"]["wedding"]
    assert w["incomplete"] == 1 and not w["balancedAndEnough"]
    assert w["metrics"]["seconds"]["interval95"] is None
    assert not summarize(example(), 20)["byGenre"]["wedding"]["balancedAndEnough"]


@pytest.mark.parametrize(
    "changes",
    [
        {"missed": "11"},
        {"seconds": "NaN"},
        {"person": "name"},
        {"scenes": "80"},
        {"fatigue": "8"},
        {"order": "BA"},
        {"consent": "no"},
        {"arm": "B"},
    ],
)
def test_study_rejects_ambiguous_or_unconsented_records(changes):
    rows = example()
    rows[0].update(changes)
    with pytest.raises(ValueError):
        summarize(rows, 2)


def test_crossover_ui_limits_schema_scale_and_multiple_genre_withdrawal():
    from pixcull.studio_crossover import review_csv

    rows = example()
    rows += [row | {"genre": "sport"} for row in rows]
    rows.append(rows[0] | {"consent": "withdrawn"})
    raw = "\ufeff" + ",".join(HEADER) + "\r\n"
    raw += "\r\n".join(",".join(row[key] for key in HEADER) for row in rows)
    req = {"csv": raw, "minimum": 2, "scale": "crossover-7"}
    result = review_csv(req)
    assert result["fatigueScale"] == [1, 7] and result["withdrawn"] == 1
    assert len(result["byGenre"]) == 2
    assert all(group["complete"] == 1 for group in result["byGenre"].values())
    assert "P000" not in json.dumps(result) and "person" not in json.dumps(result)
    for change in [
        {"csv": raw.replace(",4,yes", ",10,yes")}, {"csv": raw.replace("order", "person")},
        {"csv": "[]"}, {"scale": "10"}, {"csv": raw + "\n" + raw.splitlines()[1] * 30000},
        {"csv": raw + "\n" + "\n".join([raw.splitlines()[1]] * 400)},
    ]:
        with pytest.raises(ValueError):
            review_csv(req | change)


def test_crossover_reversal_is_not_hidden_in_a_zero_pooled_median():
    rows = example() + [row | {"person": "P001" + row["person"][-1]} for row in example()]
    for row in rows:
        row["seconds"] = "44" if row["arm"] == row["order"][0] else "40"
    report = summarize(rows[::-1], 4)["byGenre"]["wedding"]["metrics"]["seconds"]
    assert report["medianBminusA"] == 0
    assert report["byOrder"] == {"AB": -4, "BA": 4}
    assert report["directionReversed"]
    assert "byOrder" not in summarize(rows[:4], 2)["byGenre"]["wedding"]["metrics"]["seconds"]
    rows[0]["consent"] = "withdrawn"
    assert "byOrder" not in summarize(rows, 4)["byGenre"]["wedding"]["metrics"]["seconds"]


def test_inconsistent_participant_code_padding_cannot_bypass_withdrawal():
    rows = example()
    rows.append(rows[0] | {"person": "P00000", "consent": "withdrawn"})
    with pytest.raises(ValueError, match="匿名代号"):
        summarize(rows, 2)

def test_incomplete_people_reserve_slots_but_withdrawals_do_not():
    rows = example()
    result = summarize(rows[:-1], 4)["byGenre"]["wedding"]
    assert result["missingArm"] == {"A": 1, "B": 0}
    assert result["openSlots"] == {"AB": 1, "BA": 1}
    assert not result["overPlan"] and not result["balancedAndEnough"]
    withdrawn = rows[:3] + [rows[2] | {"consent": "withdrawn"}]
    result = summarize(withdrawn, 4)["byGenre"]["wedding"]
    assert result["missingArm"] == {"A": 0, "B": 0}
    assert result["openSlots"] == {"AB": 1, "BA": 2}
    same = rows[:2] + [r | {"person": "P0123"} for r in rows[:2]]
    assert summarize(same, 2)["byGenre"]["wedding"]["overPlan"]
