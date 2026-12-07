"""The jury tool (tuomarineuvosto): points that replace a calculated task score.

As in old Kipa, any text is accepted and shown as the result, and it overrides
the markers H/E/S/K. Numbers may be typed with a comma; they are stored with
a dot so that they count in the total.
"""

from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, render
from django.template.loader import render_to_string
from django.views.decorators.http import require_POST

from . import audit, entry
from .access import Perm
from .decorators import competition_view
from .models import JuryOverride, Patrol, Task
from .results import series_results
from .series_views import _series_context


def normalise(text):
    """Jury points as stored: a number like entered values, or other text as typed.

    Text that is a number entry refuses (NaN, Infinity, 1e999) is refused
    here too (InvalidValue): kept as text it would count, or break totals."""
    text = (text or "").strip()[:64]
    try:
        value = entry.parse("piste", text)
    except entry.InvalidValue:
        if entry.looks_like_a_number(text):
            raise
        return text
    return text if value is None or value in entry.MARKERS else value


@competition_view(Perm.EDIT_SETUP)
def series_jury(request, competition, access, series_pk):
    context = _series_context(competition, access, series_pk, "jury")
    series = context["series"]
    tasks = list(series.tasks.all())
    overrides = {
        (o.patrol_id, o.task_id): o.points for o in JuryOverride.objects.filter(task__series=series)
    }
    calculated = {row.patrol.id: row for row in series_results(series).rows}
    rows = []
    for patrol in series.patrols.all():
        result = calculated.get(patrol.pk)
        rows.append(
            {
                "patrol": patrol,
                "total": result.total if result else None,
                "cells": [
                    {
                        "patrol": patrol,
                        "task": task,
                        "value": entry.display("piste", overrides.get((patrol.pk, task.pk), "")),
                        "calculated": result.cells[i] if result else None,
                    }
                    for i, task in enumerate(tasks)
                ],
            }
        )
    context.update(tasks=tasks, rows=rows, count=len(overrides))
    return render(request, "competitions/series_jury.html", context)


@require_POST
@competition_view(Perm.EDIT_SETUP)
def save_jury(request, competition, access, patrol_pk, task_pk):
    patrol = get_object_or_404(Patrol, pk=patrol_pk, series__competition=competition)
    task = get_object_or_404(Task, pk=task_pk, series=patrol.series)
    try:
        value = normalise(request.POST.get("points", ""))
    except entry.InvalidValue as error:
        cell = {"patrol": patrol, "task": task, "value": request.POST.get("points", "")[:64]}
        cell["error"] = str(error)
        return render(
            request, "competitions/_jury_cell.html", {"cell": cell, "competition": competition}
        )
    with transaction.atomic():
        existing = JuryOverride.objects.filter(patrol=patrol, task=task)
        old = existing.values_list("points", flat=True).first()
        if value:
            JuryOverride.objects.update_or_create(
                patrol=patrol, task=task, defaults={"points": value}
            )
        else:
            existing.delete()  # signalled: bumps version
        if (old or "") != value:
            audit.record_jury(request, access, patrol, task, old, value or None)
    competition.refresh_from_db(fields=["data_version"])  # the save bumped it
    patrol.series.competition = competition
    result = next((r for r in series_results(patrol.series).rows if r.patrol.id == patrol.pk), None)
    index = [t.pk for t in patrol.series.tasks.all()].index(task.pk)
    cell = {
        "patrol": patrol,
        "task": task,
        "value": entry.display("piste", value),
        "calculated": result.cells[index] if result else None,
    }
    html = render_to_string(
        "competitions/_jury_cell.html",
        {"cell": cell, "competition": competition, "saved": True},
    )
    html += render_to_string(
        "competitions/_jury_total.html",
        {"row": {"patrol": patrol, "total": result.total if result else None}, "oob": True},
    )
    return HttpResponse(html)
