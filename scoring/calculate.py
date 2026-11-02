"""Calculate the results of one series (legacy ``TulosLaskin.laskeSarja``).

This implements the *legacy profile*: the rules of old Kipa, including the
quirks listed in legacy/kipa-spec/07 (unchecked tasks show S, an over-max
score is dropped from the total, tie-break settings are task positions, …),
so that imported competitions give exactly the old results.
"""

import operator
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from .evaluator import Evaluation, compile_formula
from .legacy_formula import task_formula
from .runtime import Num, Set

TENTH = Decimal("0.1")


@dataclass
class ResultRow:
    patrol: object
    group: str  # "mukana" (in the competition) or "ulkona" (outside / dropped out)
    placement: int
    tie: bool
    total: object
    cells: list  # per task: Decimal, "S", "H", "E", "K", None, "x (?)", …


@dataclass
class SeriesResult:
    series: object
    max_total: int
    rows: list = field(default_factory=list)


class _Inputs:
    """Input values of a competition indexed for the calculation."""

    def __init__(self, competition):
        self.by_patrol_input = defaultdict(list)
        for value in competition.inputs:  # creation order
            self.by_patrol_input[(value.patrol_id, value.input_id)].append(value)
        self.jury = defaultdict(list)
        for result in competition.jury_results:
            self.jury[(result.patrol_id, result.task_id)].append(result)

    def rows(self, patrol, input_def):
        return self.by_patrol_input.get((patrol.id, input_def.id), [])

    def first_value(self, patrol, input_def):
        rows = self.rows(patrol, input_def)
        return rows[0].value if rows else None

    def task_values(self, patrol, task):
        return [
            row.value
            for subtask in task.subtasks
            for input_def in subtask.inputs
            for row in self.rows(patrol, input_def)
        ]


def participating(task, patrols, inputs):
    """Patrols that count in the task's reference sets (legacy ``mukanaOlevatVartiot``)."""
    result = []
    for patrol in patrols:
        if patrol.outside_from is not None and task.number >= patrol.outside_from:
            continue
        if patrol.dropped_out_from is not None and task.number >= patrol.dropped_out_from:
            continue
        firsts = [
            inputs.first_value(patrol, input_def)
            for subtask in task.subtasks
            for input_def in subtask.inputs
        ]
        if "h" in firsts or "e" in firsts:
            continue
        result.append(patrol)
    return result


def variable_tree(series, inputs):
    """``tree[task][subtask][input][patrol number] = value`` (legacy ``luoMuuttujat``)."""
    tasks = []
    for task in series.tasks:
        subtasks = [
            ("mukana", Set((str(p.number), 1) for p in participating(task, series.patrols, inputs)))
        ]
        for subtask in task.subtasks:
            definitions = []
            for input_def in subtask.inputs:
                values = []
                for patrol in series.patrols:
                    rows = inputs.rows(patrol, input_def)
                    if len(rows) != 1:
                        continue
                    raw = rows[0].value
                    try:
                        values.append((str(patrol.number), Num(raw)))
                    except InvalidOperation:
                        if raw != "kesk":
                            values.append((str(patrol.number), raw))
                    except TypeError:
                        pass
                definitions.append((input_def.name, Set(values)))
            subtasks.append((subtask.name, Set(definitions)))
        tasks.append((task.key, Set(subtasks)))
    return Set(tasks)


def calculate_series(competition, series):
    inputs = _Inputs(competition)
    patrols = series.patrols
    tasks = series.tasks
    evaluation = Evaluation(variable_tree(series, inputs))
    compiled = [compile_formula(task_formula(task)) for task in tasks]

    table = []
    for patrol in patrols:
        row = []
        for formula in compiled:
            value = evaluation.evaluate(formula, str(patrol.number))
            if type(value) is Decimal:
                try:
                    value = value.quantize(TENTH, rounding=ROUND_HALF_UP)
                except InvalidOperation:  # too large to round: a formula error
                    value = None
            row.append(value)
        table.append(row)

    moved = []
    for i, patrol in enumerate(patrols):
        cells = table[i]
        for t, task in enumerate(tasks):
            values = inputs.task_values(patrol, task)
            if values and all(v == "h" for v in values):
                cells[t] = "H"
            if "e" in values:
                cells[t] = "E"
        for t, task in enumerate(tasks):
            if not task.verified:
                cells[t] = "S"
        if patrol.dropped_out_from is not None or patrol.outside_from is not None:
            if patrol.dropped_out_from is not None:
                for t in range(patrol.dropped_out_from - 1, len(cells)):
                    cells[t] = "K"
            moved.append(i)
        for t, task in enumerate(tasks):
            jury = inputs.jury.get((patrol.id, task.id))
            if jury:
                try:
                    cells[t] = Decimal(jury[0].points)
                except Exception:  # noqa: BLE001 - legacy keeps the raw text
                    cells[t] = jury[0].points
        for t, task in enumerate(tasks):
            points = cells[t]
            if points and type(points) is not str and task.max_points != "":  # noqa: SIM102
                if points > float(task.max_points):
                    cells[t] = str(cells[t]) + " (?)"
        total = 0
        for cell in cells:
            if cell and type(cell) is not str:
                total += cell
        table[i] = [patrol, total, *cells]

    inside = [row for i, row in enumerate(table) if i not in moved]
    outside = [row for i, row in enumerate(table) if i in moved]

    max_total = 0
    for task in tasks:
        try:
            if int(task.max_points):
                max_total += int(task.max_points)
        except Exception:  # noqa: BLE001, S112 - legacy skips non-integers
            continue

    ties = _rank(series, inside, outside)
    result = SeriesResult(series=series, max_total=max_total)
    placement = 1
    for group, rows in (("mukana", inside), ("ulkona", outside)):
        for row in rows:
            result.rows.append(
                ResultRow(
                    patrol=row[0],
                    group=group,
                    placement=placement,
                    tie=id(row) in ties,
                    total=row[1],
                    cells=row[2:],
                )
            )
            placement += 1
    return result


def _rank(series, inside, outside):
    """Sort both lists in place (legacy rules). Returns ids of rows marked as tied."""
    t1, t2, t3 = series.tie_break
    tie1 = t1 + 1 if t1 else 0
    tie2 = t2 + 1 if t2 else 0
    tie3 = t3 + 1 if t2 else 0  # legacy bug: tie-break 3 depends on tie-break 2

    inside.sort(key=operator.itemgetter(1), reverse=True)
    outside.sort(key=operator.itemgetter(1), reverse=True)
    try:
        inside.sort(key=operator.itemgetter(1, tie1, tie2, tie3), reverse=True)
        outside.sort(key=operator.itemgetter(1, tie1, tie2, tie3), reverse=True)
    except Exception:  # noqa: BLE001, S110 - legacy silently keeps total-only order
        pass

    tied = set()
    for rows in (outside, inside):
        previous = None
        for i, row in enumerate(rows):
            tied.discard(id(row))
            if previous is not None and row[1] == previous[1]:
                tied.add(id(row))
                tied.add(id(rows[i - 1]))
            previous = row
    return tied
