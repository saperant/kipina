"""The points curve drawn automatically for a sub-task with a time limit."""

from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.urls import reverse
from django.utils import translation

from competitions import time_chart as tc

from .test_tasks import edit_url
from .test_time_limit import create, series  # noqa: F401 - fixture

pytestmark = pytest.mark.django_db


def data(**values):
    base = {
        "kind": "kp",
        "time_limit": True,
        "time_mode": "duration",
        "allowed_time": "1:00:00",
        "zero_overtime": "15:00",
        "points": "",
    }
    return SimpleNamespace(**(base | values))


def test_target_time_chart_marks_full_half_and_zero():
    chart = tc.for_data(data(kind="ta", points="20", allowed_time="4:25:00", zero_overtime="15:00"))
    assert chart.allowed == Decimal(15900)
    assert chart.zero == Decimal(900)
    assert [t.label for t in chart.ticks] == ["4:25:00", "4:32:30", "4:40:00"]
    assert (chart.full_text, chart.half_text) == ("20", "10")
    # Flat at full points, down to zero at the zero point, then flat at zero.
    xs = [Decimal(p.split(",")[0]) for p in chart.path.split()]
    ys = [Decimal(p.split(",")[1]) for p in chart.path.split()]
    assert xs == sorted(xs)
    assert ys[0] == ys[1] == chart.y_full and ys[2] == ys[3] == chart.y_zero
    assert xs[1] == chart.ticks[0].x and xs[2] == chart.ticks[2].x
    # The half-points mark lies on the curve, half way down.
    assert chart.ticks[1].x == (xs[1] + xs[2]) / 2
    assert chart.y_half == (chart.y_full + chart.y_zero) / 2


def test_overtime_entered_directly_starts_from_zero():
    chart = tc.for_data(data(time_mode="overtime", allowed_time="", zero_overtime="7:20"))
    assert chart.overtime
    assert [t.label for t in chart.ticks] == ["0:00", "3:40", "7:20"]
    assert chart.points is None  # points entered directly: "full"


def test_odd_seconds_show_the_half_second():
    with translation.override("fi"):
        chart = tc.for_data(data(zero_overtime="0:15"))
        assert chart.ticks[1].label == "1:00:07,5"


def test_points_of_a_raw_points_task_are_its_max():
    with translation.override("fi"):
        chart = tc.for_data(data(kind="rp", points="7.5"))
        assert (chart.full_text, chart.half_text) == ("7,5", "3,75")


@pytest.mark.parametrize(
    "values",
    [
        {"time_limit": False},
        {"kind": "custom"},
        {"zero_overtime": ""},
        {"zero_overtime": "0:00"},
        {"zero_overtime": "abc"},
        {"allowed_time": ""},
    ],
)
def test_no_chart_without_a_complete_time_limit(values):
    assert tc.for_data(data(**values)) is None


def test_stored_sub_task_gives_the_same_chart(client, competition, series):  # noqa: F811
    task = create(
        client,
        competition,
        series,
        kind="ta",
        points="20",
        time_mode="duration",
        allowed_time="4:25:00",
        zero_overtime="15:00",
    )
    chart = tc.for_subtask(task.subtasks.get())
    assert [t.label for t in chart.ticks] == ["4:25:00", "4:32:30", "4:40:00"]
    assert chart.points == Decimal(20)


def test_stored_overtime_sub_task(client, competition, series):  # noqa: F811
    task = create(
        client, competition, series, time_limit="on", time_mode="overtime", zero_overtime="15:00"
    )
    chart = tc.for_subtask(task.subtasks.get())
    assert chart.overtime and chart.points is None
    assert [t.label for t in chart.ticks] == ["0:00", "7:30", "15:00"]


def test_no_chart_without_a_time_limit(client, competition, series):  # noqa: F811
    task = create(client, competition, series)
    assert tc.for_subtask(task.subtasks.get()) is None
    html = client.get(edit_url(competition, task)).content.decode()
    assert "time-chart" not in html


def test_editor_and_task_list_show_the_chart(client, competition, series):  # noqa: F811
    task = create(
        client,
        competition,
        series,
        kind="ta",
        points="20",
        time_mode="duration",
        allowed_time="4:25:00",
        zero_overtime="15:00",
    )
    html = client.get(edit_url(competition, task)).content.decode()
    assert 'class="time-chart" data-time-chart' in html and "<polyline" in html
    assert "4:32:30" in html
    url = reverse(
        "competitions:series_tasks", kwargs={"slug": competition.slug, "series_pk": series.pk}
    )
    html = client.get(url).content.decode()
    assert 'class="time-chart"' in html and "data-time-chart" not in html
    assert "4:40:00" in html


def test_preview_redraws_the_chart_from_the_typed_values(client, competition, series):  # noqa: F811
    from .test_time_limit import task_data

    client.force_login(competition.created_by)
    response = client.post(
        edit_url(
            competition,
            create(
                client,
                competition,
                series,
                time_limit="on",
                time_mode="duration",
                allowed_time="1:00:00",
                zero_overtime="15:00",
            ),
        ),
        task_data(
            time_limit="on",
            time_mode="duration",
            allowed_time="2:00:00",
            zero_overtime="10:00",
            **{"t0-label": "Aika"},
        )
        | {"action": "preview"},
    )
    html = response.content.decode()
    assert "2:05:00" in html and "2:10:00" in html
