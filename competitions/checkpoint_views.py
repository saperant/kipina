"""Checkpoints (rastit) and the route planner (see checkpoints.py)."""

from django.contrib import messages
from django.db import transaction
from django.db.models import Prefetch
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _

from . import checkpoints
from . import task_editor as te
from .access import Perm
from .cache import bump_data_version
from .decorators import competition_view
from .models import Checkpoint, Series, Task
from .task_views import TemplateForm, _blocks_from_data, _process, _render


def _with_tasks(competition):
    """The competition's checkpoints with ``template`` and ``linked`` (series tasks)."""
    result = list(
        competition.checkpoints.prefetch_related(
            Prefetch(
                "tasks",
                # the definition shown for each checkpoint in one query per level,
                # not three queries per sub-task
                queryset=Task.all_objects.select_related("series")
                .prefetch_related("subtasks__inputs", "subtasks__parameters")
                .order_by("series__position", "series__pk"),
                to_attr="all_tasks",
            )
        )
    )
    for checkpoint in result:
        checkpoint._template = next((t for t in checkpoint.all_tasks if t.series_id is None), None)
        checkpoint.linked = [t for t in checkpoint.all_tasks if t.series_id is not None]
    return result


@competition_view(Perm.EDIT_SETUP)
def checkpoint_list(request, competition, access):
    unlinked = Task.all_objects.filter(series__competition=competition, checkpoint__isnull=True)
    return render(
        request,
        "competitions/checkpoint_list.html",
        {
            "competition": competition,
            "access": access,
            "checkpoints": _with_tasks(competition),
            "unlinked": unlinked.count(),
            "has_series": competition.series.exists(),
        },
    )


@competition_view(Perm.EDIT_SETUP)
def checkpoint_create(request, competition, access):
    checkpoint = Checkpoint(competition=competition)
    if request.method == "POST":
        return _process(request, competition, access, None, None, checkpoint)
    form = TemplateForm(initial={"formula": "ss"}, checkpoint=checkpoint)
    blocks = _blocks_from_data([te.SubTaskData()])
    return _render(request, competition, access, None, None, form, blocks, checkpoint=checkpoint)


@competition_view(Perm.EDIT_SETUP)
def checkpoint_edit(request, competition, access, checkpoint_pk):
    checkpoint = get_object_or_404(Checkpoint, pk=checkpoint_pk, competition=competition)
    template = checkpoint.template
    if request.method == "POST":
        return _process(request, competition, access, None, template, checkpoint)
    form = TemplateForm(instance=template, checkpoint=checkpoint)
    subtasks = template.subtasks.prefetch_related("parameters", "inputs")
    blocks = _blocks_from_data([te.from_subtask(st) for st in subtasks])
    for block, subtask in zip(blocks, subtasks, strict=True):
        block["errors"].extend(te.saved_comma_errors(subtask))
    return _render(
        request, competition, access, None, template, form, blocks, checkpoint=checkpoint
    )


@competition_view(Perm.EDIT_SETUP)
def checkpoint_delete(request, competition, access, checkpoint_pk):
    """Delete a checkpoint and its tasks; tasks with results stay as the series' own."""
    checkpoint = get_object_or_404(Checkpoint, pk=checkpoint_pk, competition=competition)
    linked = list(checkpoints.linked_tasks(checkpoint))
    with_results = checkpoints.tasks_with_results(linked)
    if request.method == "POST":
        name = checkpoint.template.name
        with transaction.atomic():
            for series in {t.series for t in linked}:
                series.competition = competition
                items = [
                    ("task", t.pk)
                    for t in series.tasks.all()
                    if t.checkpoint_id != checkpoint.pk or t.pk in with_results
                ]
                checkpoints.arrange(series, items)
            checkpoint.template.delete()
            checkpoint.delete()  # tasks with results are unlinked (SET_NULL)
        bump_data_version(competition)
        messages.success(request, _("Task template %(name)s deleted.") % {"name": name})
        return redirect("competitions:checkpoint_list", slug=competition.slug)
    kept = [t for t in linked if t.pk in with_results]
    if kept:
        warning = _(
            "Its tasks are removed from the series, except in these series where results "
            "have been entered: there the task stays as the series' own task: %(series)s"
        ) % {"series": ", ".join(t.series.name for t in kept)}
    else:
        warning = _("Its tasks are removed from all series.") if linked else ""
    return render(
        request,
        "competitions/setup_delete.html",
        {
            "competition": competition,
            "access": access,
            "object": checkpoint,
            "warning": warning,
            "cancel": reverse(
                "competitions:checkpoint_edit",
                kwargs={"slug": competition.slug, "checkpoint_pk": checkpoint.pk},
            ),
        },
    )


@competition_view(Perm.EDIT_SETUP)
def checkpoints_from_tasks(request, competition, access):
    if request.method == "POST":
        count = checkpoints.from_existing_tasks(competition)
        bump_data_version(competition)
        messages.success(
            request, _("Made %(count)s task templates of the series' tasks.") % {"count": count}
        )
    return redirect("competitions:checkpoint_list", slug=competition.slug)


# --------------------------------------------------------------------------
# The route planner: checkpoints × series


def _parse_items(values):
    """``["t12", "c3"]`` → ``[("task", 12), ("checkpoint", 3)]`` (bad items → None)."""
    items = []
    for value in values:
        kind = {"t": "task", "c": "checkpoint"}.get(value[:1])
        if kind is None or not value[1:].isdigit():
            return None
        items.append((kind, int(value[1:])))
    return items


def _board(competition):
    series_list = list(competition.series.order_by("position", "pk"))
    tasks = (
        Task.all_objects.filter(series__competition=competition)
        .select_related("checkpoint")
        .order_by("number", "pk")
    )
    with_results = checkpoints.tasks_with_results(tasks)
    columns = {s.pk: {"series": s, "tasks": []} for s in series_list}
    for task in tasks:  # hidden tasks too, in their place
        task.has_results = task.pk in with_results
        columns[task.series_id]["tasks"].append(task)
    palette = _with_tasks(competition)
    for checkpoint in palette:
        checkpoint.used_in = {t.series_id for t in checkpoint.linked if not t.hidden}
        checkpoint.in_series = {t.series_id for t in checkpoint.linked}  # hidden ones too
    for column in columns.values():
        # a hidden task is taken into use again with its own button, not added
        column["addable"] = [c for c in palette if column["series"].pk not in c.in_series]
    return {"palette": palette, "columns": list(columns.values())}


def _is_htmx(request):
    return request.headers.get("HX-Request") == "true"


def _board_response(request, competition, access):
    context = {"competition": competition, "access": access, **_board(competition)}
    template = "competitions/_plan_board.html" if _is_htmx(request) else "competitions/plan.html"
    return render(request, template, context)


@competition_view(Perm.EDIT_SETUP)
def plan(request, competition, access):
    """Drag checkpoints into the series' columns and tasks into order.

    A POST sets one series' tasks: ``series`` and ``item`` (in order, ``t<task
    pk>`` or ``c<checkpoint pk>``; hidden tasks are in the list in their
    place). The small buttons of each task (without JavaScript) post
    ``series``, ``task`` and ``move`` (up / down / remove / show), or
    ``series`` and ``add`` (a checkpoint pk)."""
    if request.method == "POST":
        series = get_object_or_404(Series, pk=request.POST.get("series"), competition=competition)
        series.competition = competition
        task_pk = request.POST.get("task", "")
        if request.POST.get("move") == "show" and task_pk.isdigit():
            task = get_object_or_404(Task.all_objects, pk=task_pk, series=series)
            _show_again(request, competition, task)
        else:
            _arrange(request, competition, series, _items_from_post(request.POST, series))
        if not _is_htmx(request):
            return redirect("competitions:plan", slug=competition.slug)
        # errors are shown in the board, which is redrawn as it is now
        return _board_response(request, competition, access)
    return _board_response(request, competition, access)


def _show_again(request, competition, task):
    """Take a hidden task into use again, in its place."""
    try:
        checkpoints.set_hidden(task, False)
    except checkpoints.Conflict as exc:
        messages.error(request, str(exc))
    else:
        bump_data_version(competition)


def _arrange(request, competition, series, items):
    if items is None:
        messages.error(request, _("The change could not be read. Reload the page."))
        return
    try:
        counts = checkpoints.arrange(series, items)
    except checkpoints.Conflict as exc:
        messages.error(request, str(exc))
        return
    bump_data_version(competition)
    if counts["hidden"]:
        messages.info(
            request,
            _("Tasks with results are not deleted but hidden: %(count)s hidden in %(series)s.")
            % {"count": counts["hidden"], "series": series.name},
        )


def _items_from_post(post, series):
    if "item" in post or post.get("empty") == "1":
        return _parse_items(post.getlist("item"))
    current = [
        ("task", t.pk) for t in Task.all_objects.filter(series=series).order_by("number", "pk")
    ]
    if post.get("add", "").isdigit():
        return [*current, ("checkpoint", int(post["add"]))]
    task_pk = post.get("task", "")
    if not task_pk.isdigit():
        return None
    item = ("task", int(task_pk))
    move = post.get("move")
    if item not in current:
        return None
    index = current.index(item)
    if move == "remove":
        return current[:index] + current[index + 1 :]
    if move in ("up", "down"):
        other = index - 1 if move == "up" else index + 1
        if 0 <= other < len(current):
            current[index], current[other] = current[other], current[index]
        return current
    return None
