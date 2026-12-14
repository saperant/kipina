"""The expanded formula (avattu kaava) on the task definition and in the editor."""

import html

import pytest
from django.urls import reverse

from .test_tasks import edit_url
from .test_time_limit import create, series, task_data  # noqa: F401 - fixture

pytestmark = pytest.mark.django_db


def test_task_list_shows_the_expanded_formula_with_the_task_formula(client, competition, series):  # noqa: F811
    task = create(client, competition, series, kind="vk", formula="a+60*b", points="10")
    task.formula = "a*2"
    task.save()
    url = reverse(
        "competitions:series_tasks", kwargs={"slug": competition.slug, "series_pk": series.pk}
    )
    page = html.unescape(client.get(url).content.decode())
    assert "Avattu laskentakaava" in page
    # The task formula "a*2" wraps the sub-task's formula; one sub-task: plain names.
    assert "max([0,max(interpoloi(max([(a+60*b)" in page
    assert "))])*2</pre>" in page
    assert "90817263544536271809" not in page


def test_editor_preview_shows_the_readable_formula(client, competition, series):  # noqa: F811
    task = create(client, competition, series, kind="vk", formula="a+60*b", points="10")
    response = client.post(
        edit_url(competition, task),
        task_data(kind="vk", formula="a+30*b", points="10", **{"i1-label": "Virheet"})
        | {"action": "preview"},
    )
    page = html.unescape(response.content.decode())
    assert "(a+30*b)" in page
    assert "90817263544536271809" not in page
