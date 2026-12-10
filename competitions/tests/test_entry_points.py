"""The Points column of the entry grid: the results' points with the entered
values, as if the task were checked (Jäpi: it showed only S while entering)."""

import re
from decimal import Decimal

import pytest
from django.urls import reverse

from competitions.models import InputValue, Task
from competitions.results import series_results

from .test_entry import post_cell
from .test_time_limit import create, enter, series  # noqa: F401 - fixture

pytestmark = pytest.mark.django_db

SCORE = re.compile(r'id="score-(\d+)" class="num score"(?: hx-swap-oob="true")?>(.*?)</td>')


def relative_task(client, competition, series):  # noqa: F811
    """Interpolated: full points for the best, zero at 0.5 × median."""
    task = create(
        client,
        competition,
        series,
        kind="rp",
        points="10",
        best_mode="max",
        zero_mode="median",
        zero_factor="0.5",
    )
    Task.objects.filter(pk=task.pk).update(verified=False)
    task.refresh_from_db()
    return task


def page_scores(client, competition, task, mode=""):
    url = reverse("competitions:task_entry", kwargs={"slug": competition.slug, "task_pk": task.pk})
    html = client.get(url + mode).content.decode()
    return {int(pk): text for pk, text in SCORE.findall(html)}


def by_number(series, scores):  # noqa: F811
    return {p.number: scores.get(p.pk) for p in series.patrols.all()}


def test_unchecked_task_shows_points_while_entering(client, competition, series):  # noqa: F811
    task = relative_task(client, competition, series)
    enter(task, {1: ["8"], 2: ["4"], 3: ["6"]})
    # median 6, zero at 3: 4 → 10 × (4 − 3) / (8 − 3) = 2; patrol 4 not entered
    assert by_number(series, page_scores(client, competition, task)) == {
        1: "10,0",
        2: "2,0",
        3: "6,0",
        4: '<span class="marker" title="syöttämättä tai tarkistamatta">S</span>',
    }
    # the results still show the unchecked task as S
    assert {r.cells[0] for r in series_results(series).rows} == {"S"}


def test_points_match_the_results_once_checked(client, competition, series):  # noqa: F811
    task = relative_task(client, competition, series)
    enter(task, {1: ["8"], 2: ["4"], 3: ["6"], 4: ["2"]})
    before = by_number(series, page_scores(client, competition, task))
    task.verified = True
    task.save()
    results = {r.patrol.number: r.cells[0] for r in series_results(series).rows}
    assert results == {1: Decimal("10.0"), 2: Decimal("2.7"), 3: Decimal("6.4"), 4: Decimal("0.0")}
    assert before == {1: "10,0", 2: "2,7", 3: "6,4", 4: "0,0"}


def test_a_save_updates_every_patrols_points(client, competition, series):  # noqa: F811
    task = relative_task(client, competition, series)
    enter(task, {1: ["8"], 2: ["4"], 3: ["6"]})
    patrol = series.patrols.get(number=4)
    definition = task.subtasks.get().inputs.get()
    response = post_cell(client, competition, task, patrol, definition, "2")
    scores = by_number(series, {int(pk): t for pk, t in SCORE.findall(response.content.decode())})
    # the median fell from 6 to 5: everyone's points changed, not only patrol 4's
    assert scores == {1: "10,0", 2: "2,7", 3: "6,4", 4: "0,0"}


def test_second_entry_has_no_points(client, competition, series):  # noqa: F811
    task = relative_task(client, competition, series)
    enter(task, {1: ["8"]})
    url = reverse("competitions:task_entry", kwargs={"slug": competition.slug, "task_pk": task.pk})
    html = client.get(url + "?mode=verification").content.decode()
    assert 'class="num score"' not in html
    patrol = series.patrols.get(number=1)
    definition = task.subtasks.get().inputs.get()
    InputValue.objects.filter(patrol=patrol).update(verification="8")
    response = post_cell(client, competition, task, patrol, definition, "8", mode="verification")
    assert response.status_code == 200
    assert "score-" not in response.content.decode()
