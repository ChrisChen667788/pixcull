"""Moving a milestone must not silently remove a deliverable or mark a release complete."""

import pytest

from scripts.release_plan import DOCS, parse, targets


def test_plan_preserves_every_legacy_milestone():
    rows = targets()
    assert len(rows) == len({r.version for r in rows}) == 200
    assert [r.legacy for r in rows[:100]] == [f"3.{i}" for i in range(176, 276)]
    assert rows[12].version == "4.12.0"
    assert rows[100].version == "10.0.0"


@pytest.mark.parametrize(
    ("before", "broken"),
    [
        ("|002|4.1.0|", "|002|4.0.0|"),
        ("|002|4.1.0|", "|002|4.2.0|"),
        ("|002|4.1.0|", "|002|4.1.0.dev1|"),
        ("|002|4.1.0|", "|002|04.1.0|"),
        ("|原 175|", "|原 160|"),
        ("|序 100|", "|序 101|"),
        ("|局部实现|", "|已验收|"),
        ("|200|", "|201|"),
    ],
)
def test_refuse_ambiguous_or_unsubstantiated_milestones(before, broken):
    text = (DOCS / "ROADMAP-200.md").read_text(encoding="utf-8")
    original = (DOCS / "ROADMAP-v3.176-v3.275.md").read_text(encoding="utf-8")
    assert before in text
    with pytest.raises(ValueError):
        parse(text.replace(before, broken, 1), original)


def test_engineering_queue_remains_visible_while_acceptance_is_pending(monkeypatch, capsys):
    import sys
    from dataclasses import replace

    from scripts import release_plan

    first, second, third = targets()[:3]
    rows = [
        replace(first, status="待专项验收"),
        replace(second, status="局部实现"),
        replace(third, status="待开发"),
    ]
    monkeypatch.setattr(release_plan, "targets", lambda: rows)
    monkeypatch.setattr(sys, "argv", ["release_plan.py"])
    release_plan.main()
    out = capsys.readouterr().out
    assert first.version in out and second.version in out and third.version not in out
    monkeypatch.setattr(sys, "argv", ["release_plan.py", "--version", first.legacy])
    release_plan.main()
    out = capsys.readouterr().out
    assert first.version in out and second.version not in out


def test_100_target_queue_keeps_members_when_work_moves_to_acceptance(monkeypatch, capsys):
    import json
    import sys
    from dataclasses import replace

    from scripts import release_plan

    rows = targets()
    group = release_plan.development_batch(rows)
    assert len(group) == 100
    assert group[0].version == "5.4.0" and group[-1].version == "11.14.1"
    assert {int(r.version.split(".")[0]) for r in group} == set(range(5, 12))
    rows[17] = replace(rows[17], status="待专项验收")
    monkeypatch.setattr(release_plan, "targets", lambda: rows)
    monkeypatch.setattr(sys, "argv", ["release_plan.py", "--batch", "--json"])
    release_plan.main()
    updated = json.loads(capsys.readouterr().out)
    assert [r["index"] for r in updated] == [r.index for r in group]
    assert updated[0]["status"] == "待专项验收"
    with pytest.raises(ValueError):
        release_plan.development_batch(rows[18:])


def test_followup_150_is_stable_and_does_not_replace_the_100(monkeypatch, capsys):
    import json
    import sys
    from dataclasses import replace

    from scripts import release_plan

    rows = targets()
    subset = release_plan.development_batch(rows, 150)
    assert len(subset) == len({r.index for r in subset}) == 150
    assert subset[0].index == 3 and subset[-1].index == 173
    assert {r.index for r in subset}.isdisjoint({1, 2, 4, 5, 12, 33, 104, 116, 158, 165, 167})
    rows[2] = replace(rows[2], status="已验收")
    rows[1] = replace(rows[1], status="局部实现")
    monkeypatch.setattr(release_plan, "targets", lambda: rows)
    monkeypatch.setattr(sys, "argv", ["release_plan.py", "--batch-150", "--json"])
    release_plan.main()
    current = json.loads(capsys.readouterr().out)
    assert [r["index"] for r in current] == [r.index for r in subset]
    assert current[0]["status"] == "已验收"
    with pytest.raises(ValueError):
        release_plan.development_batch(rows[:172], 150)
    with pytest.raises(SystemExit):
        monkeypatch.setattr(sys, "argv", ["release_plan.py", "--batch", "--batch-150"])
        release_plan.main()
