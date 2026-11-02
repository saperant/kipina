"""Formulas that would exhaust memory or the stack give an error cell instead."""

import time
from decimal import Decimal

from scoring import model as sm
from scoring.calculate import calculate_series
from scoring.evaluator import compile_formula
from scoring.legacy_formula import MAX_FORMULA_LENGTH, substitute_parameters


def points(formula, parameters=()):
    competition = sm.Competition(name="x")
    series = sm.Series(id=1, name="S")
    task = sm.Task(id=1, name="T", number=1, formula="ss", verified=True)
    task.subtasks.append(
        sm.SubTask(
            id=1,
            name="a",
            type="pk",
            formula="vartion_kaava",
            parameters=[("vartion_kaava", formula), *parameters],
            inputs=[sm.InputDef(id=10, name="a", type="piste")],
        )
    )
    series.tasks.append(task)
    series.patrols.append(sm.Patrol(id=1, number=1, name="P"))
    competition.inputs.append(sm.InputValue(1, 1, 10, "5", None))
    competition.series.append(series)
    return calculate_series(competition, series).rows[0].cells[0]


def test_doubling_parameters_are_stopped():
    """p0 = p1+p1, p1 = p2+p2, …: 2^40 characters without the limit."""
    chain = [(f"p{i}", f"p{i + 1}+p{i + 1}") for i in range(40)] + [("p40", "1")]
    started = time.monotonic()
    formula = substitute_parameters("p0", chain)
    assert len(formula) < MAX_FORMULA_LENGTH
    assert compile_formula(formula).error
    assert points("p0", chain) is None
    assert time.monotonic() - started < 5


def test_deep_brackets_are_a_syntax_error():
    formula = "(" * 3000 + "1" + ")" * 3000
    assert compile_formula(formula).error
    assert points(formula) is None


def test_result_too_large_to_round_is_an_error():
    assert points("pow(1.0000001,999999999999)") is None


def test_normal_formulas_still_work():
    assert points("a*2") == Decimal("10.0")
    assert points("k*a", [("k", "3")]) == Decimal("15.0")
