"""The count check of scoring sheets (Kipinä only; never affects points).

A judge's sheet often has a column per point value (0, 0.5, 1 p…) and the
judge writes how many items got each value. The sub-task's inputs for those
columns are marked as count columns (``InputDefinition.counted``) and the
sub-task gets the number of items (``SubTask.expected_count``). For every
patrol the count columns must then add up to it; otherwise the sheet was
miscounted or a value was typed into the wrong column. The 0-point column
is usually an input of its own that no formula uses: it only counts here.

A patrol's row is checked only when every count column has a value and none
is a marker (h, e, kesk): an empty row is not entered yet. A count that is
not a whole number is a mismatch too. Values are compared as decimals.
"""

from dataclasses import dataclass
from decimal import Decimal

from django.utils.formats import localize
from django.utils.translation import gettext as _

from . import entry
from .models import InputDefinition


@dataclass
class Rule:
    """One sub-task's check: its count columns (input pks) must add up to ``expected``."""

    subtask: str  # the sub-task's name
    expected: int
    inputs: list


@dataclass
class Mismatch:
    rule: Rule
    total: Decimal
    whole: bool  # every count a whole number

    def text(self, named=False):
        if not self.whole:
            message = _("Counts must be whole numbers (total %(total)s, expected %(expected)s)")
        else:
            message = _("Counts total %(total)s, expected %(expected)s")
        message %= {"total": localize(self.total.normalize()), "expected": self.rule.expected}
        return f"{self.rule.subtask}: {message}" if named else message


def rules(task):
    """The task's count checks (uses prefetched ``subtasks__inputs`` when there)."""
    result = []
    for subtask in task.subtasks.all():
        if not subtask.expected_count:
            continue
        inputs = [
            d.pk
            for d in subtask.inputs.all()
            if d.counted and d.kind in InputDefinition.NUMBER_KINDS
        ]
        if inputs:
            result.append(Rule(subtask.name, subtask.expected_count, inputs))
    return result


def check(rule, value_of):
    """The mismatch of one patrol's row, or None (agrees, or not entered yet).

    ``value_of``: input pk → the stored value (None when empty)."""
    numbers = []
    for pk in rule.inputs:
        value = entry.decoded(value_of(pk))
        if not isinstance(value, Decimal) or not value.is_finite():
            return None  # empty or a marker: nothing to check
        numbers.append(value)
    total = sum(numbers, Decimal(0))
    whole = all(n == n.to_integral_value() for n in numbers)
    if whole and total == rule.expected:
        return None
    return Mismatch(rule, total, whole)


def mismatches(task_rules, value_of):
    """Every mismatch of one patrol's row."""
    found = (check(rule, value_of) for rule in task_rules)
    return [m for m in found if m is not None]


def row_text(found, task_rules):
    """The warning shown on a patrol's row (sub-task names when there are several checks)."""
    named = len(task_rules) > 1
    return "; ".join(m.text(named) for m in found)


def count_patrols(task, patrols, values):
    """How many of ``patrols`` have a count mismatch in the task, in either entry.

    ``values``: (patrol pk, input pk) → (first entry, second entry)."""
    task_rules = rules(task)
    if not task_rules:
        return 0
    total = 0
    for patrol in patrols:
        for index in (0, 1):

            def value_of(pk, patrol=patrol, index=index):
                pair = values.get((patrol.pk, pk))
                return pair[index] if pair else None

            if mismatches(task_rules, value_of):
                total += 1
                break
    return total
