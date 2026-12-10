"""Result entry: a keyboard-first grid per task, saving each cell as it changes.

* Each cell is saved on its own (htmx, on change), so several people can
  enter results at the same time without overwriting each other's work.
  If a cell changed on the server after the page was loaded, the save is
  refused and the cell shows the current value (no silent overwrites).
* Without JavaScript the grid is an ordinary form with a Save button.
* Double entry: the same grid in "second entry" mode stores verification
  values; cells whose two entries disagree are highlighted.
* Count check (``count_check``): a row whose count columns don't add up to
  the expected total gets a warning, in the entry being shown.
"""

from collections import defaultdict

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from scoring.calculate import calculate_series

from . import audit, checking, count_check, entry, instructions
from .access import Perm
from .cache import bump_data_version, cached
from .checking import expected
from .decorators import competition_view
from .models import Competition, EntryMode, InputValue, Patrol, Task
from .progress import competition_progress
from .results import scoring_model

MODES = ("value", "verification")


def _mode(request):
    mode = request.GET.get("mode") or request.POST.get("mode") or "value"
    return mode if mode in MODES else "value"


def _task(competition, task_pk, access=None):
    task = get_object_or_404(
        Task.objects.select_related("series").prefetch_related("subtasks__inputs"),
        pk=task_pk,
        series__competition=competition,
    )
    if access is not None and not access.can_enter_task(task):
        raise PermissionDenied
    return task


def _columns(task):
    return [(st, d) for st in task.subtasks.all() for d in st.inputs.all()]


def _cell(patrol, definition, row, mode, *, typed=None, error=None, conflict=False):
    stored = getattr(row, mode) if row else None
    return {
        "patrol": patrol,
        "definition": definition,
        "stored": stored or "",
        "shown": typed if typed is not None else entry.display(definition.kind, stored),
        "mismatch": bool(row) and entry.differs(row.value, row.verification),
        "error": error,
        "conflict": conflict,
    }


def _count_warnings(task, mode):
    """The count check's warning per patrol pk, for the rows that don't add up.

    Only in the entry being shown (``mode``) and for patrols expected to have
    values (not dropped out)."""
    task_rules = count_check.rules(task)
    if not task_rules:
        return {}
    values = {
        (patrol_id, definition_id): value
        for patrol_id, definition_id, value in InputValue.objects.filter(
            definition__subtask__task=task
        ).values_list("patrol_id", "definition_id", mode)
    }
    warnings = {}
    for patrol in task.series.patrols.all():
        if not expected(patrol, task):
            continue
        found = count_check.mismatches(task_rules, lambda pk, p=patrol.pk: values.get((p, pk)))
        if found:
            warnings[patrol.pk] = count_check.row_text(found, task_rules)
    return warnings


def _check_context(competition, task, mode="value", *, refresh=False, warnings=None):
    """The task's checked state for the page (``_entry_check.html``); in
    double-entry mode also what is still missing before it is checked, and
    the rows whose counts don't add up (``warnings``: ``_count_warnings``)."""
    if refresh:
        task.verified = Task.all_objects.values_list("verified", flat=True).get(pk=task.pk)
    double = competition.entry_mode == EntryMode.DOUBLE
    if warnings is None:
        warnings = _count_warnings(task, mode)
    return {
        "double_entry": double,
        "check": checking.task_counts(task) if double else None,
        "count_mismatches": len(warnings),
    }


def _score_cells(competition, task):
    """The task's points per patrol id with the entered values, as if the task
    were checked.

    The results show an unchecked task as S, but while entering the judges
    want to see the points the values give (and compare them with the paper).
    Otherwise exactly the results' calculation: the same rules, the other
    patrols' values (best result, median), H/E/K and jury points."""
    series = task.series

    def compute():
        model = scoring_model(competition, [series])
        model_series = model.series[0]
        index = next(i for i, t in enumerate(model_series.tasks) if t.id == task.pk)
        model_series.tasks[index].verified = True
        result = calculate_series(model, model_series)
        return {row.patrol.id: row.cells[index] for row in result.rows}

    return cached(competition, "entry-scores", task.pk, compute=compute)


@competition_view(Perm.ENTER_RESULTS)
def entry_index(request, competition, access):
    columns = []
    for series_progress in competition_progress(competition):
        tasks = [t for t in series_progress.tasks if access.can_enter_task(t.task)]
        if tasks or (access.member_role and access.member_tasks is None):
            columns.append({"series": series_progress.series, "tasks": tasks})
    # One column per series, its tasks in their order down the column.
    depth = max((len(c["tasks"]) for c in columns), default=0)
    rows = [[c["tasks"][i] if i < len(c["tasks"]) else None for c in columns] for i in range(depth)]
    return render(
        request,
        "competitions/entry_index.html",
        {"competition": competition, "access": access, "columns": columns, "rows": rows},
    )


@competition_view(Perm.ENTER_RESULTS)
def task_entry(request, competition, access, task_pk):
    task = _task(competition, task_pk, access)
    mode = _mode(request)
    if request.method == "POST":
        return _save_form(request, competition, access, task, mode)

    columns = _columns(task)
    warnings = _count_warnings(task, mode)
    grid = _grid(competition, task, columns, mode, warnings)
    tasks = [t for t in task.series.tasks.all() if access.can_enter_task(t)]
    index = [t.pk for t in tasks].index(task.pk)
    all_series = list(competition.series.all())
    series_index = all_series.index(task.series)

    def first_task(series):
        if not series:
            return None
        return next((t for t in series.tasks.all() if access.can_enter_task(t)), None)

    return render(
        request,
        "competitions/task_entry.html",
        {
            "competition": competition,
            "access": access,
            "task": task,
            "series": task.series,
            "instructions": instructions.link(competition, task),
            "columns": columns,
            "grid": grid,
            "mode": mode,
            "count_check": bool(count_check.rules(task)),
            # in double-entry mode the task is checked automatically
            "can_verify": access.can(Perm.EDIT_SETUP)
            and competition.entry_mode != EntryMode.DOUBLE,
            **_check_context(competition, task, mode, warnings=warnings),
            "previous_task": tasks[index - 1] if index > 0 else None,
            "next_task": tasks[index + 1] if index + 1 < len(tasks) else None,
            "previous_series_task": first_task(all_series[series_index - 1])
            if series_index > 0
            else None,
            "next_series_task": first_task(all_series[series_index + 1])
            if series_index + 1 < len(all_series)
            else None,
            "mismatches": sum(c["mismatch"] for row in grid for c in row["cells"]),
        },
    )


def _grid(competition, task, columns, mode, warnings):
    """Rows of the entry grid: the patrol, its cells, its score, whether it
    dropped out and its count check warning (``_count_warnings``)."""
    rows_by_key = {
        (v.patrol_id, v.definition_id): v
        for v in InputValue.objects.filter(definition__subtask__task=task)
    }
    scores = _score_cells(competition, task)
    return [
        {
            "patrol": patrol,
            "cells": [
                _cell(patrol, d, rows_by_key.get((patrol.pk, d.pk)), mode) for _, d in columns
            ],
            "score": scores.get(patrol.pk),
            "dropped": not expected(patrol, task),
            "counts": warnings.get(patrol.pk, ""),
        }
        for patrol in task.series.patrols.all()
    ]


@competition_view(Perm.ENTER_RESULTS)
def task_authors(request, competition, access, task_pk):
    """Both entries of every value of a task and who saved each (read only)."""
    task = _task(competition, task_pk, access)
    columns = _columns(task)
    values = {
        (v.patrol_id, v.definition_id): v
        for v in InputValue.objects.filter(definition__subtask__task=task).select_related(
            "entered_by", "entered_with_code", "verified_by", "verified_with_code"
        )
    }
    rows = []
    for patrol in task.series.patrols.all():
        cells = []
        for _subtask, definition in columns:
            row = values.get((patrol.pk, definition.pk))
            cells.append(
                {
                    "first": entry.display(definition.kind, row.value) if row else "",
                    "first_by": row.author("value") if row else "",
                    "second": entry.display(definition.kind, row.verification) if row else "",
                    "second_by": row.author("verification") if row else "",
                    "mismatch": bool(row) and entry.differs(row.value, row.verification),
                }
            )
        rows.append({"patrol": patrol, "cells": cells})
    return render(
        request,
        "competitions/task_authors.html",
        {
            "competition": competition,
            "access": access,
            "task": task,
            "series": task.series,
            "columns": columns,
            "rows": rows,
        },
    )


@competition_view(Perm.ENTER_RESULTS)
def entry_changes(request, competition, access, task_pk):
    """The grid's cells and scores if anything changed since ``since`` (polled by the grid).

    Nothing (204) while the competition's data version is the same, so that
    polling costs one query. The cells come as out-of-band swaps; the page
    keeps the cell being edited (static/js/entry_sync.js)."""
    task = _task(competition, task_pk, access)
    if request.GET.get("since") == str(competition.data_version):
        return HttpResponse(status=204)
    mode = _mode(request)
    columns = _columns(task)
    warnings = _count_warnings(task, mode)
    context = {
        "competition": competition,
        "task": task,
        "mode": mode,
        "grid": _grid(competition, task, columns, mode, warnings),
        "count_check": bool(count_check.rules(task)),
        **_check_context(competition, task, mode, refresh=True, warnings=warnings),
    }
    return HttpResponse(render_to_string("competitions/_entry_changes.html", context, request))


def _author(request, access, mode):
    """The author fields of the entry being saved (first or second)."""
    user, code = ("entered_by", "entered_with_code")
    if mode == "verification":
        user, code = ("verified_by", "verified_with_code")
    if request.user.is_authenticated:
        return {user: request.user, code: None}
    return {user: None, code: access.access_codes[0] if access.access_codes else None}


def _lock(competition):
    """Saves take the competition's row lock first (PostgreSQL), the one every
    save needs anyway for the data version: rows are then always locked in the
    same order, so a form save and a cell save can't deadlock."""
    list(Competition.objects.select_for_update().filter(pk=competition.pk).values_list("pk"))


def _apply(request, access, patrol, definition, mode, typed, original):
    """Save one cell. Returns the cell dict to show.

    Called in a transaction. The row is locked (PostgreSQL), so two people
    saving the same cell can't both pass the "original" check."""
    row = (
        InputValue.objects.select_for_update().filter(patrol=patrol, definition=definition).first()
    )
    if not expected(patrol, definition.subtask.task):
        if typed.strip().lower() == "kesk":  # e.g. the rest of a row marked kesk in one go
            return _cell(patrol, definition, row, mode), "unchanged"
        error = _("The patrol dropped out before this task.")
        return _cell(patrol, definition, row, mode, typed=typed, error=error), "error"
    current = getattr(row, mode) if row else None
    if entry.decoded(original) != entry.decoded(current):
        return _cell(patrol, definition, row, mode, conflict=True), "conflict"
    try:
        new = entry.parse(definition.kind, typed)
    except entry.InvalidValue as exc:
        return _cell(patrol, definition, row, mode, typed=typed, error=str(exc)), "error"
    if entry.decoded(new) == entry.decoded(current) and (new is None) == (current is None):
        return _cell(patrol, definition, row, mode), "unchanged"

    if row is None:
        row = InputValue(patrol=patrol, definition=definition)
    setattr(row, mode, new)
    for field, value in _author(request, access, mode).items():
        setattr(row, field, value)
    if row.pk and row.value in (None, "") and row.verification in (None, ""):
        row.delete()  # nothing left in either entry
        bump_data_version(patrol.series.competition, patrol.series)
        row = None
    elif row.value is not None or row.verification is not None:
        try:
            with transaction.atomic():  # savepoint: someone may have created the row meanwhile
                row.save()
        except IntegrityError:
            row = InputValue.objects.filter(patrol=patrol, definition=definition).first()
            return _cell(patrol, definition, row, mode, conflict=True), "conflict"
    audit.record_input(request, access, patrol, definition, mode, current, new)
    cell = _cell(patrol, definition, row, mode)
    # Points come from the first entry, so only it can mark the patrol dropped out.
    cell["dropped_out"] = (
        mode == "value" and new == "kesk" and _mark_dropped_out(patrol, definition.subtask.task)
    )
    return cell, "saved"


def _mark_dropped_out(patrol, task):
    """``kesk`` entered for ``task``: the patrol dropped out there, unless already earlier.

    Old Kipa only stored the marker; the patrol's "dropped out from task" had
    to be set separately. Imports keep that (results must match), entry doesn't.
    """
    # A conditional update: someone may have marked an earlier task meanwhile.
    changed = (
        Patrol.objects.filter(pk=patrol.pk)
        .filter(Q(dropped_out_from__isnull=True) | Q(dropped_out_from__gt=task.number))
        .update(dropped_out_from=task.number)
    )
    if changed:
        patrol.dropped_out_from = task.number
        bump_data_version(patrol.series.competition, patrol.series)
    return bool(changed)


def _dropped_out_text(patrol, task):
    return _(
        "Patrol %(patrol)s marked as dropped out from task %(number)s. To undo, edit the patrol."
    ) % {"patrol": patrol.number, "number": task.number}


def _resolve(task, patrol_pk, definition_pk):
    patrol = get_object_or_404(Patrol, pk=patrol_pk, series=task.series)
    for _subtask, definition in _columns(task):
        if definition.pk == int(definition_pk):
            return patrol, definition
    raise Http404


@require_POST
@competition_view(Perm.ENTER_RESULTS)
def save_cell(request, competition, access, task_pk, patrol_pk, definition_pk):
    """Save one cell (htmx). Returns the cell's new content and the patrol's score."""
    task = _task(competition, task_pk, access)
    mode = _mode(request)
    patrol, definition = _resolve(task, patrol_pk, definition_pk)
    key = f"{patrol.pk}-{definition.pk}"
    with transaction.atomic():
        _lock(competition)
        cell, outcome = _apply(
            request,
            access,
            patrol,
            definition,
            mode,
            request.POST.get(f"c-{key}", ""),
            request.POST.get(f"o-{key}", ""),
        )
    competition.refresh_from_db(fields=["data_version"])
    # Every patrol's: another patrol's value can change the best result or median.
    scores = sorted(_score_cells(competition, task).items())
    warnings = _count_warnings(task, mode)
    messages_by_outcome = {
        "saved": _dropped_out_text(patrol, task)
        if cell.get("dropped_out")
        else _("Saved: patrol %(patrol)s.") % {"patrol": patrol.number},
        "unchanged": "",
        "error": cell["error"] or "",
        "conflict": _(
            "Patrol %(patrol)s: someone else changed this value meanwhile. "
            "The current value is shown; enter yours again if needed."
        )
        % {"patrol": patrol.number},
    }
    html = render_to_string(
        "competitions/_entry_cell_response.html",
        {
            "cell": cell,
            "task": task,
            "competition": competition,
            "mode": mode,
            "patrol": patrol,
            "scores": scores,
            "status": messages_by_outcome[outcome],
            "outcome": outcome,
            "saved": outcome == "saved",
            "count_check": bool(count_check.rules(task)),
            "counts": warnings.get(patrol.pk, ""),
            **_check_context(competition, task, mode, refresh=True, warnings=warnings),
        },
        request=request,
    )
    return HttpResponse(html)


def _save_form(request, competition, access, task, mode):
    """Save the whole grid (fallback without JavaScript)."""
    columns = _columns(task)
    outcomes = defaultdict(int)
    errors = []
    with transaction.atomic():
        _lock(competition)
        for patrol in task.series.patrols.all():
            for _subtask, definition in columns:
                key = f"{patrol.pk}-{definition.pk}"
                if f"c-{key}" not in request.POST:
                    continue
                cell, outcome = _apply(
                    request,
                    access,
                    patrol,
                    definition,
                    mode,
                    request.POST[f"c-{key}"],
                    request.POST.get(f"o-{key}", ""),
                )
                outcomes[outcome] += 1
                if cell.get("dropped_out"):
                    messages.warning(request, _dropped_out_text(patrol, task))
                if outcome in ("error", "conflict"):
                    reason = cell["error"] or _("changed by someone else")
                    errors.append(f"{patrol.number} {definition.name}: {reason}")
    if outcomes["saved"]:
        messages.success(request, _("Saved %(count)s values.") % {"count": outcomes["saved"]})
    for error in errors:
        messages.error(request, error)
    url = request.path + (f"?mode={mode}" if mode != "value" else "")
    return redirect(url)


@require_POST
@competition_view(Perm.EDIT_SETUP)
def toggle_verified(request, competition, access, task_pk):
    if competition.entry_mode == EntryMode.DOUBLE:
        raise PermissionDenied  # double entry: checked automatically (competitions.checking)
    task = _task(competition, task_pk)
    task.verified = not task.verified
    task.save(update_fields=["verified"])
    audit.record_checked(request, access, task)
    if task.verified:
        messages.success(request, _("Task marked as checked; its results are now shown."))
    else:
        messages.success(request, _("Task marked as not checked; its results show S."))
    mode = _mode(request)
    url = request.path.rsplit("verified/", 1)[0] + (f"?mode={mode}" if mode != "value" else "")
    return redirect(url)
