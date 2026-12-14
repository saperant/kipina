"""Calculate the results of one series (legacy ``TulosLaskin.laskeSarja``).

This implements the *legacy profile*: the rules of old Kipa, including the
quirks listed in legacy/kipa-spec/07 (unchecked tasks show S, an over-max
score is dropped from the total, tie-break settings are task positions, …),
so that imported competitions give exactly the old results. Other profiles
(``scoring.rules``) change the post-processing after the formulas have been
evaluated; with the default ``LEGACY`` rules the code paths are the legacy ones.
"""

import contextlib
import operator
from collections import defaultdict
from dataclasses import dataclass, field, replace
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal, InvalidOperation

from .evaluator import Compiled, Evaluation, compile_formula
from .legacy_formula import stray_commas, task_formula
from .rules import LEGACY, Rules
from .runtime import FUNCTIONS, FUNCTIONS_EXACT, Num, Set

TENTH = Decimal("0.1")
#: New rules (R8): formula results are snapped to this before rounding to a
#: tenth, so a value like 3.2499…9 (28 digits, from 13/12*3) that is really
#: 3.25 rounds up. Far below any real difference, far above 28-digit noise
#: for values below about 10^8 (28 significant digits); points are far below.
SNAP = Decimal("1e-20")
#: A task formula with a stray (decimal) comma under rule R9: an error cell.
STRAY_COMMA = Compiled("", None, "comma outside brackets")


def _points(value):
    """A cell value that counts as points: Decimal or a whole number (not bool)."""
    return type(value) is Decimal or type(value) is int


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
    rules: Rules = LEGACY
    #: (patrol id, task id) of scores lowered to the task's max points (new rules)
    capped: set = field(default_factory=set)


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


def evaluate_cells(competition, series, rules=None):
    """Evaluate every task formula for every patrol, rounded to 0.1.

    This is the expensive part. Only rules R8 (exact arithmetic) and R9
    (stray commas) change it, so the difference report evaluates once per
    their settings and post-processes with each profile.
    Returns ``(inputs, table)``; ``table[patrol][task]`` is a cell value.
    ``rules`` defaults to the competition's (``model.Competition.rules``)."""
    if rules is None:
        rules = competition.rules
    inputs = _Inputs(competition)
    functions = FUNCTIONS_EXACT if rules.exact_arithmetic else FUNCTIONS
    evaluation = Evaluation(variable_tree(series, inputs), functions)
    compiled = [
        STRAY_COMMA
        if rules.stray_comma_error and stray_commas(task)
        else compile_formula(task_formula(task))
        for task in series.tasks
    ]

    snap = rules.exact_arithmetic
    table = []
    for patrol in series.patrols:
        table.append([_cell(evaluation.evaluate(f, str(patrol.number)), snap) for f in compiled])
    return inputs, table


def _cell(value, snap=False):
    """A formula's result as a cell: a Decimal rounded to 0.1 half up, a marker or an error.

    Legacy also let other values through (a list from ``[1,2]``, a set, a
    NaN from an imported input), which then broke the total or the ranking.
    Those are formula errors (``None``) here. Whole numbers stay as they are
    (``max(t.mukana)`` gives 1, shown as legacy shows it)."""
    if type(value) is Decimal:
        if not value.is_finite():
            return None
        if snap:  # half even; a no-op for exact results. Too many digits: large, no noise
            with contextlib.suppress(InvalidOperation):
                value = value.quantize(SNAP)
        try:
            value = value.quantize(TENTH, rounding=ROUND_HALF_UP)
        except InvalidOperation:  # too large to round: a formula error
            return None
        return value.copy_abs() if value.is_zero() else value  # no "-0.0"
    if value is None or type(value) in (str, int, bool):
        return value
    return None


def calculate_series(competition, series, rules=None, *, evaluated=None, grouped=False):
    """Results of ``series`` under ``rules`` (default: the competition's
    profile, ``model.Competition.rules``, which is legacy unless set).

    ``evaluated`` is a result of :func:`evaluate_cells` to reuse.
    ``grouped`` ranks legacy rules like the other profiles do (each group on
    its own); the difference report compares single switches against it."""
    if rules is None:
        rules = competition.rules
    inputs, evaluated_table = evaluated or evaluate_cells(competition, series, rules)
    table = [list(row) for row in evaluated_table]  # post-processing changes cells
    patrols = series.patrols
    tasks = series.tasks
    capped = set()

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
                if rules.dropout_by_number:
                    for t, task in enumerate(tasks):
                        if task.number >= patrol.dropped_out_from:
                            cells[t] = "K"
                else:
                    for t in range(patrol.dropped_out_from - 1, len(cells)):
                        cells[t] = "K"
            moved.append(i)
        for t, task in enumerate(tasks):
            jury = inputs.jury.get((patrol.id, task.id))
            if jury:
                if rules.jury_rounded:
                    cells[t] = _jury_cell(jury[0].points)
                    continue
                try:
                    cells[t] = Decimal(jury[0].points)
                    if not cells[t].is_finite():  # "NaN" would break the ranking
                        raise InvalidOperation
                except Exception:  # noqa: BLE001 - legacy keeps the raw text
                    cells[t] = jury[0].points
        for t, task in enumerate(tasks):
            points = cells[t]
            if rules.over_max_capped:
                limit = _decimal(task.max_points)
                if _points(points) and limit is not None and points > limit:
                    # shown to a tenth like other points, never above the max
                    cells[t] = limit.quantize(TENTH, rounding=ROUND_FLOOR)
                    capped.add((patrol.id, task.id))
                continue
            if points and type(points) is not str and task.max_points != "":
                # Legacy compared with float(max points), so a score equal to
                # a max like 2.3 (2.2999… as a float) was "over". Compared
                # exactly here; max points that are not a number are no limit.
                limit = _decimal(task.max_points)
                if limit is not None and points > limit:
                    cells[t] = str(cells[t]) + " (?)"
        total = 0
        for cell in cells:
            if cell and type(cell) is not str:
                total += cell
        table[i] = [patrol, total, *cells]

    max_total = 0
    for task in tasks:
        if rules.decimal_max_points:
            max_total += _decimal(task.max_points) or 0
            continue
        try:
            if int(task.max_points):
                max_total += int(task.max_points)
        except Exception:  # noqa: BLE001, S112 - legacy skips non-integers
            continue

    result = SeriesResult(series=series, max_total=max_total, rules=rules, capped=capped)
    if rules.is_legacy and not grouped:
        inside = [row for i, row in enumerate(table) if i not in moved]
        outside = [row for i, row in enumerate(table) if i in moved]
        ties = _rank(series, inside, outside)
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

    groups = {"mukana": [], "ulkona": [], "keskeyttanyt": []}
    for i, row in enumerate(table):
        if i not in moved:
            groups["mukana"].append(row)
        elif row[0].dropped_out_from is not None:
            groups["keskeyttanyt"].append(row)
        else:
            groups["ulkona"].append(row)
    placement = 1
    for group, rows in groups.items():
        for row, place, tie in _rank_rows(series, rows, rules):
            result.rows.append(
                ResultRow(
                    patrol=row[0],
                    group=group,
                    placement=placement + place,
                    tie=tie,
                    total=row[1],
                    cells=row[2:],
                )
            )
        placement += len(rows)
    return result


def _decimal(text):
    """``text`` as a Decimal (decimal comma accepted), or None."""
    try:
        value = Decimal(str(text).strip().replace(",", "."))
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


_JURY_MARKERS = {"h": "H", "e": "E", "kesk": "K", "k": "K", "s": "S"}


def _jury_cell(text):
    """A jury decision as a cell (new rules): rounded points, a marker or an error."""
    marker = _JURY_MARKERS.get(str(text).strip().lower())
    if marker:
        return marker
    value = _decimal(text)
    if value is None:
        return None
    try:
        value = value.quantize(TENTH, rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return None
    return value.copy_abs() if value.is_zero() else value  # no "-0.0"


def _rank_rows(series, rows, rules):
    """Sort one group's rows (rules other than legacy).

    Yields ``(row, place in group from 0, tied)``."""
    t1, t2, t3 = series.tie_break
    if not (rules.tie_break_3_alone or t2):
        t3 = None
    settings = [t for t in (t1, t2, t3) if t]

    if rules.tie_break_robust:

        def key(row):
            values = []
            for setting in settings:
                cell = row[1 + setting] if 1 + setting < len(row) else None
                values.append((1, cell) if _points(cell) else (0, 0))
            return (row[1], *values)

        rows.sort(key=key, reverse=True)
    else:
        key = None
        indices = [t + 1 if t else 0 for t in (t1, t2, t3)]
        rows.sort(key=operator.itemgetter(1), reverse=True)
        # As legacy: a failing comparison keeps the order by total alone.
        with contextlib.suppress(Exception):
            rows.sort(key=operator.itemgetter(1, *indices), reverse=True)

    if not rules.shared_placement:
        for i, row in enumerate(rows):
            tied = any(0 <= j < len(rows) and rows[j][1] == row[1] for j in (i - 1, i + 1))
            yield row, i, tied
        return

    def same(a, b):
        if key is not None:
            return key(a) == key(b)
        return a[1] == b[1] and all(a[1 + s] == b[1 + s] for s in settings if 1 + s < len(a))

    place = 0
    for i, row in enumerate(rows):
        if i == 0 or not same(rows[i - 1], row):
            place = i
        tied = (i > 0 and same(rows[i - 1], row)) or (i + 1 < len(rows) and same(rows[i + 1], row))
        yield row, place, tied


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


INSIDE, OUTSIDE, DROPPED_OUT = "mukana", "ulkona", "keskeyttanyt"


def split_out(result):
    """Separate dropped-out patrols from those outside the competition.

    The legacy engine (like old Kipa) ranks both in one "ulkona" group after
    the others. Here the patrols that dropped out get their own group after
    the ones outside the competition; each keeps its order by points, the
    placements continue after the competing patrols, and a tie is marked
    only between patrols of the same group. Results of other profiles than
    legacy are already grouped so and are returned as they are."""
    if not result.rules.is_legacy:
        return result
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
