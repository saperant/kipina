"""Test patrols (testivartiot): made-up patrols for developing task formulas.

A series' test patrols are calculated as if they were the only patrols of the
series: medians and "best of all patrols" are taken over them. Every task is
treated as checked, so the points show even before the competition. Test
patrols never affect real results, so their data doesn't bump the
competition's data version and isn't cached (the calculation is small).
"""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from django.db.models import Max

from scoring import model as sm
from scoring.calculate import calculate_series

from . import entry
from .models import TrialExpectation, TrialPatrol, TrialValue
from .results import scoring_model


def trial_model(series):
    """The engine model of ``series`` with its test patrols instead of the real ones."""
    model = scoring_model(series.competition, [series], with_inputs=False)
    model_series = model.series[0]
    patrols = list(series.trial_patrols.all())
    model_series.patrols = [sm.Patrol(id=p.pk, number=p.number, name=p.name) for p in patrols]
    model.inputs = [
        sm.InputValue(pk, patrol_id, definition_id, value)
        for pk, patrol_id, definition_id, value in TrialValue.objects.filter(patrol__series=series)
        .order_by("pk")
        .values_list("pk", "patrol_id", "definition_id", "value")
    ]
    for task in model_series.tasks:
        task.verified = True
    return model


def calculate(series):
    """{(test patrol id, task id): cell} for every test patrol and task."""
    model = trial_model(series)
    model_series = model.series[0]
    if not model_series.patrols:
        return {}
    result = calculate_series(model, model_series)
    return {
        (row.patrol.id, task.id): cell
        for row in result.rows
        for task, cell in zip(model_series.tasks, row.cells, strict=True)
    }


def parse_expected(text):
    """What the user typed as expected points → stored text ('' = none)."""
    text = (text or "").strip()
    if not text:
        return ""
    if text.upper() in ("S", "H", "E", "K"):
        return text.upper()
    value = entry.parse("piste", text)
    if value in entry.MARKERS:
        raise entry.InvalidValue(text)
    return value


def matches(expected, cell):
    """Does a calculated cell equal the expected text?"""
    if not expected:
        return None
    try:
        return Decimal(expected) == Decimal(str(cell))
    except (InvalidOperation, ValueError):
        return expected == str(cell)


@dataclass
class TrialRow:
    patrol: TrialPatrol
    cells: dict  # task id -> calculated cell
    expected: dict  # task id -> expected text

    def check(self, task_id):
        return matches(self.expected.get(task_id, ""), self.cells.get(task_id))


def rows(series):
    """One TrialRow per test patrol of the series."""
    cells = calculate(series)
    expected = {}
    for patrol_id, task_id, points in TrialExpectation.objects.filter(
        patrol__series=series
    ).values_list("patrol_id", "task_id", "points"):
        expected.setdefault(patrol_id, {})[task_id] = points
    result = []
    for patrol in series.trial_patrols.all():
        result.append(
            TrialRow(
                patrol,
                {task_id: cell for (pid, task_id), cell in cells.items() if pid == patrol.pk},
                expected.get(patrol.pk, {}),
            )
        )
    return result


def add_patrol(series, name=""):
    number = (series.trial_patrols.aggregate(m=Max("number"))["m"] or 0) + 1
    return TrialPatrol.objects.create(
        series=series, number=number, name=name or default_name(number)
    )


def default_name(number):
    from django.utils.translation import gettext as _

    return _("Patrol %(number)s") % {"number": number}
