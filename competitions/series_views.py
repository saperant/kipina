import csv
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.http import content_disposition_header
from django.utils.text import slugify
from django.utils.translation import gettext as _

from . import entry
from .access import Perm
from .decorators import competition_view
from .forms import ImportForm
from .importer import ImportError_, import_backup
from .models import InputValue, Patrol, Task
from .results import (
    DROPPED_OUT,
    INSIDE,
    OUTSIDE,
    available_views,
    find_view,
    grouped,
    series_results,
    series_view,
)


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


def _view(request, series):
    """The results view asked for (``?view=``), if the series has it."""
    return series_view(series, request.GET.get("view"))


@competition_view(Perm.VIEW_RESULTS)
def series_results_view(request, competition, access, series_pk):
    context = _series_context(competition, access, series_pk, "results")
    view = _view(request, context["series"])
    result = series_results(context["series"], view)
    tasks = list(context["series"].tasks.all())
    context.update(
        view=view,
        views=available_views(context["series"]),
        result=result,
        tasks=tasks,
        enterable={t.pk for t in tasks if access.can_enter_task(t)},
        groups=grouped(result),
    )
    return render(request, "competitions/series_results.html", context)


@competition_view(Perm.VIEW_RESULTS)
def all_results(request, competition, access):
    """Every series' results one after another (or of one ranking or selection)."""
    view = find_view(competition, request.GET.get("view"))
    sections = []
    for series in competition.series.all():
        series.competition = competition
        if view is not None and series.pk not in view.series:
            continue  # the view's page has only the series that have it
        result = series_results(series, view)
        tasks = list(series.tasks.all())
        sections.append(
            {
                "series": series,
                "result": result,
                "tasks": tasks,
                "enterable": {t.pk for t in tasks if access.can_enter_task(t)},
                "groups": grouped(result),
            }
        )
    return render(
        request,
        "competitions/all_results.html",
        {
            "competition": competition,
            "access": access,
            "sections": sections,
            "view": view,
        },
    )


def _csv_value(value):
    """A result cell as text, numbers with a decimal comma (Finnish Excel)."""
    if value is None:
        return _("error")
    if isinstance(value, Decimal | int):
        return str(value).replace(".", ",")
    text = str(value)
    if text.endswith(" (?)"):
        return text.replace(".", ",")
    return _csv_text(text)


def _csv_text(text):
    """Text a spreadsheet must not run as a formula (patrol names come from
    registration lists): a leading = + - @ gets an apostrophe."""
    text = str(text)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


@competition_view(Perm.VIEW_RESULTS)
def series_csv(request, competition, access, series_pk):
    """The series' results as CSV for spreadsheets (layout as in old Kipa)."""
    context = _series_context(competition, access, series_pk, "results")
    series = context["series"]
    view = _view(request, series)
    result = series_results(series, view)
    tasks = list(series.tasks.all())
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    suffix = f"_{slugify(view.label) or view.key}" if view else ""
    filename = f"{competition.slug}_{slugify(series.name) or series.pk}{suffix}.csv"
    response["Content-Disposition"] = content_disposition_header(True, filename)
    response.write("\ufeff")  # BOM: Excel then reads the file as UTF-8
    writer = csv.writer(response, delimiter=";", lineterminator="\r\n")
    title = series.name + (f" – {view.label}" if view else "")
    writer.writerow([_csv_text(competition.name), "", _csv_text(title)])
    writer.writerow(["", "", date_format(timezone.localtime(), "j.n.Y H:i")])
    writer.writerow([])
    writer.writerow(["", _("Place"), _("No."), _("Patrol"), _("Total")] + [t.number for t in tasks])
    writer.writerow(["", "", "", "", ""] + [_csv_text(t.label) for t in tasks])
    writer.writerow(
        ["", "", "", _("Max points"), _csv_value(result.max_total) if result.max_total else ""]
        + [t.max_points.replace(".", ",") for t in tasks]
    )
    writer.writerow([])

    def rows(group):
        for row in result.rows:
            if row.group == group:
                writer.writerow(
                    ["!" if row.tie else "", row.placement, row.patrol.number]
                    + [_csv_text(row.patrol.name)]
                    + [_csv_value(row.total)]
                    + [_csv_value(cell) for cell in row.cells]
                )

    rows(INSIDE)
    for group, heading in (
        (OUTSIDE, _("Outside the competition")),
        (DROPPED_OUT, _("Dropped out")),
    ):
        if any(row.group == group for row in result.rows):
            writer.writerow([])
            writer.writerow(["", "", heading])
            rows(group)
    writer.writerow([])
    for line in (
        _("S = not entered or not checked"),
        _("H = disqualified"),
        _("K = dropped out"),
        _("E = not done"),
        _("! = placement decided by the tie-break tasks"),
    ):
        writer.writerow([line])
    return response


@competition_view(Perm.VIEW_RESULTS)
def series_patrols(request, competition, access, series_pk):
    context = _series_context(competition, access, series_pk, "patrols")
    patrols = list(
        Patrol.all_objects.filter(series=context["series"]).prefetch_related(
            "rankings", "selections__ranking"
        )
    )
    for patrol in patrols:
        patrol.view_labels = [r.name for r in patrol.rankings.all()] + [
            s.label for s in patrol.selections.all()
        ]
    context["patrols"] = patrols
    return render(request, "competitions/series_patrols.html", context)


@competition_view(Perm.VIEW_RESULTS)
def patrol_detail(request, competition, access, patrol_pk):
    """One patrol: its placement, points per task and (for judges) entered values."""
    patrol = get_object_or_404(Patrol.all_objects, pk=patrol_pk, series__competition=competition)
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
    context["tasks"] = (
        context["series"]
        .tasks.select_related("checkpoint")
        .prefetch_related("subtasks__parameters", "subtasks__inputs")
    )
    if access.can(Perm.EDIT_SETUP):
        context["hidden_tasks"] = Task.all_objects.filter(series=context["series"], hidden=True)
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
