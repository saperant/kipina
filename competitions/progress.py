"""How far result entry has got, per task (for the entry index and the
results office's progress page).

A task needs one value per patrol and input. Patrols that dropped out are
not expected to have values for tasks from the one they dropped out at on.
A ``kesk`` value counts as entered. Patrols that did not arrive
(``Patrol.absent``) are not counted at all. In double-entry mode each task also
has its ``checking.CheckCounts`` (second entries missing, entries differing):
the task is checked automatically when they are complete. Patrols whose
counts don't add up (``count_check``) are counted in every mode.
"""

from collections import defaultdict
from dataclasses import dataclass

from . import checking, count_check, entry
from .checking import expected
from .models import EntryMode, InputValue, Series
from .results import series_results

__all__ = ["competition_progress", "expected"]


@dataclass
class TaskProgress:
    task: object
    entered: int = 0
    required: int = 0
    mismatches: int = 0
    count_mismatches: int = 0  # patrols whose counts don't add up (count_check)
    errors: int = 0  # patrols whose points could not be calculated
    check: checking.CheckCounts | None = None  # double-entry mode only

    @property
    def status(self):
        if self.errors:
            return "error"
        if self.task.verified:
            return "checked"
        if self.required and self.entered >= self.required:
            return "entered"
        if self.entered:
            return "partial"
        return "not-started"

    @property
    def percent(self):
        if not self.required:
            return 100 if self.task.verified else 0
        return min(100, self.entered * 100 // self.required)


@dataclass
class SeriesProgress:
    series: object
    tasks: list

    @property
    def entered(self):
        return sum(min(t.entered, t.required) for t in self.tasks)

    @property
    def required(self):
        return sum(t.required for t in self.tasks)

    @property
    def percent(self):
        return self.entered * 100 // self.required if self.required else 0

    @property
    def checked(self):
        return sum(1 for t in self.tasks if t.task.verified)


def competition_progress(competition, *, with_errors=False):
    """Progress of every task, grouped by series (in series order)."""
    series_list = list(
        Series.objects.filter(competition=competition).prefetch_related(
            "tasks__subtasks__inputs", "patrols"
        )
    )
    entered = defaultdict(int)  # (patrol id, task id) -> values entered
    mismatches = defaultdict(int)  # task id -> differing double entries
    values = {}  # (patrol id, input id) -> (value, verification)
    for patrol_id, definition_id, task_id, value, verification in InputValue.objects.filter(
        patrol__series__competition=competition, patrol__absent=False
    ).values_list(
        "patrol_id", "definition_id", "definition__subtask__task_id", "value", "verification"
    ):
        values[(patrol_id, definition_id)] = (value, verification)
        if value not in (None, ""):
            entered[(patrol_id, task_id)] += 1
        if entry.differs(value, verification):
            mismatches[task_id] += 1

    checks = checking.counts(series_list) if competition.entry_mode == EntryMode.DOUBLE else {}
    result = []
    for series in series_list:
        series.competition = competition
        patrols = list(series.patrols.all())
        tasks = list(series.tasks.all())
        errors = defaultdict(int)
        if with_errors and patrols and tasks:
            for row in series_results(series).rows:
                for task, value in zip(tasks, row.cells, strict=False):
                    if value is None:
                        errors[task.pk] += 1
        items = []
        for task in tasks:
            inputs = sum(len(st.inputs.all()) for st in task.subtasks.all())
            progress = TaskProgress(
                task,
                mismatches=mismatches[task.pk],
                errors=errors[task.pk],
                check=checks.get(task.pk),
            )
            progress.count_mismatches = count_check.count_patrols(
                task, [p for p in patrols if expected(p, task)], values
            )
            for patrol in patrols:
                done = entered[(patrol.pk, task.pk)]
                if expected(patrol, task):
                    progress.required += inputs
                    progress.entered += min(done, inputs)
            items.append(progress)
        result.append(SeriesProgress(series, items))
    return result
