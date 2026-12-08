"""The "new rules" profile and the difference report against legacy rules."""

from decimal import Decimal
from pathlib import Path

import pytest

from scoring import golden, legacy_xml
from scoring import model as sm
from scoring.calculate import calculate_series
from scoring.compare import compare_series
from scoring.rules import LEGACY, NEW, Rules

DATA = Path(__file__).parent / "data"


def competition(scores, *, max_points=(), tie_break=(None, None, None), numbers=None, jury=()):
    """One series; ``scores[patrol][task]`` is the entered (= scored) value."""
    comp = sm.Competition(name="x")
    series = sm.Series(id=1, name="S", tie_break=tie_break)
    task_count = len(scores[0])
    for t in range(task_count):
        task = sm.Task(
            id=100 + t,
            name=f"T{t}",
            number=numbers[t] if numbers else t + 1,
            verified=True,
            max_points=max_points[t] if t < len(max_points) else "",
        )
        task.subtasks.append(
            sm.SubTask(
                id=200 + t,
                name="a",
                type="pk",
                formula="vartion_kaava",
                parameters=[("vartion_kaava", "a")],
                inputs=[sm.InputDef(id=300 + t, name="a")],
            )
        )
        series.tasks.append(task)
    for p, row in enumerate(scores):
        series.patrols.append(sm.Patrol(id=p + 1, number=p + 1, name=f"P{p + 1}"))
        for t, value in enumerate(row):
            if value is not None:
                comp.inputs.append(sm.InputValue(len(comp.inputs) + 1, p + 1, 300 + t, value))
    for i, (patrol, t, points) in enumerate(jury):
        comp.jury_results.append(sm.JuryResult(i + 1, patrol, 100 + t, points))
    comp.series.append(series)
    return comp, series


def rows(result):
    return [(r.patrol.number, r.placement, r.tie, r.total) for r in result.rows]


def test_profiles():
    assert LEGACY.is_legacy and not NEW.is_legacy
    assert all(getattr(NEW, name) for name in Rules.switches())
    assert LEGACY.with_only("shared_placement").shared_placement


def test_formula_cells_are_the_same():
    comp, series = competition([["4"], ["5"]])
    assert calculate_series(comp, series, NEW).rows[0].cells == [Decimal("5")]


def test_tie_break_3_without_tie_break_2():
    comp, series = competition([["6", "1", "1"], ["5", "1", "2"]], tie_break=(2, None, 3))
    assert [r[0] for r in rows(calculate_series(comp, series))] == [1, 2]
    assert [r[0] for r in rows(calculate_series(comp, series, NEW))] == [2, 1]


def test_tie_break_task_without_points_counts_lowest():
    # Legacy drops all tie-breaks when a compared cell is not a number.
    comp, series = competition([["6", "h"], ["5", "1"], ["5", "0"]], tie_break=(2, None, None))
    assert [r.patrol.number for r in calculate_series(comp, series).rows] == [1, 2, 3]
    comp, series = competition([["5", "e"], ["4", "1"], ["5", "0"]], tie_break=(2, None, None))
    assert [r.patrol.number for r in calculate_series(comp, series).rows] == [1, 2, 3]
    new = calculate_series(comp, series, NEW)
    assert [r.patrol.number for r in new.rows] == [2, 3, 1]  # 5 with 1, 5 with 0, 5 with E


def test_tie_break_1_alone_is_used_with_equal_tie_break_values():
    # Legacy compares the patrols themselves next and gives up on all tie-breaks.
    comp, series = competition([["2", "3"], ["2", "3"], ["1", "4"]], tie_break=(2, None, None))
    assert [r.patrol.number for r in calculate_series(comp, series).rows] == [1, 2, 3]
    assert [r.patrol.number for r in calculate_series(comp, series, NEW).rows] == [3, 1, 2]


def test_shared_placement():
    comp, series = competition([["5"], ["7"], ["5"], ["4"]])
    assert rows(calculate_series(comp, series)) == [
        (2, 1, False, 7),
        (1, 2, True, 5),
        (3, 3, True, 5),
        (4, 4, False, 4),
    ]
    assert rows(calculate_series(comp, series, NEW)) == [
        (2, 1, False, 7),
        (1, 2, True, 5),
        (3, 2, True, 5),
        (4, 4, False, 4),
    ]


def test_tie_resolved_by_tie_break_is_not_marked():
    comp, series = competition([["3", "2"], ["2", "3"]], tie_break=(2, None, None))
    assert [r.tie for r in calculate_series(comp, series).rows] == [True, True]
    new = calculate_series(comp, series, NEW)
    assert rows(new) == [(2, 1, False, 5), (1, 2, False, 5)]


def test_over_max_is_capped():
    comp, series = competition([["12", "3"]], max_points=("10", ""))
    legacy = calculate_series(comp, series)
    assert legacy.rows[0].cells[0] == "12.0 (?)" and legacy.rows[0].total == 3
    new = calculate_series(comp, series, NEW)
    assert new.rows[0].cells[0] == Decimal("10") and new.rows[0].total == 13
    assert new.capped == {(1, 100)}


def test_decimal_max_points():
    comp, series = competition([["1", "1"]], max_points=("10", "2.5"))
    assert calculate_series(comp, series).max_total == 10
    assert calculate_series(comp, series, NEW).max_total == Decimal("12.5")


def test_dropout_by_task_number():
    comp, series = competition([["1", "2", "3"], ["1", "1", "1"]], numbers=(1, 3, 5))
    series.patrols[0].dropped_out_from = 3
    assert calculate_series(comp, series).rows[-1].cells[2] == "K"  # position 3
    legacy = next(r for r in calculate_series(comp, series).rows if r.patrol.number == 1)
    assert legacy.cells == [Decimal("1"), Decimal("2"), "K"]
    new = next(r for r in calculate_series(comp, series, NEW).rows if r.patrol.number == 1)
    assert new.cells == [Decimal("1"), "K", "K"]
    assert new.group == "keskeyttanyt"


def test_jury_points():
    jury = [(1, 0, "4.25"), (1, 1, "h"), (1, 2, "nonsense")]
    comp, series = competition([["1", "1", "1"]], jury=jury)
    assert calculate_series(comp, series).rows[0].cells == [Decimal("4.25"), "h", "nonsense"]
    assert calculate_series(comp, series, NEW).rows[0].cells == [Decimal("4.3"), "H", None]


def test_outside_and_dropped_out_groups():
    comp, series = competition([["1"], ["2"], ["3"], ["4"]])
    series.patrols[0].outside_from = 1
    series.patrols[1].dropped_out_from = 2
    new = calculate_series(comp, series, NEW)
    assert [(r.patrol.number, r.group, r.placement) for r in new.rows] == [
        (4, "mukana", 1),
        (3, "mukana", 2),
        (1, "ulkona", 3),
        (2, "keskeyttanyt", 4),
    ]


def test_comparison_attributes_each_difference():
    comp, series = competition([["3", "1"], ["2", "3"], ["2", "3"]], max_points=("2", ""))
    comparison = compare_series(comp, series)
    by_number = {d.patrol.number: d for d in comparison.patrols}
    assert by_number[1].causes == ["over_max_capped"]
    assert [(c.legacy, c.new) for c in by_number[1].cells] == [("3.0 (?)", Decimal("2"))]
    assert by_number[1].total_changed
    assert by_number[3].causes == ["shared_placement"] and by_number[3].placement_changed
    assert comparison.causes == {"over_max_capped": 1, "shared_placement": 1}
    assert comparison.changed


def test_comparison_without_differences():
    comp, series = competition([["5"], ["4"]])
    comparison = compare_series(comp, series)
    assert comparison.patrols == [] and not comparison.changed


@pytest.mark.parametrize("path", sorted((DATA / "fixtures").glob("*.xml.gz")), ids=lambda p: p.name)
def test_new_rules_on_every_fixture(path):
    """New rules never crash, keep every formula cell they don't fix, and the
    legacy profile is untouched by having calculated them."""
    comp = legacy_xml.read(path)
    before = golden.snapshot(comp)
    for series in comp.series:
        for difference in compare_series(comp, series).patrols:
            if difference.cells or difference.total_changed:
                assert difference.causes, difference
    assert golden.snapshot(comp) == before


def test_calculation_follows_the_competitions_rules():
    comp, series = competition([["12"]], max_points=("10",))
    assert comp.rules == LEGACY
    assert calculate_series(comp, series).rows[0].cells == ["12.0 (?)"]
    comp.rules = NEW
    assert calculate_series(comp, series).rows[0].cells == [Decimal("10")]
    assert calculate_series(comp, series, LEGACY).rows[0].cells == ["12.0 (?)"]


def test_trace_follows_the_competitions_rules():
    from scoring.trace import trace

    comp, series = competition([["12"]], max_points=("10",))
    comp.rules = NEW
    result = trace(comp, series, series.tasks[0], series.patrols[0])
    assert result.cell == Decimal("10")
