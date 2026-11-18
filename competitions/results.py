"""Results of a competition: database rows → scoring engine → cached results.

Results are always computed from the stored inputs (never stored), and
cached per series under keys that include the competition's data version
(see cache.py). Every change to competition data bumps the version
(signals.py), so a cached result is never stale.
"""

from dataclasses import replace

from django.utils.translation import gettext as _

from scoring import model as sm
from scoring.calculate import calculate_series

from . import instructions
from .cache import cached
from .models import InputValue, JuryOverride, Series, Task


def close_gaps(series):
    """Number an engine series' tasks 1..n, keeping what dropouts refer to.

    A hidden task keeps its number, so the tasks in use can have gaps (5, 7).
    The engine (like old Kipa) compares dropout numbers with task numbers in
    one place and uses them as positions in another; both agree only when
    the numbers are 1..n. A dropout from task N becomes one from the first
    task in use numbered N or more."""
    tasks = sorted(series.tasks, key=lambda t: (t.number, t.id))

    def position(value):
        if value is None:
            return None
        for index, task in enumerate(tasks, start=1):
            if task.number >= value:
                return index
        return len(tasks) + 1

    for patrol in series.patrols:
        patrol.dropped_out_from = position(patrol.dropped_out_from)
        patrol.outside_from = position(patrol.outside_from)
    for index, task in enumerate(tasks, start=1):
        task.number = index
    series.tasks = tasks


# Result views besides the series' own. A recalculated view scores only its
# patrols, as if the others didn't exist; a picked view takes its patrols'
# rows from the series' own results as they are (same points and placements).
RECALCULATED = {
    "district": lambda patrol: not patrol.outside_district,
}
PICKED = {
    "rover": {"rover": True},
}
VIEWS = (*RECALCULATED, *PICKED)


def view_label(view):
    return {"district": _("District championship"), "rover": _("Rovers")}.get(view, "")


def available_views(series):
    """The views worth showing for ``series`` (only when they differ from all patrols)."""
    flags = series.patrols.values_list("outside_district", "rover")
    views = []
    if any(outside for outside, _rover in flags):
        views.append("district")
    if any(rover for _outside, rover in flags):
        views.append("rover")
    return views


def scoring_model(competition, series_list=None, *, with_inputs=True, view=None):
    """The scoring model; with a ``view``, only the patrols taking part in it,
    calculated as if they were the only patrols of their series."""
    """Build the engine's model for the given series (default: all).

    ``with_inputs=False`` leaves out entered values and jury decisions
    (for calculating test patrols)."""
    if series_list is None:
        series_list = list(competition.series.all())
    series_ids = [s.pk for s in series_list]
    result = sm.Competition(
        name=competition.name, date_text=competition.date_text, place=competition.place
    )
    with_hidden = set(
        Task.all_objects.filter(series__in=series_ids, hidden=True).values_list("series", flat=True)
    )
    full = (
        Series.objects.filter(pk__in=series_ids)
        .prefetch_related("patrols", "tasks__subtasks__parameters", "tasks__subtasks__inputs")
        .order_by("position", "pk")
    )
    full = list(full)
    links = instructions.links(competition, [t for s in full for t in s.tasks.all()])
    for series in full:
        model_series = sm.Series(
            id=series.pk,
            name=series.name,
            tie_break=(series.tie_break_1, series.tie_break_2, series.tie_break_3),
        )
        for p in sorted(series.patrols.all(), key=lambda p: (p.number, p.pk)):
            if view is not None and not RECALCULATED[view](p):
                continue
            model_series.patrols.append(
                sm.Patrol(
                    id=p.pk,
                    number=p.number,
                    name=p.name,
                    group=p.group,
                    district=p.district,
                    dropped_out_from=p.dropped_out_from,
                    outside_from=p.outside_from,
                )
            )
        for t in sorted(series.tasks.all(), key=lambda t: (t.number, t.pk)):
            task = sm.Task(
                id=t.pk,
                name=t.name,
                number=t.number,
                formula=t.formula,
                short_name=t.short_name,
                max_points=t.max_points,
                verified=t.verified,
                instructions_url=links[t.pk],  # own, else the checkpoint's
            )
            for st in sorted(t.subtasks.all(), key=lambda s: (s.name, s.pk)):
                task.subtasks.append(
                    sm.SubTask(
                        id=st.pk,
                        name=st.name,
                        type=st.kind,
                        formula=st.formula,
                        parameters=[
                            (p.name, p.value)
                            for p in sorted(st.parameters.all(), key=lambda p: p.pk)
                        ],
                        inputs=[
                            sm.InputDef(id=i.pk, name=i.name, type=i.kind, label=i.label)
                            for i in sorted(st.inputs.all(), key=lambda i: (i.name, i.pk))
                        ],
                    )
                )
            model_series.tasks.append(task)
        if series.pk in with_hidden:
            close_gaps(model_series)
        result.series.append(model_series)
    if not with_inputs:
        return result

    for patrol_id, definition_id, value, verification, pk in (
        InputValue.objects.filter(patrol__series__in=series_ids)
        .order_by("pk")
        .values_list("patrol_id", "definition_id", "value", "verification", "pk")
    ):
        result.inputs.append(sm.InputValue(pk, patrol_id, definition_id, value, verification))
    for pk, patrol_id, task_id, points in (
        JuryOverride.objects.filter(task__series__in=series_ids)
        .order_by("pk")
        .values_list("pk", "patrol_id", "task_id", "points")
    ):
        result.jury_results.append(sm.JuryResult(pk, patrol_id, task_id, points))
    return result


def series_results(series, view=None):
    """The calculated results of one series (cached), or of one of its ``VIEWS``."""
    competition = series.competition
    if view not in VIEWS:
        view = None
    if view in PICKED:
        return pick(series_results(series), series.patrols.filter(**PICKED[view]))

    def compute():
        model = scoring_model(competition, [series], view=view)
        return split_out(calculate_series(model, model.series[0]))

    return cached(competition, "results-split", series.pk, view or "", compute=compute)


# Groups of result rows, in the order they are shown.
INSIDE, OUTSIDE, DROPPED_OUT = "mukana", "ulkona", "keskeyttanyt"
GROUPS = (INSIDE, OUTSIDE, DROPPED_OUT)


def split_out(result):
    """Separate dropped-out patrols from those outside the competition.

    The engine (like old Kipa) ranks both in one "ulkona" group after the
    others. Here the patrols that dropped out get their own group after the
    ones outside the competition; each keeps its order by points, the
    placements continue after the competing patrols, and a tie is marked
    only between patrols of the same group."""
    inside = [row for row in result.rows if row.group == INSIDE]
    rest = [row for row in result.rows if row.group != INSIDE]
    outside = [row for row in rest if row.patrol.dropped_out_from is None]
    dropped = [row for row in rest if row.patrol.dropped_out_from is not None]
    rows = list(inside)
    for group, members in ((OUTSIDE, outside), (DROPPED_OUT, dropped)):
        for i, row in enumerate(members):
            tie = any(
                0 <= j < len(members) and members[j].total == row.total for j in (i - 1, i + 1)
            )
            rows.append(replace(row, group=group, placement=len(rows) + 1, tie=tie))
    return replace(result, rows=rows)


def grouped(result):
    """The rows of ``result`` by group, for templates: ``{"mukana": [...], …}``."""
    return {group: [row for row in result.rows if row.group == group] for group in GROUPS}


def pick(result, patrols):
    """The rows of ``patrols`` from ``result`` as they are: the same points,
    placements and tie marks as in the series' own results."""
    ids = set(patrols.values_list("pk", flat=True))
    return replace(result, rows=[row for row in result.rows if row.patrol.id in ids])
