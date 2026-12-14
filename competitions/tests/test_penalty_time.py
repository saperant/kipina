"""Penalty time: a time result plus a count (wrong answers) × a penalty.

Saku's example (Dec 2026): the performance is the time plus one minute per
wrong answer, the fastest gets full points. Times are seconds in formulas.
"""

from decimal import Decimal

import pytest

from competitions.models import Patrol, Series

from .test_time_limit import create, enter, points

pytestmark = pytest.mark.django_db


@pytest.fixture
def series(competition):
    series = Series.objects.create(competition=competition, name="A")
    for number in (1, 2, 3, 4):
        Patrol.objects.create(series=series, number=number, name=f"V{number}")
    return series


def penalty_task(client, competition, series, formula):
    return create(
        client,
        competition,
        series,
        kind="vk",
        formula=formula,
        points="10",
        best_mode="min",
        zero_mode="median",
        zero_factor="1.5",
        **{
            "i0-label": "Aika",
            "i0-kind": "mmss",
            "i1-label": "Väärät vastaukset",
            "i1-kind": "piste",
        },
    )


def test_wrong_answers_add_a_minute_each(client, competition, series):
    task = penalty_task(client, competition, series, "a+60*b")
    enter(task, {1: ["10:00", "0"], 2: ["9:00", "2"], 3: ["12:00", "0"], 4: ["10:30", "3"]})
    # Performances 600, 660, 720, 810 s: best 600, zero 1.5 × median 690 = 1035.
    assert points(series) == {
        1: Decimal("10.0"),
        2: Decimal("8.6"),  # 10 × 375/435
        3: Decimal("7.2"),
        4: Decimal("5.2"),
    }


def test_time_rounded_up_to_whole_minutes_before_the_penalty(client, competition, series):
    task = penalty_task(client, competition, series, "ceil(a,60)+60*b")
    enter(task, {1: ["9:01", "0"], 2: ["9:00", "1"], 3: ["12:00", "0"], 4: ["10:30", "3"]})
    # 9:01 → 10:00 and 9:00 + 1 min are both 600 s: equal, full points.
    result = points(series)
    assert result[1] == result[2] == Decimal("10.0")
