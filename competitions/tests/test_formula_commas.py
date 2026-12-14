"""A comma outside brackets in a formula is refused (``a*0,2`` for ``a*0.2``).

Formulas are substituted into the template as text, so such a comma split
the surrounding call: ``a*0,0,2`` as points became ``max([0,a*0,0,2])`` = 2.
"""

from decimal import Decimal

import pytest
from django.urls import reverse

from competitions import task_editor as te
from competitions.cache import bump_data_version
from competitions.models import Patrol, Series

from .test_tasks import create_url
from .test_time_limit import task_data

pytestmark = pytest.mark.django_db

MESSAGE = "pilkku funktion sulkujen ulkopuolella"


@pytest.fixture
def series(competition):
    series = Series.objects.create(competition=competition, name="A")
    Patrol.objects.create(series=series, number=1, name="V1")
    return series


@pytest.mark.parametrize(
    "formula",
    ["a*0,2", "a*0,0,2", "a,b", "(a),5", "max(a,b),1", "(a*0,25)+(b*0,125)", "max((a,1))"],
)
def test_comma_outside_brackets_is_refused(formula):
    with pytest.raises(te.Invalid):
        te.check_commas(formula, "Kaava")


@pytest.mark.parametrize(
    "formula", ["a*0.2", "max(a,0.5)", "max([a,b])", "if(a>1,2,3)", "max((a),b)", "f(a)(b,c)", ""]
)
def test_commas_inside_brackets_are_fine(formula):
    te.check_commas(formula, "Kaava")


def post(client, competition, series, **fields):
    client.force_login(competition.created_by)
    data = task_data(**{k: v for k, v in fields.items() if k != "task_formula"})
    if "task_formula" in fields:
        data["formula"] = fields["task_formula"]
    return client.post(create_url(competition, series), data)


def test_points_formula_with_decimal_comma_is_not_saved(client, competition, series):
    response = post(client, competition, series, kind="pk", formula="a*0,2")
    assert response.status_code == 200
    assert MESSAGE in response.content.decode()
    assert not series.tasks.exists()


def test_performance_formula_with_decimal_comma_is_not_saved(client, competition, series):
    response = post(
        client, competition, series, kind="vk", formula="a+60*b,5", best_mode="min", points="5"
    )
    assert response.status_code == 200
    assert MESSAGE in response.content.decode()


def test_task_formula_with_comma_is_not_saved(client, competition, series):
    response = post(client, competition, series, task_formula="a,5")
    assert response.status_code == 200
    assert MESSAGE in response.content.decode()


def test_points_formula_with_a_point_is_saved(client, competition, series):
    response = post(client, competition, series, kind="pk", formula="max(a,0)*0.2")
    assert response.status_code == 302


def test_an_old_formula_with_a_comma_can_be_saved_unchanged(client, competition, series):
    """An imported formula keeps working as before; only new text is checked."""
    response = post(client, competition, series, kind="pk", formula="a")
    assert response.status_code == 302
    subtask = series.tasks.get().subtasks.get()
    subtask.parameters.filter(name="vartion_kaava").update(value="a*0,2")
    data = te.SubTaskData(id=subtask.pk, kind="pk", formula="a*0,2")
    te.check_new_formulas(data, subtask)  # unchanged: no error
    with pytest.raises(te.Invalid):
        te.check_new_formulas(te.SubTaskData(kind="pk", formula="a*0,3"), subtask)


def test_fixed_full_points_formula_is_checked():
    data = te.SubTaskData(kind="vk", formula="a", best_mode="fixed", best_value="10,5")
    with pytest.raises(te.Invalid, match="Full points|Täysien"):
        te.check_new_formulas(data, None)


def saved_with_decimal_comma(client, competition, series):
    """A task saved before the check: points a*0,2 (as in Saku's competition)."""
    from .test_time_limit import enter

    assert post(client, competition, series, kind="pk", formula="a").status_code == 302
    task = series.tasks.get()
    task.verified = True
    task.save()
    task.subtasks.get().parameters.filter(name="vartion_kaava").update(value="a*0,2")
    enter(task, {1: ["7"]})
    return task


def test_saved_decimal_comma_is_an_error_cell_with_new_rules(client, competition, series):
    from .test_time_limit import points

    saved_with_decimal_comma(client, competition, series)
    assert points(series) == {1: None}
    competition.scoring_rules = competition.ScoringRules.LEGACY
    competition.save()
    bump_data_version(competition)
    assert points(series) == {1: Decimal("2.0")}  # old Kipa's (wrong) result, unchanged


def test_saved_decimal_comma_is_shown_on_the_task_pages(client, competition, series):
    task = saved_with_decimal_comma(client, competition, series)
    edit = client.get(reverse("competitions:task_edit", args=[competition.slug, task.pk]))
    assert MESSAGE in edit.content.decode()
    steps = client.get(
        reverse("competitions:task_trace", args=[competition.slug, task.pk]), {"patrol": "p-1"}
    )
    page = steps.content.decode()
    assert "desimaalipilkku" in page
    assert "a: vartion_kaava" in page
