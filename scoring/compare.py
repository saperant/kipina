"""Difference report: one series under the legacy profile and under new rules.

The formulas are evaluated once per setting of R8 (exact arithmetic) and
R9 (stray commas), the only rules that change formula results
(``calculate.evaluate_cells``), and post-processed with each profile.
Each difference is attributed to the rule switches (``scoring.rules``)
that cause it on their own: the series is also calculated with legacy
rules plus one switch at a time. A difference that no
single switch explains (switches acting together) has no cause listed.
"""

from dataclasses import dataclass, field

from .calculate import calculate_series, evaluate_cells, split_out
from .rules import LEGACY, NEW


@dataclass
class CellChange:
    task: object
    legacy: object
    new: object


@dataclass
class PatrolDifference:
    patrol: object
    legacy: object  # ResultRow
    new: object  # ResultRow
    cells: list = field(default_factory=list)  # [CellChange]
    causes: list = field(default_factory=list)  # switch names, in rule order

    @property
    def total_changed(self):
        return self.legacy.total != self.new.total

    @property
    def placement_changed(self):
        return (self.legacy.group, self.legacy.placement) != (self.new.group, self.new.placement)

    @property
    def tie_changed(self):
        return self.legacy.tie != self.new.tie


@dataclass
class SeriesComparison:
    series: object
    legacy: object  # SeriesResult
    new: object  # SeriesResult
    patrols: list = field(default_factory=list)  # [PatrolDifference] in new order
    causes: dict = field(default_factory=dict)  # switch name -> patrols it changes

    @property
    def max_total_changed(self):
        return self.legacy.max_total != self.new.max_total

    @property
    def changed(self):
        return bool(self.patrols) or self.max_total_changed


def _same(a, b):
    return (a.group, a.placement, a.tie, a.total, a.cells) == (
        b.group,
        b.placement,
        b.tie,
        b.total,
        b.cells,
    ) and type(a.total) is type(b.total)


def compare_series(competition, series, new=NEW, legacy_display=None):
    """Compare ``series`` under legacy rules and ``new``.

    ``legacy_display`` turns the legacy engine result into what people see
    (default :func:`~scoring.calculate.split_out`, as the results pages show it)."""
    evaluations = {}

    def evaluated(rules):  # formulas evaluated once per R8 and R9 setting
        key = (rules.exact_arithmetic, rules.stray_comma_error)
        if key not in evaluations:
            evaluations[key] = evaluate_cells(competition, series, rules)
        return evaluations[key]

    display = legacy_display or split_out
    legacy = display(calculate_series(competition, series, LEGACY, evaluated=evaluated(LEGACY)))
    result = calculate_series(competition, series, new, evaluated=evaluated(new))
    # Single switches are compared with legacy rules ranked group by group as
    # every other profile ranks: legacy sorts the groups in one go, and its
    # quirks there would otherwise be blamed on every switch.
    base = calculate_series(competition, series, LEGACY, evaluated=evaluated(LEGACY), grouped=True)
    base_rows = {row.patrol.id: row for row in base.rows}
    legacy_rows = {row.patrol.id: row for row in legacy.rows}

    switched = {}
    for name in new.switches():
        if getattr(new, name):
            rules = LEGACY.with_only(name)
            one = calculate_series(competition, series, rules, evaluated=evaluated(rules))
            switched[name] = {row.patrol.id: row for row in one.rows}

    comparison = SeriesComparison(series=series, legacy=legacy, new=result)
    for row in result.rows:
        old = legacy_rows[row.patrol.id]
        if _same(old, row):
            continue
        difference = PatrolDifference(patrol=row.patrol, legacy=old, new=row)
        for task, before, after in zip(series.tasks, old.cells, row.cells, strict=True):
            if before != after or type(before) is not type(after):
                difference.cells.append(CellChange(task, before, after))
        difference.causes = [
            name
            for name, rows in switched.items()
            if not _same(base_rows[row.patrol.id], rows[row.patrol.id])
        ]
        for name in difference.causes:
            comparison.causes[name] = comparison.causes.get(name, 0) + 1
        comparison.patrols.append(difference)
    return comparison
