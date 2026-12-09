"""Checkpoints (rastit) and the order of tasks in each series.

A checkpoint is defined once for the competition; its definition is a
*template* task without a series. Each series that visits the checkpoint has
an ordinary task linked to it (``Task.checkpoint``). The linked task is kept
as a copy of the template by ``sync``: the series' results, result entry and
backups keep working on series tasks exactly as before.

Copies remember what they copy (``SubTask.source``, ``InputDefinition.source``),
so changing the template updates the copies in place and entered values stay
with their inputs. A series may use its own scoring for a checkpoint
(``Task.own_scoring``): then only the name and short name follow the
checkpoint. Instructions (link or PDF) are not copied: a series task's own
override the checkpoint's (``competitions.instructions``).

The order of a series' tasks (``Task.number``) comes from ``arrange``. Tasks
with entered results are never deleted there, only hidden (``Task.hidden``);
a hidden task keeps its number (5, 7 when 6 is hidden).
"""

from collections import Counter, defaultdict

from django.db import transaction
from django.db.models import Max, Q
from django.utils.translation import gettext as _

from .models import (
    Checkpoint,
    InputDefinition,
    InputValue,
    JuryOverride,
    Parameter,
    Patrol,
    SubTask,
    Task,
)

FOLLOWED = ("name", "short_name")  # always from the checkpoint
SCORING = ("formula", "max_points")  # from the checkpoint unless own scoring


class Conflict(ValueError):
    """A change that can't be made (shown to the user as is)."""


def name_key(name):
    """Tasks are referred to in formulas by this key (as in old Kipa)."""
    return name.replace(" ", "").replace("!", "").lower()


def has_results(task):
    return (
        InputValue.objects.filter(definition__subtask__task=task).exists()
        or JuryOverride.objects.filter(task=task).exists()
    )


def tasks_with_results(tasks):
    """The pks of ``tasks`` that have entered values or jury decisions."""
    ids = [t.pk for t in tasks]
    return set(
        InputValue.objects.filter(definition__subtask__task__in=ids).values_list(
            "definition__subtask__task", flat=True
        )
    ) | set(JuryOverride.objects.filter(task__in=ids).values_list("task", flat=True))


def linked_tasks(checkpoint):
    """Series tasks linked to the checkpoint, hidden ones included."""
    return Task.all_objects.filter(checkpoint=checkpoint, series__isnull=False).select_related(
        "series"
    )


def next_number(competition):
    return (competition.checkpoints.aggregate(m=Max("number"))["m"] or 0) + 1


def create_checkpoint(competition, number=None, **fields):
    """A new checkpoint with an empty template (``fields`` set on the template)."""
    checkpoint = Checkpoint.objects.create(
        competition=competition, number=number or next_number(competition)
    )
    template = Task.all_objects.create(checkpoint=checkpoint, series=None, number=None, **fields)
    checkpoint._template = template
    return checkpoint


# --------------------------------------------------------------------------
# Keeping linked tasks as copies of the template


def _template_parts(template):
    subtasks = list(template.subtasks.prefetch_related("parameters", "inputs"))
    return [
        (st, [(p.name, p.value) for p in st.parameters.all()], list(st.inputs.all()))
        for st in subtasks
    ]


def sync(task, template=None, parts=None):
    """Make ``task`` follow its checkpoint's template again.

    Inputs are matched by ``source``, so entered values stay. Sub-tasks and
    inputs the template no longer has are deleted (with their values: count
    them first with ``values_lost``).
    """
    if template is None:
        template = task.checkpoint.template
    for name in FOLLOWED:
        setattr(task, name, getattr(template, name))
    if task.own_scoring:
        task.save()
        return task
    for name in SCORING:
        setattr(task, name, getattr(template, name))
    task.save()
    if parts is None:
        parts = _template_parts(template)
    existing = {st.source_id: st for st in task.subtasks.prefetch_related("parameters", "inputs")}
    kept = []
    for source, params, inputs in parts:
        subtask = existing.pop(source.pk, None)
        if subtask is None:
            subtask = SubTask(task=task, source=source)
        changed = (subtask.name, subtask.kind, subtask.formula, subtask.expected_count) != (
            source.name,
            source.kind,
            source.formula,
            source.expected_count,
        )
        subtask.name, subtask.kind, subtask.formula = source.name, source.kind, source.formula
        subtask.expected_count = source.expected_count
        if changed or subtask.pk is None:
            subtask.save()
        kept.append(subtask.pk)
        if [(p.name, p.value) for p in subtask.parameters.all()] != params:
            subtask.parameters.all().delete()
            Parameter.objects.bulk_create(
                [Parameter(subtask=subtask, name=n, value=v) for n, v in params]
            )
        old_inputs = {i.source_id: i for i in subtask.inputs.all()}
        keep_inputs = []
        for item in inputs:
            definition = old_inputs.get(item.pk) or InputDefinition(subtask=subtask, source=item)
            fields = ("name", "kind", "label", "counted")
            if definition.pk is None or any(
                getattr(definition, f) != getattr(item, f) for f in fields
            ):
                for f in fields:
                    setattr(definition, f, getattr(item, f))
                definition.save()
            keep_inputs.append(definition.pk)
        subtask.inputs.exclude(pk__in=keep_inputs).delete()
    task.subtasks.exclude(pk__in=kept).delete()
    return task


def sync_all(checkpoint):
    """Update every task linked to the checkpoint after the template changed."""
    template = checkpoint.template
    parts = _template_parts(template)
    for task in linked_tasks(checkpoint):
        sync(task, template, parts)


def values_lost(checkpoint, keep_inputs):
    """Entered values in linked tasks that syncing would delete.

    ``keep_inputs``: pks of the template inputs that remain."""
    return (
        InputValue.objects.filter(
            definition__subtask__task__checkpoint=checkpoint,
            definition__subtask__task__series__isnull=False,
            definition__subtask__task__own_scoring=False,
        )
        .exclude(definition__source__in=keep_inputs)
        .count()
    )


def values_lost_on_relink(task):
    """Entered values of ``task`` that following its checkpoint again would delete."""
    template = task.checkpoint.template
    keep = InputDefinition.objects.filter(subtask__task=template).values_list("pk", flat=True)
    return (
        InputValue.objects.filter(definition__subtask__task=task)
        .exclude(definition__source__in=list(keep))
        .count()
    )


def name_conflicts(checkpoint, name):
    """Series where a task other than the checkpoint's already uses ``name``."""
    key = name_key(name)
    series_ids = linked_tasks(checkpoint).values_list("series", flat=True)
    return sorted(
        {
            t.series.name
            for t in Task.objects.filter(series__in=series_ids)
            .exclude(checkpoint=checkpoint)
            .select_related("series")
            if name_key(t.name) == key
        }
    )


# --------------------------------------------------------------------------
# Comparing definitions (for making checkpoints of existing tasks)


def signature(task):
    """Everything about a task's scoring, for telling whether two are the same."""
    return (
        task.formula,
        task.max_points,
        tuple(
            (
                st.kind,
                st.formula,
                tuple((p.name, p.value) for p in st.parameters.all()),
                tuple((i.name, i.kind, i.label, i.counted) for i in st.inputs.all()),
                st.expected_count,
            )
            for st in task.subtasks.all()
        ),
    )


def _copy_definition(task, checkpoint):
    """A template made from an existing series task."""
    template = Task.all_objects.create(
        checkpoint=checkpoint,
        series=None,
        number=None,
        name=task.name,
        short_name=task.short_name,
        formula=task.formula,
        max_points=task.max_points,
        instructions_url=task.instructions_url,
    )
    for subtask in task.subtasks.all():
        copy = SubTask.objects.create(
            task=template,
            name=subtask.name,
            kind=subtask.kind,
            formula=subtask.formula,
            expected_count=subtask.expected_count,
        )
        Parameter.objects.bulk_create(
            [Parameter(subtask=copy, name=p.name, value=p.value) for p in subtask.parameters.all()]
        )
        InputDefinition.objects.bulk_create(
            [
                InputDefinition(
                    subtask=copy, name=i.name, kind=i.kind, label=i.label, counted=i.counted
                )
                for i in subtask.inputs.all()
            ]
        )
    checkpoint._template = template
    return template


def _link_in_place(task, template, own):
    """Link ``task`` to the template's checkpoint without changing its definition.

    Sub-tasks and inputs are matched by position, so that turning own
    scoring off later keeps the values where the structure is the same."""
    task.checkpoint = template.checkpoint
    task.own_scoring = own
    if task.instructions_url == template.instructions_url:
        task.instructions_url = ""  # empty = the checkpoint's
    task.save(update_fields=["checkpoint", "own_scoring", "instructions_url"])
    sources = list(template.subtasks.prefetch_related("inputs"))
    for index, subtask in enumerate(task.subtasks.all()):
        source = sources[index] if index < len(sources) else None
        SubTask.objects.filter(pk=subtask.pk).update(source=source)
        source_inputs = list(source.inputs.all()) if source else []
        for j, definition in enumerate(subtask.inputs.all()):
            InputDefinition.objects.filter(pk=definition.pk).update(
                source=source_inputs[j] if j < len(source_inputs) else None
            )


@transaction.atomic
def from_existing_tasks(competition):
    """Make checkpoints of the series tasks not linked to one yet.

    Tasks with the same name (as in formulas) in different series become one
    checkpoint, defined as most of them are; the others keep their scoring as
    their own. Returns the number of checkpoints created."""
    tasks = (
        Task.all_objects.filter(series__competition=competition, checkpoint__isnull=True)
        .select_related("series")
        .prefetch_related("subtasks__parameters", "subtasks__inputs")
        .order_by("number", "series__position", "series__pk", "pk")
    )
    groups = defaultdict(list)
    for task in tasks:
        groups[name_key(task.name)].append(task)
    number = next_number(competition)
    created = 0
    for group in groups.values():
        # the definition most series use (the first one on a tie) is the checkpoint's
        signatures = [signature(task) for task in group]
        counts = Counter(signatures)
        reference = max(signatures, key=lambda sig: counts[sig])
        first = group[signatures.index(reference)]
        checkpoint = Checkpoint.objects.create(competition=competition, number=number)
        number += 1
        created += 1
        template = _copy_definition(first, checkpoint)
        seen = set()
        for task in group:
            if task.series_id in seen:
                continue  # a duplicate name in one series: leave unlinked
            seen.add(task.series_id)
            _link_in_place(task, template, own=signature(task) != reference)
    return created


# --------------------------------------------------------------------------
# The order of tasks in a series


def add_to_series(checkpoint, series, number):
    """A new task in ``series`` following the checkpoint."""
    template = checkpoint.template
    task = Task.all_objects.create(series=series, checkpoint=checkpoint, number=number, name="")
    return sync(task, template)


def _remap(value, old_order, new_numbers, past_end):
    """A dropout number in the old order → the same task's number in the new one.

    ``old_order``: [(number, pk)] of all the series' tasks before. The patrol
    did not do the tasks from ``value`` on: that is the first such task that
    remains (``past_end`` if none)."""
    if value is None:
        return None
    for number, task_pk in old_order:
        if number is not None and number >= value and task_pk in new_numbers:
            return new_numbers[task_pk]
    return past_end


def _in_old_place(final, task, old_order):
    """Put ``task`` back after the task that preceded it before (or first)."""
    index = old_order.index(task)
    for previous in reversed(old_order[:index]):
        if previous in final:
            final.insert(final.index(previous) + 1, task)
            return
    final.insert(0, task)


@transaction.atomic
def arrange(series, items, hide=()):
    """Set the tasks of ``series`` to ``items`` in this order.

    ``items``: ``("task", pk)`` for a task of the series, hidden or not, or
    ``("checkpoint", pk)`` to add the checkpoint (a hidden task linked to it
    is taken into use there instead of making a new one). Tasks of the series
    not in ``items`` are deleted, or, if they have results (or their pk is in
    ``hide``), hidden in their place.

    Every task, hidden or not, has a number: its place in the order. A
    hidden task keeps its number, so with 5, 6, 7 and 6 hidden the series
    shows 5 and 7. Patrols' dropout and "outside from" numbers and the
    tie-break settings follow their tasks to the new numbers.

    Returns a dict of counts: added, hidden, deleted.
    """
    old_order = list(Task.all_objects.filter(series=series).order_by("number", "pk"))
    by_pk = {t.pk: t for t in old_order}
    before = {t.pk: (t.number, t.hidden) for t in old_order}
    old_numbers = [(t.number, t.pk) for t in old_order]
    visible_before = [t.pk for t in old_order if not t.hidden]
    competition = series.competition
    checkpoints = {c.pk: c for c in competition.checkpoints.all()}

    # A checkpoint added where its hidden task is: use that task, there.
    reused = {}
    for kind, pk in items:
        if kind == "checkpoint":
            hidden = next(
                (t for t in old_order if t.checkpoint_id == pk and t.hidden and t not in reused),
                None,
            )
            if hidden is not None:
                reused[hidden] = pk
    final = []  # Task or Checkpoint, in order
    for kind, pk in items:
        if kind == "task" and pk in by_pk:
            task = by_pk[pk]
            if task not in final and task not in reused:
                final.append(task)
        elif kind == "checkpoint" and pk in checkpoints:
            task = next((t for t, c in reused.items() if c == pk and t not in final), None)
            if task is not None:
                task.hidden = False
                final.append(task)
            else:
                final.append(checkpoints[pk])
        elif not (kind == "task" and pk in by_pk):
            raise Conflict(_("The task or checkpoint no longer exists. Reload the page."))

    removed = [t for t in old_order if t not in final]
    with_results = tasks_with_results(removed) | set(hide)
    counts = {"added": 0, "hidden": 0, "deleted": 0}
    for task in removed:
        if task.pk in with_results:
            if not task.hidden:
                task.hidden = True
                counts["hidden"] += 1
            _in_old_place(final, task, old_order)
        else:
            task.delete()
            counts["deleted"] += 1

    # Names must stay unique in the series (they are used in formulas).
    keys = {}
    for item in final:
        name = item.template.name if isinstance(item, Checkpoint) else item.name
        key = name_key(name)
        if key in keys:
            raise Conflict(_("The series would have two tasks named %(name)s.") % {"name": name})
        keys[key] = item

    new_numbers = {}
    shown = []
    for number, item in enumerate(final, start=1):
        if isinstance(item, Checkpoint):
            task = add_to_series(item, series, number)
            counts["added"] += 1
        else:
            task = item
            task.number = number
            if before[task.pk] != (task.number, task.hidden):
                task.save(update_fields=["number", "hidden"])
        new_numbers[task.pk] = number
        if not task.hidden:
            shown.append(task.pk)

    # Old numbers → tasks → new numbers.
    past_end = len(final) + 1
    for patrol in Patrol.objects.filter(series=series).filter(
        Q(dropped_out_from__isnull=False) | Q(outside_from__isnull=False)
    ):
        dropped = _remap(patrol.dropped_out_from, old_numbers, new_numbers, past_end)
        outside = _remap(patrol.outside_from, old_numbers, new_numbers, past_end)
        if (dropped, outside) != (patrol.dropped_out_from, patrol.outside_from):
            patrol.dropped_out_from, patrol.outside_from = dropped, outside
            patrol.save(update_fields=["dropped_out_from", "outside_from"])
    # tie-breaks are positions in the list of tasks in use (legacy)
    changed = False
    for field in ("tie_break_1", "tie_break_2", "tie_break_3"):
        value = getattr(series, field)
        if value is None:
            continue
        old_pk = visible_before[value - 1] if 0 < value <= len(visible_before) else None
        new = shown.index(old_pk) + 1 if old_pk in shown else None
        if new != value:
            setattr(series, field, new)
            changed = True
    if changed:
        series.save(update_fields=["tie_break_1", "tie_break_2", "tie_break_3"])
    return counts


def set_hidden(task, hidden):
    """Hide a task, or take it into use again, in its place (keeping its number)."""
    if hidden == task.hidden:
        return
    if not hidden:
        key = name_key(task.name)
        if any(name_key(t.name) == key for t in task.series.tasks.exclude(pk=task.pk)):
            raise Conflict(
                _("The series would have two tasks named %(name)s.") % {"name": task.name}
            )
    series = task.series
    shown = [t.pk for t in series.tasks.all()]  # before the change
    task.hidden = hidden
    task.save(update_fields=["hidden"])
    # tie-breaks are positions among the tasks in use: they follow their tasks
    now = [t.pk for t in series.tasks.all()]
    changed = False
    for field in ("tie_break_1", "tie_break_2", "tie_break_3"):
        value = getattr(series, field)
        if value is None:
            continue
        old_pk = shown[value - 1] if 0 < value <= len(shown) else None
        new = now.index(old_pk) + 1 if old_pk in now else None
        if new != value:
            setattr(series, field, new)
            changed = True
    if changed:
        series.save(update_fields=["tie_break_1", "tie_break_2", "tie_break_3"])
