"""Scoring profiles: which rules turn calculated task scores into results.

The formula language is the same in every profile. A profile decides the
post-processing after the formulas have been evaluated (jury decisions,
over-max scores, dropouts, totals, ranking) and, with R8, how exactly the
formulas' arithmetic is rounded.

* :data:`LEGACY` reproduces old Kipa exactly, quirks included. Imported
  competitions give the old results, and the golden tests check it.
* :data:`NEW` ("Uudet säännöt") fixes the quirks below. Every profile other
  than legacy also ranks patrols outside the competition and patrols that
  dropped out in separate groups, as Kipinä's results pages already show
  legacy results (``scoring.calculate.split_out``). Each one is a
  separate switch, so the difference report (``scoring.compare``) can tell
  which fix changed which patrol.
"""

from dataclasses import dataclass, fields, replace


@dataclass(frozen=True)
class Rules:
    key: str = "legacy"
    #: R1. Tie-break 3 is used even when tie-break 2 is not set
    #: (legacy ignores it without tie-break 2).
    tie_break_3_alone: bool = False
    #: R2. A tie-break task without points (S, H, E, K, error, over max)
    #: counts as the lowest score, and tie-breaks that are not set are
    #: skipped. Legacy then silently drops *all* tie-breaks of the series
    #: (the sort raises and the order by total alone is kept).
    tie_break_robust: bool = False
    #: R3. Patrols still equal after the tie-breaks share a placement (1, 1, 3)
    #: and only they are marked tied. Legacy numbers them 1, 2, 3 and marks
    #: every pair with equal totals, even when a tie-break separated them.
    shared_placement: bool = False
    #: R4. A score above the task's max points counts as the max points
    #: (marked in ``SeriesResult.capped``). Legacy shows "x (?)" and leaves
    #: the task out of the total entirely.
    over_max_capped: bool = False
    #: R5. Max points with decimals (12.5) count in the series' max total and
    #: are compared as decimals. Legacy skips them in the max total.
    decimal_max_points: bool = False
    #: R6. A patrol that dropped out gets K from the first task whose
    #: *number* is at least its dropout task, as the reference sets already
    #: do. Legacy uses the dropout number as a position, which differs when
    #: task numbers have gaps.
    dropout_by_number: bool = False
    #: R7. Jury points are rounded to 0.1 like calculated points; text that
    #: is not a number is an error cell, not counted silently as text.
    jury_rounded: bool = False
    #: R8. Exact arithmetic: ``interpoloi`` (used by every standard sub-task)
    #: multiplies before dividing, and every formula result is snapped to
    #: 1e-20 before rounding, so a score exactly halfway between tenths rounds
    #: up as it should (3/4 point → 0.8; 13/12*3 → 3.3; a mean of 2, 2 and 3
    #: as a zero point). Legacy gets 0.7499…9 → 0.7. This changes formula
    #: results, so the cells are evaluated again.
    exact_arithmetic: bool = False
    #: R9. A comma outside a call's or a list's brackets, nearly always a
    #: decimal comma (``a*0,25``), makes the task an error cell. Legacy
    #: calculates such a formula as Python reads it: ``max([0,a*0,25])``
    #: is 25. This changes formula results, so the cells are evaluated again.
    stray_comma_error: bool = False

    @classmethod
    def switches(cls):
        """Names of the rule switches, in order (R1, R2, …)."""
        return [f.name for f in fields(cls) if f.name != "key"]

    def with_only(self, name):
        """This profile with one more switch on (for attributing differences)."""
        return replace(self, key=f"{self.key}+{name}", **{name: True})

    @property
    def is_legacy(self):
        return not any(getattr(self, name) for name in self.switches())


LEGACY = Rules()
NEW = Rules(key="new", **dict.fromkeys(Rules.switches(), True))

#: Rule codes shown to people, by switch name.
CODES = {name: f"R{i}" for i, name in enumerate(Rules.switches(), start=1)}
