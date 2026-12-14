"""Post-processing of one series (legacy profile): cells, rounding, totals, ranking.

The golden tests check all of this on real competitions; these tests pin the
individual rules and the cases no fixture contains (error cells, decimal max
points, odd formula results, unusual tie-break settings).
"""

import threading
from decimal import Decimal, localcontext

import pytest

from scoring import model as sm
from scoring.calculate import calculate_series
from scoring.compare import compare_series
from scoring.rules import LEGACY, NEW
from scoring.runtime import FUNCTIONS, Num

from .test_rules import competition, rows


def series_of(formulas, values, *, verified=True, max_points=(), tie_break=(None, None, None)):
    """One series with one task per formula; ``values[patrol][task]`` is input ``a``."""
    comp = sm.Competition(name="x")
    series = sm.Series(id=1, name="S", tie_break=tie_break)
    for t, formula in enumerate(formulas):
        task = sm.Task(
            id=100 + t,
            name=f"T{t}",
            number=t + 1,
            verified=verified,
            max_points=max_points[t] if t < len(max_points) else "",
        )
        task.subtasks.append(
            sm.SubTask(
                id=200 + t,
                name="a",
                type="pk",
                formula="vartion_kaava",
                parameters=[("vartion_kaava", formula)],
                inputs=[sm.InputDef(id=300 + t, name="a")],
            )
        )
        series.tasks.append(task)
    for p, row in enumerate(values):
        series.patrols.append(sm.Patrol(id=p + 1, number=p + 1, name=f"P{p + 1}"))
        for t, value in enumerate(row):
            if value is not None:
                comp.inputs.append(sm.InputValue(len(comp.inputs) + 1, p + 1, 300 + t, value))
    comp.series.append(series)
    return comp, series


def cells(formulas, values, **kwargs):
    comp, series = series_of(formulas, values, **kwargs)
    result = calculate_series(comp, series)
    by_number = {r.patrol.number: r for r in result.rows}
    return [(by_number[n].cells, by_number[n].total) for n in sorted(by_number)]


# --- Rounding ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2.45", "2.5"),
        ("2.449", "2.4"),
        ("0.05", "0.1"),
        ("2.25", "2.3"),
        ("7", "7.0"),
    ],
)
def test_points_are_rounded_half_up_to_a_tenth(value, expected):
    [(row, total)] = cells(["a"], [[value]])
    assert row == [Decimal(expected)]
    assert str(row[0]) == expected


def test_total_is_the_sum_of_rounded_cells():
    # 0.25 + 0.25 rounds to 0.3 + 0.3 = 0.6, not round(0.5) = 0.5
    [(row, total)] = cells(["a", "a"], [["0.25", "0.25"]])
    assert row == [Decimal("0.3"), Decimal("0.3")]
    assert total == Decimal("0.6")


def test_no_negative_zero():
    [(row, _)] = cells(["(-a)*0"], [["3"]])
    assert str(row[0]) == "0.0"


def test_decimal_arithmetic_has_no_binary_float_error():
    # 0.1 + 0.2 is 0.30000000000000004 in floats; three times that is 0.9000…1
    [(row, _)] = cells(["(a+0.2)*3-0.9"], [["0.1"]])
    assert row == [Decimal("0.0")]


# --- Values that are not numbers -------------------------------------------


def test_float_looking_literals_are_decimals():
    """Legacy eval made ``5.`` a float, and Decimal + float silently gave 0."""
    [(row, total)] = cells(["a+5.", "a*2."], [["1.5", "1.5"]])
    assert row == [Decimal("6.5"), Decimal("3.0")]
    assert total == Decimal("9.5")


@pytest.mark.parametrize("formula", ["[1,2]", "(1,2)", "[a,a]"])
def test_a_list_result_is_an_error_cell_not_a_crash(formula):
    [(row, total)] = cells(["a", formula], [["2", "2"]], max_points=("", "10"))
    assert row == [Decimal("2.0"), None]
    assert total == Decimal("2.0")


def test_nan_input_from_an_import_is_an_error_cell():
    # The entry form refuses NaN, but an imported backup may contain it.
    result = cells(["sum(...t0.a.a)", "a"], [["NaN", "1"], ["2", "3"]])
    assert result[0][0][0] is None
    assert result[1][0][0] is None
    assert result[0][1] == Decimal("1.0")


def test_formula_error_cell_is_none_and_not_counted():
    [(row, total)] = cells(["a/0", "a"], [["2", "2"]])
    assert row == [None, Decimal("2.0")]
    assert total == Decimal("2.0")


def test_missing_input_is_s():
    assert cells(["a"], [[None]]) == [(["S"], 0)]


# --- Markers -----------------------------------------------------------------


def test_markers_h_e_and_unchecked():
    result = cells(["a"], [["h"], ["e"], ["4"]])
    assert [r[0] for r in result] == [["H"], ["E"], [Decimal("4.0")]]
    assert cells(["a"], [["4"]], verified=False) == [(["S"], 0)]


def test_dropped_out_gets_k_from_its_task_on():
    comp, series = competition([["1", "2", "3"]])
    series.patrols[0].dropped_out_from = 2
    [row] = calculate_series(comp, series).rows
    assert row.cells == [Decimal("1.0"), "K", "K"]
    assert row.group == "ulkona"
    assert row.total == Decimal("1.0")


# --- Jury decisions ------------------------------------------------------------


def test_jury_overrides_s_and_k_and_only_the_first_counts():
    comp, series = competition([["1", "2"]], jury=[(1, 1, "5.5"), (1, 1, "9")])
    series.tasks[1].verified = False
    series.patrols[0].dropped_out_from = 2
    [row] = calculate_series(comp, series).rows
    assert row.cells == [Decimal("1.0"), Decimal("5.5")]


def test_jury_points_are_not_rounded_in_legacy():
    comp, series = competition([["1"]], jury=[(1, 0, "4.45")])
    assert calculate_series(comp, series).rows[0].cells == [Decimal("4.45")]
    assert calculate_series(comp, series, NEW).rows[0].cells == [Decimal("4.5")]


@pytest.mark.parametrize("text", ["NaN", "nan", "sNaN", "Infinity", "-inf"])
def test_jury_value_that_is_not_finite_is_kept_as_text(text):
    comp, series = competition([["1"], ["2"]], max_points=("5",), jury=[(1, 0, text)])
    result = calculate_series(comp, series)
    row = next(r for r in result.rows if r.patrol.number == 1)
    assert row.cells == [text]
    assert row.total == 0


# --- Max points --------------------------------------------------------------


@pytest.mark.parametrize("limit", ["2.3", "0.3", "1.7", "5"])
def test_score_equal_to_decimal_max_points_is_not_over(limit):
    """Legacy compared with float(max points); 2.3 > 2.2999… flagged a valid score."""
    [(row, total)] = cells(["a"], [[limit]], max_points=(limit,))
    assert row == [Decimal(limit).quantize(Decimal("0.1"))]
    assert total == Decimal(limit)


def test_score_above_max_points_is_flagged_and_not_counted():
    [(row, total)] = cells(["a", "a"], [["2.4", "1"]], max_points=("2.3", ""))
    assert row == ["2.4 (?)", Decimal("1.0")]
    assert total == Decimal("1.0")


def test_jury_points_above_max_are_flagged():
    comp, series = competition([["1"]], max_points=("3",), jury=[(1, 0, "4")])
    assert calculate_series(comp, series).rows[0].cells == ["4 (?)"]


@pytest.mark.parametrize("limit", ["abc", "4,5x", "nan"])
def test_max_points_that_are_not_a_number_are_no_limit(limit):
    """Only an import can store these; legacy crashed on float("abc")."""
    [(row, _)] = cells(["a"], [["9"]], max_points=(limit,))
    assert row == [Decimal("9.0")]


# --- Ranking -----------------------------------------------------------------


def test_tie_break_3_is_ignored_without_tie_break_2():
    comp, series = competition([["5", "0", "0", "1"], ["4", "0", "0", "2"]], tie_break=(2, None, 4))
    assert rows(calculate_series(comp, series)) == [(1, 1, True, 6), (2, 2, True, 6)]
    # With tie-break 2 set, tie-break 3 decides.
    comp, series = competition([["5", "0", "0", "1"], ["4", "0", "0", "2"]], tie_break=(2, 3, 4))
    assert [r[0] for r in rows(calculate_series(comp, series))] == [2, 1]


def test_tie_break_that_is_not_a_number_drops_all_tie_breaks():
    # Patrol 2 has S in the tie-break task, so legacy orders by total only.
    comp, series = competition([["3", "1"], ["4", None]], tie_break=(2, None, None))
    result = calculate_series(comp, series)
    assert [r.total for r in result.rows] == [Decimal("4.0"), Decimal("4.0")]
    assert all(r.tie for r in result.rows)


def test_tie_break_decides_order_but_both_are_still_marked():
    comp, series = competition([["3", "1"], ["2", "2"]], tie_break=(2, None, None))
    assert rows(calculate_series(comp, series)) == [
        (2, 1, True, Decimal("4.0")),
        (1, 2, True, Decimal("4.0")),
    ]


# --- Functions -----------------------------------------------------------------


def test_mean_and_median():
    values = [["1"], ["2"], ["3"], ["4"]]
    for formula, expected in [("kesk(.a)", "2.5"), ("med(.a)", "2.5"), ("kesk(...t0.a.a)", "2.5")]:
        assert {r[0][0] for r in cells([formula], values)} == {Decimal(expected)}


def test_mean_leaves_out_patrols_with_h():
    values = [["2"], ["4"], ["h"]]
    result = cells(["kesk(.a*...t0.mukana)"], values)
    assert result[0][0] == [Decimal("3.0")]


@pytest.mark.parametrize(
    ("formula", "expected"),
    [
        ("floor(a)", "2.0"),
        ("ceil(a)", "3.0"),
        # Kipinä: a step (time to whole minutes) and round (half up).
        ("floor(a*100,60)", "240.0"),
        ("ceil(a*100,60)", "300.0"),
        ("ceil(a,0.5)", "2.5"),
        ("floor(a,0.4)", "2.4"),
        ("round(a)", "3.0"),
        ("round(a/3,2)*100", "83.0"),
        ("round(a*101,-1)", "250.0"),
        # A step that is not positive is an error; like every function, 0.
        ("ceil(a,0)", "0.0"),
        ("ceil(a,0-60)", "0.0"),
        ("round(a,0.5)", "0.0"),
        ("abs(0-a)", "2.5"),
        ("sqrt(a*a)", "2.5"),
        ("pow(a,2)", "6.3"),
        ("if(a>2,1,2)", "1.0"),
        ("aikavali(a,a-1)", "86399.0"),
        ("mod(a*2,2)", "1.0"),
        ("log(a*40)", "2.0"),
        # Legacy behaviour: a failing function gives 0, not an error.
        ("sqrt(0-a)", "0.0"),
        ("ln(a-a)", "0.0"),
    ],
)
def test_function_library(formula, expected):
    [(row, _)] = cells([formula], [["2.5"]])
    assert row == [Decimal(expected)]


@pytest.mark.parametrize(
    ("call", "expected"),
    [
        (("floor", "2.5"), "2"),
        (("ceil", "125", "60"), "180"),
        (("floor", "125", "60"), "120"),
        (("ceil", "0.05", "0.1"), "0.1"),
        (("round", "2.45", "1"), "2.5"),
        (("round", "2.449", "1"), "2.4"),
        (("round", "0.125", "2"), "0.13"),
        (("round", "1234", "-2"), "1200"),
        (("round", "-2.5"), "-3"),
    ],
)
def test_rounding_functions_stay_exact_decimals(call, expected):
    name, *args = call
    result = FUNCTIONS[name](*(Num(a) for a in args))
    assert isinstance(result, Decimal)
    assert result == Decimal(expected)


def test_rounding_functions_work_per_patrol():
    """``ceil(.a, 60)``: every patrol's time rounded up to whole minutes."""
    result = cells(["ceil(a,60)-min(ceil(.a,60))+60"], [["61"], ["181"], ["h"]])
    assert [row for row, _ in result] == [[Decimal("60.0")], [Decimal("180.0")], ["H"]]


def test_functions_use_the_calling_threads_decimal_context():
    """sqrt etc. once used a context captured at import, shared by all threads."""
    seen = []

    def run():
        with localcontext() as context:
            context.prec = 3
            seen.append(FUNCTIONS["sqrt"](Num(2)))

    thread = threading.Thread(target=run)
    thread.start()
    thread.join()
    assert seen == [Decimal("1.41")]
    assert len(str(FUNCTIONS["sqrt"](Num(2)))) == 29  # 28 digits in this thread


# --- Interpolation (R8) --------------------------------------------------------

STANDARD = "interpoloi(a,2700,1,3600)"


def test_legacy_interpolation_rounds_an_exact_half_down():
    """1 point at 2700 s, 0 at 3600 s: 2925 s is exactly 0.75 points."""
    comp, series = series_of([STANDARD], [["2925"]])
    assert calculate_series(comp, series, LEGACY).rows[0].cells == [Decimal("0.7")]
    assert calculate_series(comp, series, NEW).rows[0].cells == [Decimal("0.8")]


def test_r8_is_reported_as_the_cause():
    comp, series = series_of([STANDARD], [["2925"], ["2700"]])
    comparison = compare_series(comp, series)
    assert comparison.causes == {"exact_arithmetic": 1}
    [difference] = comparison.patrols
    assert difference.patrol.number == 1
    assert difference.causes == ["exact_arithmetic"]


def test_r8_snaps_other_divisions_too():
    """13/12*3 is 3.25; in 28 digits 3.2499…9, which legacy rounds down."""
    comp, series = series_of(["a/12*3"], [["13"]])
    assert calculate_series(comp, series, LEGACY).rows[0].cells == [Decimal("3.2")]
    assert calculate_series(comp, series, NEW).rows[0].cells == [Decimal("3.3")]
    # a mean as the zero point: inputs 2, 2, 3 → zero at 14/3, patrol 3 gets 6.25
    comp, series = series_of(["interpoloi(a,2,10,2*kesk(.a))"], [["2"], ["2"], ["3"]])
    new = {r.patrol.number: r.cells[0] for r in calculate_series(comp, series, NEW).rows}
    old = {r.patrol.number: r.cells[0] for r in calculate_series(comp, series).rows}
    assert (old[3], new[3]) == (Decimal("6.2"), Decimal("6.3"))


def test_new_rules_count_whole_number_cells_as_points():
    """max(...mukana) gives a whole number (int) cell: capped by R4, ranked by R2."""
    comp, series = series_of(["max(...T0.mukana)"], [["1"]], max_points=("0.5",))
    assert calculate_series(comp, series).rows[0].cells == ["1 (?)"]
    result = calculate_series(comp, series, NEW)
    assert result.rows[0].cells == [Decimal("0.5")] and result.capped == {(1, 100)}


def test_r4_cap_is_shown_to_a_tenth_and_never_above_max():
    comp, series = competition([["3"]], max_points=("2.25",))
    assert calculate_series(comp, series, NEW).rows[0].cells == [Decimal("2.2")]
    comp, series = competition([["3"]], max_points=("2",))
    assert str(calculate_series(comp, series, NEW).rows[0].cells[0]) == "2.0"


def test_r7_jury_negative_zero():
    comp, series = competition([["1"]], jury=[(1, 0, "-0.04")])
    assert str(calculate_series(comp, series, NEW).rows[0].cells[0]) == "0.0"


def test_legacy_group_sort_quirk_is_not_blamed_on_every_switch():
    """Legacy skips the outside group's tie-break when the inside group's fails."""
    comp, series = competition(
        [["5", "h"], ["4", "1"], ["4", "0"], ["3", "1"]], tie_break=(2, None, None)
    )
    series.patrols[2].outside_from = 1
    series.patrols[3].outside_from = 1
    comparison = compare_series(comp, series)
    for difference in comparison.patrols:
        assert set(difference.causes) <= {"tie_break_robust", "shared_placement"}


# --- Names with letters outside ASCII ------------------------------------------
# Old Kipa ran formulas with Python 2 eval and refused ä, ö and å in task
# names. Kipinä's formula language takes any letter in a name.

NORDIC = ["Ensiapu ja ärsykkeet", "Öljyntorjunta", "Åland"]


def test_task_names_with_nordic_letters_are_calculated():
    comp, series = series_of(["a", "a*2", "a+1"], [["1", "2", "3"], ["4", "5", "6"]])
    for task, name in zip(series.tasks, NORDIC, strict=True):
        task.name = name
    rows = {r.patrol.number: r.cells for r in calculate_series(comp, series).rows}
    assert rows == {
        1: [Decimal("1.0"), Decimal("4.0"), Decimal("4.0")],
        2: [Decimal("4.0"), Decimal("10.0"), Decimal("7.0")],
    }


@pytest.mark.parametrize(
    ("formula", "expected"),
    [
        ("sum(...öljyntorjunta.a.a)", ["7.0", "7.0"]),  # every patrol's value
        ("a+...öljyntorjunta.a.a.vartio", ["3.0", "9.0"]),  # this patrol's
        ("...ensiapujaärsykkeet.a.a.vartio*10", ["10.0", "40.0"]),
        ("max(...åland.a.a)", ["6.0", "6.0"]),
    ],
)
def test_a_formula_refers_to_a_nordic_named_task(formula, expected):
    comp, series = series_of(["a", "a", "a", formula], [["1", "2", "3", "1"], ["4", "5", "6", "4"]])
    for task, name in zip(series.tasks, [*NORDIC, "Viittaus"], strict=True):
        task.name = name
    rows = {r.patrol.number: r.cells for r in calculate_series(comp, series).rows}
    assert [rows[1][3], rows[2][3]] == [Decimal(e) for e in expected]


def test_parameter_names_with_nordic_letters():
    comp, series = series_of(["a"], [["2"]])
    series.tasks[0].subtasks[0].parameters = [
        ("vartion_kaava", "a*kerroin_ä"),
        ("kerroin_ä", "3"),
    ]
    [row] = calculate_series(comp, series).rows
    assert row.cells == [Decimal("6.0")]


# --- Stray (decimal) commas (R9) ----------------------------------------------


def test_decimal_comma_is_an_error_cell_under_new_rules():
    """Saku's case: points a*0,2 became max([0,a*0,2]) = 2 whatever a was."""
    comp, series = series_of(["a*0,2", "(a*0,25)+(a*0,125)", "a*0.2"], [["7", "7", "7"]])
    legacy = calculate_series(comp, series, LEGACY).rows[0].cells
    assert legacy == [Decimal("2.0"), None, Decimal("1.4")]  # unchanged: old Kipa's result
    new = calculate_series(comp, series, NEW).rows[0].cells
    assert new == [None, None, Decimal("1.4")]


def test_r9_is_reported_as_the_cause():
    comp, series = series_of(["a*0,2"], [["7"]])
    comparison = compare_series(comp, series)
    assert comparison.causes.get("stray_comma_error") == 1


def test_commas_in_calls_and_lists_are_fine():
    comp, series = series_of(["max(a,0.5)+min([a,1])"], [["7"]])
    assert calculate_series(comp, series, NEW).rows[0].cells == [Decimal("8.0")]
