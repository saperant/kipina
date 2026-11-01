"""Formula assembly. Cases from legacy Kipa's doctests."""

import pytest

from scoring.legacy_formula import as_set, make_absolute, substitute_parameters


@pytest.mark.parametrize(
    ("expression", "stack", "patrol", "expected"),
    [
        ("c", ["a", "b"], None, "c"),
        ("c", ["a", "b"], "56", "a.b.c.56"),
        (".c", ["a", "b"], "56", "a.b.c"),
        ("..c", ["a", "b"], "56", "a.c"),
        ("5+...c", ["a", "b"], "56", "5+c"),
        ("5+...c*c", ["a", "b"], "56", "5+c*a.b.c.56"),
        ("a.b...a..56", ["a", "b"], "56", "56"),
        ("eka.toka...eka..56", ["eka", "toka"], "56", "56"),
        ("max(c)", ["a", "b"], "7", "max(a.b.c.7)"),
    ],
)
def test_make_absolute(expression, stack, patrol, expected):
    assert make_absolute(expression, stack, patrol) == expected


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("a", ".a"),
        ("a*b+c", ".a*.b+.c"),
        ("aikavali(...eka.a.b.2.2, a)", "aikavali(...eka.a.b.2, .a)"),
    ],
)
def test_as_set(expression, expected):
    assert as_set(expression) == expected


def test_substitute_parameters_with_shortcuts():
    params = [("vartion_kaava", "a*2"), ("jaettavat", "5"), ("kerroin", "1.5")]
    assert substitute_parameters("jaettavat*med(suor*muk)*kerroin", params) == (
        "5*med(.a*2*..mukana)*1.5"
    )


def test_self_referring_parameter_does_not_hang():
    result = substitute_parameters("x", [("x", "x+1")])
    assert "parametrisilmukka" in result
