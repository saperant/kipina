"""Test patrols in the task editor and on the series' test patrol page."""

from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from . import entry, trials
from .access import Perm
from .decorators import competition_view
from .models import InputDefinition, Series, Task, TrialExpectation, TrialPatrol, TrialValue


def _columns(task):
    return [(st, d) for st in task.subtasks.all() for d in st.inputs.all()]


def _cell(patrol, definition, stored, *, typed=None, error=None):
    return {
        "patrol": patrol,
        "definition": definition,
        "shown": typed if typed is not None else entry.display(definition.kind, stored),
        "error": error,
    }


def task_trials_context(task):
    """Context for the test patrol grid of one task (templates/competitions/_trials.html)."""
    series = task.series
    columns = _columns(task)
    values = {
        (v.patrol_id, v.definition_id): v.value
        for v in TrialValue.objects.filter(definition__subtask__task=task)
    }
    grid = []
    for row in trials.rows(series):
        grid.append(
            {
                "patrol": row.patrol,
                "cells": [
                    _cell(row.patrol, d, values.get((row.patrol.pk, d.pk))) for _st, d in columns
                ],
                "points": row.cells.get(task.pk),
                "expected": entry.display("piste", row.expected.get(task.pk, "")),
                "check": row.check(task.pk),
            }
        )
    return {"trial_task": task, "trial_columns": columns, "trial_grid": grid}


def _task(competition, task_pk):
    return get_object_or_404(
        Task.objects.select_related("series").prefetch_related("subtasks__inputs"),
        pk=task_pk,
        series__competition=competition,
    )


def _patrol(competition, patrol_pk):
    return get_object_or_404(
        TrialPatrol.objects.select_related("series"),
        pk=patrol_pk,
        series__competition=competition,
    )


def _scores_oob(competition, task):
    """Points and checks of every test patrol (they depend on each other)."""
    task.series.competition = competition
    context = task_trials_context(task)
    return "".join(
        render_to_string("competitions/_trial_score.html", {"row": row, "oob": True})
        for row in context["trial_grid"]
    )


@require_POST
@competition_view(Perm.EDIT_SETUP)
def save_value(request, competition, access, task_pk, patrol_pk, definition_pk):
    task = _task(competition, task_pk)
    patrol = get_object_or_404(TrialPatrol, pk=patrol_pk, series=task.series)
    definition = get_object_or_404(InputDefinition, pk=definition_pk, subtask__task=task)
    typed = request.POST.get("value", "")
    try:
        value = entry.parse(definition.kind, typed)
    except entry.InvalidValue as exc:
        cell = _cell(patrol, definition, None, typed=typed, error=str(exc))
    else:
        if value is None:
            TrialValue.objects.filter(patrol=patrol, definition=definition).delete()
        else:
            TrialValue.objects.update_or_create(
                patrol=patrol, definition=definition, defaults={"value": value}
            )
        cell = _cell(patrol, definition, value)
    html = render_to_string(
        "competitions/_trial_cell.html",
        {"cell": cell, "competition": competition, "trial_task": task, "saved": not cell["error"]},
    )
    return HttpResponse(html + _scores_oob(competition, task))


@require_POST
@competition_view(Perm.EDIT_SETUP)
def save_expected(request, competition, access, task_pk, patrol_pk):
    task = _task(competition, task_pk)
    patrol = get_object_or_404(TrialPatrol, pk=patrol_pk, series=task.series)
    typed = request.POST.get("expected", "")
    error = None
    try:
        expected = trials.parse_expected(typed)
    except entry.InvalidValue:
        error = _("Enter a number, or S, H, E or K.")
    else:
        if expected:
            TrialExpectation.objects.update_or_create(
                patrol=patrol, task=task, defaults={"points": expected}
            )
        else:
            TrialExpectation.objects.filter(patrol=patrol, task=task).delete()
        typed = entry.display("piste", expected)
    html = render_to_string(
        "competitions/_trial_expected.html",
        {
            "row": {"patrol": patrol, "expected": typed},
            "competition": competition,
            "trial_task": task,
            "error": error,
            "saved": error is None,
        },
    )
    return HttpResponse(html + _scores_oob(competition, task))


@require_POST
@competition_view(Perm.EDIT_SETUP)
def rename(request, competition, access, patrol_pk):
    patrol = _patrol(competition, patrol_pk)
    name = request.POST.get("name", "").strip()[:100]
    patrol.name = name or trials.default_name(patrol.number)
    patrol.save(update_fields=["name"])
    html = render_to_string(
        "competitions/_trial_name.html",
        {"patrol": patrol, "competition": competition, "saved": True},
        request=request,
    )
    return HttpResponse(html)


def _back(request, fallback):
    target = request.POST.get("next", "")
    if target and url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return redirect(target)
    return redirect(fallback)


@require_POST
@competition_view(Perm.EDIT_SETUP)
def add(request, competition, access, series_pk):
    series = get_object_or_404(Series, pk=series_pk, competition=competition)
    patrol = trials.add_patrol(series)
    messages.success(request, _("Test patrol %(name)s added.") % {"name": patrol.name})
    return _back(request, _series_url(competition, series))


@require_POST
@competition_view(Perm.EDIT_SETUP)
def delete(request, competition, access, patrol_pk):
    patrol = _patrol(competition, patrol_pk)
    series = patrol.series
    patrol.delete()
    messages.success(request, _("Test patrol %(name)s deleted.") % {"name": patrol.name})
    return _back(request, _series_url(competition, series))


def _series_url(competition, series):
    return reverse(
        "competitions:series_trials", kwargs={"slug": competition.slug, "series_pk": series.pk}
    )


@competition_view(Perm.EDIT_SETUP)
def series_trials(request, competition, access, series_pk):
    from .series_views import _series_context

    context = _series_context(competition, access, series_pk, "trials")
    series = context["series"]
    tasks = list(series.tasks.all())
    rows = []
    for row in trials.rows(series):
        rows.append(
            {
                "patrol": row.patrol,
                "cells": [
                    {
                        "task": task,
                        "value": row.cells.get(task.pk),
                        "expected": row.expected.get(task.pk, ""),
                        "check": row.check(task.pk),
                    }
                    for task in tasks
                ],
            }
        )
    checks = [c["check"] for r in rows for c in r["cells"] if c["check"] is not None]
    context.update(
        tasks=tasks,
        rows=rows,
        passed=sum(1 for c in checks if c),
        failed=sum(1 for c in checks if not c),
    )
    return render(request, "competitions/series_trials.html", context)
