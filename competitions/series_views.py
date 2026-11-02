from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.text import slugify
from django.utils.translation import gettext as _

from . import entry
from .access import Perm
from .decorators import competition_view
from .forms import ImportForm
from .importer import ImportError_, import_backup
from .models import InputValue, Patrol
from .results import series_results


def _series_context(competition, access, series_pk, page):
    all_series = list(competition.series.all())
    series = get_object_or_404(competition.series, pk=series_pk)
    series.competition = competition
    index = all_series.index(series)
    return {
        "competition": competition,
        "access": access,
        "series": series,
        "all_series": all_series,
        "previous_series": all_series[index - 1] if index > 0 else None,
        "next_series": all_series[index + 1] if index + 1 < len(all_series) else None,
        "page": page,
    }


@competition_view(Perm.VIEW_RESULTS)
def series_results_view(request, competition, access, series_pk):
    context = _series_context(competition, access, series_pk, "results")
    result = series_results(context["series"])
    tasks = list(context["series"].tasks.all())
    context.update(
        result=result,
        tasks=tasks,
        enterable={t.pk for t in tasks if access.can_enter_task(t)},
        inside=[row for row in result.rows if row.group == "mukana"],
        outside=[row for row in result.rows if row.group == "ulkona"],
    )
    return render(request, "competitions/series_results.html", context)


@competition_view(Perm.VIEW_RESULTS)
def series_patrols(request, competition, access, series_pk):
    context = _series_context(competition, access, series_pk, "patrols")
    context["patrols"] = context["series"].patrols.all()
    return render(request, "competitions/series_patrols.html", context)


@competition_view(Perm.VIEW_RESULTS)
def patrol_detail(request, competition, access, patrol_pk):
    """One patrol: its placement, points per task and (for judges) entered values."""
    patrol = get_object_or_404(Patrol, pk=patrol_pk, series__competition=competition)
    context = _series_context(competition, access, patrol.series_id, "patrols")
    series = context["series"]
    tasks = list(series.tasks.prefetch_related("subtasks__inputs"))
    row = next((r for r in series_results(series).rows if r.patrol.id == patrol.pk), None)
    show_inputs = access.can(Perm.ENTER_RESULTS)
    values = {}
    if show_inputs:
        values = {
            v.definition_id: v
            for v in InputValue.objects.filter(patrol=patrol, definition__subtask__task__in=tasks)
        }
    items = []
    for index, task in enumerate(tasks):
        inputs = []
        if show_inputs:
            for subtask in task.subtasks.all():
                for definition in subtask.inputs.all():
                    stored = values.get(definition.pk)
                    inputs.append(
                        {
                            "definition": definition,
                            "value": entry.display(definition.kind, stored and stored.value),
                            "mismatch": bool(stored)
                            and entry.differs(stored.value, stored.verification),
                        }
                    )
        items.append(
            {
                "task": task,
                "points": row.cells[index] if row else None,
                "inputs": inputs,
                "can_enter": access.can_enter_task(task),
            }
        )
    context.update(patrol=patrol, row=row, items=items, show_inputs=show_inputs)
    return render(request, "competitions/patrol_detail.html", context)


@competition_view(Perm.VIEW_RESULTS)
def series_tasks(request, competition, access, series_pk):
    context = _series_context(competition, access, series_pk, "tasks")
    context["tasks"] = context["series"].tasks.prefetch_related(
        "subtasks__parameters", "subtasks__inputs"
    )
    return render(request, "competitions/series_tasks.html", context)


@login_required
def import_view(request):
    if not request.user.can_create_competitions:
        raise PermissionDenied
    form = ImportForm(request.POST or None, request.FILES or None)
    problems = []
    if form.is_valid():
        upload = form.cleaned_data["file"]
        name = form.cleaned_data["name"] or upload.name.split(".")[0].replace("_", " ")
        slug = form.cleaned_data["slug"] or slugify(name)
        try:
            report = import_backup(
                upload.read(),
                name=name,
                slug=slug,
                owner=request.user,
                results_public=form.cleaned_data["results_public"],
            )
        except ImportError_ as exc:
            messages.error(request, str(exc))
            problems = exc.problems
        else:
            messages.success(
                request,
                _(
                    "Imported %(series)s series, %(patrols)s patrols, %(tasks)s tasks and "
                    "%(inputs)s results. The results were checked to match the backup."
                )
                % report.counts,
            )
            for warning in report.warnings:
                messages.warning(request, warning)
            return redirect(report.competition)
    return render(request, "competitions/import.html", {"form": form, "problems": problems})
