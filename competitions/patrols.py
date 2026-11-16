"""Moving a patrol to another series of the same competition.

The patrol keeps its number. Its entered values and jury decisions belong to
the old series' tasks, so they are moved to the matching tasks of the new
series: the task following the same checkpoint, or else the task with the
same name (as in formulas). Within a task, an input matches the input
copying the same checkpoint input, or else the one with the same sub-task and
input name. Values and decisions without a match are deleted (``MovePlan.lost``
counts them, so the view can ask first).

"Dropped out from" and "outside the competition from" are task numbers of the
old series; they are turned into the numbers of the matching tasks.
"""

from dataclasses import dataclass, field

from django.db import transaction

from . import audit
from .cache import bump_data_version
from .checkpoints import name_key
from .models import InputValue, JuryOverride, Task

STATUS_FIELDS = ("dropped_out_from", "outside_from")


@dataclass
class MovePlan:
    patrol: object
    target: object
    values: dict = field(default_factory=dict)  # InputValue -> InputDefinition | None
    jury: dict = field(default_factory=dict)  # JuryOverride -> Task | None
    numbers: dict = field(default_factory=dict)  # status field -> new task number
    unmapped: list = field(default_factory=list)  # status fields kept as they were

    @property
    def lost(self):
        return sum(1 for d in self.values.values() if d is None) + sum(
            1 for t in self.jury.values() if t is None
        )

    @property
    def moved(self):
        return len(self.values) + len(self.jury) - self.lost


def _tasks(series):
    return list(
        Task.all_objects.filter(series=series).prefetch_related("subtasks__inputs")  # hidden too
    )


def _task_matcher(target):
    targets = _tasks(target)
    by_checkpoint = {t.checkpoint_id: t for t in targets if t.checkpoint_id}
    by_name = {name_key(t.name): t for t in targets}

    def match(task):
        if task.checkpoint_id and task.checkpoint_id in by_checkpoint:
            return by_checkpoint[task.checkpoint_id]
        found = by_name.get(name_key(task.name))
        if found is not None and (found.checkpoint_id is None or task.checkpoint_id is None):
            return found
        return None

    return match


def _input_matcher(task):
    by_source, by_name = {}, {}
    for subtask in task.subtasks.all():
        for definition in subtask.inputs.all():
            if definition.source_id:
                by_source[definition.source_id] = definition
            by_name[(subtask.name, definition.name)] = definition

    def match(definition):
        if definition.source_id and definition.source_id in by_source:
            return by_source[definition.source_id]
        return by_name.get((definition.subtask.name, definition.name))

    return match


def plan_move(patrol, target):
    """What moving ``patrol`` to the series ``target`` would do (nothing is changed)."""
    plan = MovePlan(patrol=patrol, target=target)
    match_task = _task_matcher(target)
    matched = {}  # old task pk -> (new task, input matcher)

    def task_for(task):
        if task.pk not in matched:
            new = match_task(task)
            matched[task.pk] = (new, _input_matcher(new) if new is not None else None)
        return matched[task.pk]

    taken = set()
    values = InputValue.objects.filter(patrol=patrol).select_related("definition__subtask__task")
    for value in values.order_by("pk"):
        new_task, match_input = task_for(value.definition.subtask.task)
        definition = match_input(value.definition) if new_task is not None else None
        if definition is not None and definition.pk in taken:
            definition = None  # two old inputs on one new input: keep the first
        if definition is not None:
            taken.add(definition.pk)
        plan.values[value] = definition

    for decision in JuryOverride.objects.filter(patrol=patrol).select_related("task"):
        plan.jury[decision] = task_for(decision.task)[0]

    old_tasks = {t.number: t for t in _tasks(patrol.series) if t.number is not None}
    for name in STATUS_FIELDS:
        number = getattr(patrol, name)
        if number is None:
            continue
        old = old_tasks.get(number)
        new = task_for(old)[0] if old is not None else None
        if new is not None:
            plan.numbers[name] = new.number
        else:
            plan.unmapped.append(name)
    return plan


@transaction.atomic
def move(plan, request=None, access=None):
    """Carry out ``plan`` (from ``plan_move``) and save the patrol with its other changes."""
    patrol, old_series = plan.patrol, plan.patrol.series
    for value, definition in plan.values.items():
        if definition is None:
            value.delete()
        else:
            InputValue.objects.filter(pk=value.pk).update(definition=definition)
    for decision, task in plan.jury.items():
        if task is None:
            decision.delete()
        else:
            JuryOverride.objects.filter(pk=decision.pk).update(task=task)
    for name, number in plan.numbers.items():
        setattr(patrol, name, number)
    patrol.series = plan.target
    patrol.save()
    audit.record_move(request, access, patrol, old_series, plan.target, plan.moved, plan.lost)
    bump_data_version(patrol.series.competition)
    return patrol
