"""Whether a task is checked (``Task.verified``) in double-entry mode.

With ``Competition.entry_mode`` = double, a task is checked exactly when
every value it needs has a first and a second entry and the two agree
(compared as decimals, like the mismatch highlighting: ``entry.differs``),
and no patrol's counts disagree with the task's count check
(``competitions.count_check``).
A value is needed for every input of the task and every patrol of the series
that had not dropped out by then (``expected``), as on the progress page.

``Task.verified`` stays the one stored flag that results, screens, progress
and backups read. In double-entry mode it is kept in step here: every change
to data that affects results calls ``cache.bump_data_version`` inside its
transaction (signals on saves, explicit calls after bulk changes), and that
calls :func:`resync` for the series (or the whole competition) in the same
transaction. Single-entry competitions are not touched: there the flag is set
by hand.
"""

from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from . import audit, count_check, entry
from .models import EntryMode, InputValue, Series, Task


def expected(patrol, task):
    """Is the patrol expected to have values for the task (not dropped out by then)?"""
    return patrol.dropped_out_from is None or task.number < patrol.dropped_out_from


@dataclass
class CheckCounts:
    """The values a task needs and how far their two entries are."""

    required: int = 0
    first: int = 0  # needed values with a first entry
    second: int = 0  # needed values with a second entry
    differ: int = 0  # needed values whose two entries disagree
    count_mismatches: int = 0  # patrols whose counts don't add up (count_check)

    @property
    def first_missing(self):
        return self.required - self.first

    @property
    def second_missing(self):
        return self.required - self.second

    @property
    def complete(self):
        """Both entries of every needed value, all agreeing, and the counts add up."""
        return not (
            self.first_missing or self.second_missing or self.differ or self.count_mismatches
        )


def _filled(value):
    return value is not None and value != ""


def counts(series_list):
    """CheckCounts per task pk, for the tasks in use of ``series_list``.

    The series should have ``tasks__subtasks__inputs`` and ``patrols``
    prefetched (one query each otherwise)."""
    series_list = list(series_list)
    values = {}
    for patrol_id, definition_id, value, verification in InputValue.objects.filter(
        patrol__series__in=series_list
    ).values_list("patrol_id", "definition_id", "value", "verification"):
        values[(patrol_id, definition_id)] = (value, verification)

    result = {}
    for series in series_list:
        patrols = list(series.patrols.all())
        for task in series.tasks.all():
            item = CheckCounts()
            inputs = [d.pk for st in task.subtasks.all() for d in st.inputs.all()]
            for patrol in patrols:
                if not expected(patrol, task):
                    continue
                for definition_id in inputs:
                    item.required += 1
                    value, verification = values.get((patrol.pk, definition_id), (None, None))
                    item.first += _filled(value)
                    item.second += _filled(verification)
                    if _filled(value) and entry.differs(value, verification):
                        item.differ += 1
            item.count_mismatches = count_check.count_patrols(
                task, [p for p in patrols if expected(p, task)], values
            )
            result[task.pk] = item
    return result


def task_counts(task):
    """CheckCounts of one task."""
    series = Series.objects.filter(pk=task.series_id).prefetch_related(
        "tasks__subtasks__inputs", "patrols"
    )
    return counts(series).get(task.pk, CheckCounts())


# Competitions whose resync waits until the end of a bulk change (``paused``).
_paused = ContextVar("kipina_checking_paused", default=frozenset())


@contextmanager
def paused(competition, *, record=True):
    """Resync once at the end instead of at every data change inside.

    For changes that save many rows one by one (imports, mode switch). The
    resync runs only if the block finishes without an exception."""
    token = _paused.set(_paused.get() | {competition.pk})
    try:
        yield
    finally:
        _paused.reset(token)
    if not is_paused(competition):  # not inside another pause of the same competition
        competition.refresh_from_db(fields=["entry_mode"])
        resync(competition, record=record)


def is_paused(competition):
    return competition.pk in _paused.get()


def resync(competition, series=None, *, record=True):
    """Set ``Task.verified`` of double-entry tasks from their entries.

    ``series`` limits the work to one series. Returns the tasks whose flag
    changed. Each change is recorded in the audit trail when ``record``.
    Writes with ``update()``, so no signals (and no new resync) follow."""
    if competition.entry_mode != EntryMode.DOUBLE:
        return []
    series_qs = Series.objects.filter(competition_id=competition.pk)
    if series is not None:
        series_qs = series_qs.filter(pk=series.pk)
    series_list = list(series_qs.prefetch_related("tasks__subtasks__inputs", "patrols"))
    status = counts(series_list)
    changed = defaultdict(list)
    for s in series_list:
        for task in s.tasks.all():
            want = status[task.pk].complete
            if task.verified != want:
                task.verified = want
                task.series = s
                changed[want].append(task)
    for value, tasks in changed.items():
        Task.all_objects.filter(pk__in=[t.pk for t in tasks]).update(verified=value)
    flipped = [t for tasks in changed.values() for t in tasks]
    if record and flipped:
        for task in flipped:
            audit.record_auto_checked(task)
    return flipped
