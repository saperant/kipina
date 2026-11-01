"""Expression evaluation. Cases ported from legacy Kipa's evaluator tests."""

from decimal import Decimal

import pytest

from scoring.evaluator import ERROR, NOT_ENTERED, PATROL, Evaluation, compile_formula
from scoring.runtime import Num, Set


def calc(expression, variables=None, patrol="1"):
    return Evaluation(Set(variables or {})).evaluate(compile_formula(expression), patrol)


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("5+5", Decimal("10")),
        (" 5 + 5 ", Decimal("10")),
        ("0.5*2+10.5000", Decimal("11.5000")),
        ("2*(1+9)", Decimal("20")),
        ("10*((1+2)+(5*10))", Decimal("530")),
        ("5+2**5", Decimal("37")),
        ("5+2++5", Decimal("12")),
        ("5+2--5", Decimal("12")),
        ("5+2+-5", Decimal("2")),
        ("3*(1-5)", Decimal("-12")),
        ("abs(-1)", Decimal("1")),
        ("(2)-1", Decimal("1")),
        ("2<3", Decimal("1")),
        ("max([0,-2])", Decimal("0")),
        ("aikavali(82800,3600)", Decimal("7200")),
        ("interpoloi(5,10,4,0)", Decimal("2")),
        ("interpoloi(20,10,4,0)", Decimal("4")),
        ("med([1,5,3,4])", Decimal("3.5")),
        ("if(1<2,7,8)", Decimal("7")),
    ],
)
def test_arithmetic(expression, expected):
    assert calc(expression) == expected


@pytest.mark.parametrize(
    "expression", ["10*)(1+2)+(5*10))", "10*(1+2)+(5*10))", "10/0", "", "5+2*/5"]
)
def test_errors_give_error_marker(expression):
    assert calc(expression) is ERROR


@pytest.mark.parametrize("expression", ["tyhja_muuttuja*5", "a+ b-c*d", "tuntematon(1)"])
def test_missing_names_are_not_entered(expression):
    assert calc(expression) == NOT_ENTERED


def test_long_decimal_is_a_number():
    assert calc("-0.008333333333333333333333333333*0.0") is not None


def test_variables_and_functions():
    assert calc("a", {"a": 1}) == Decimal("1")
    assert calc("log(a)", {"a": Decimal("100")}) == Decimal("2")
    assert calc("min(a)", {"a": Decimal("4")}) == Decimal("4")
    assert calc("med(a)", {"a": Decimal("4")}) == Decimal("4")
    assert calc("min([a,3,1])", {"a": Decimal("100")}) == Decimal("1")


def test_sets_operate_per_patrol_over_common_keys():
    tree = {
        "t": Set(
            {
                "a": Set({"a": Set({"1": Num(10), "2": Num(20), "3": Num(30)})}),
                "mukana": Set({"1": 1, "3": 1}),
            }
        )
    }
    # Median of participating patrols only (patrol 2 is not participating).
    assert calc("med(t.a.a*t.mukana)", tree) == Decimal("20")
    assert calc("0+t.a.a.2", tree) == Decimal("20")
    assert calc("0+t.a.a.9", tree) == NOT_ENTERED
    # Legacy quirk: a path at the very start is not recognised (task formulas
    # always start with "max([0,", so real data never hits this).
    assert calc("t.a.a.2", tree) is ERROR


def test_string_inputs_count_as_zero_in_arithmetic():
    tree = {"t": Set({"a": Set({"a": Set({"1": "h"})})})}
    assert calc("0+t.a.a.1+5", tree) == Decimal("5")


def test_patrol_placeholder_is_filled_in():
    tree = {"t": Set({"a": Set({"a": Set({"1": Num(1), "2": Num(2)})})})}
    compiled = compile_formula(f"0+t.a.a.{PATROL}*10")
    evaluation = Evaluation(Set(tree))
    assert evaluation.evaluate(compiled, "1") == Decimal("10")
    assert evaluation.evaluate(compiled, "2") == Decimal("20")


def test_formulas_are_compiled_once():
    assert compile_formula("1+2+3") is compile_formula("1+2+3")


def test_patrol_independent_parts_are_evaluated_once(monkeypatch):
    from scoring import runtime

    calls = []
    median = runtime.FUNCTIONS["med"]

    def counting_median(*args):
        calls.append(args)
        return median(*args)

    monkeypatch.setitem(runtime.FUNCTIONS, "med", counting_median)
    values = Set({"1": Num(1), "2": Num(2), "3": Num(3)})
    tree = Set({"t": Set({"a": Set({"a": values}), "mukana": Set({"1": 1, "2": 1, "3": 1})})})
    compiled = compile_formula(f"0+t.a.a.{PATROL}-med(t.a.a*t.mukana)")
    evaluation = Evaluation(tree)
    results = [evaluation.evaluate(compiled, p) for p in ("1", "2", "3")]
    assert results == [Decimal("-1"), Decimal("0"), Decimal("1")]
    assert len(calls) == 1  # the median is computed once per series


def test_no_python_execution():
    for expression in ["__import__('os').system('true')", "().__class__", "open('x')"]:
        assert calc(expression) in (ERROR, NOT_ENTERED)
