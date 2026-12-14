"""The "new rules" difference report (Uudet säännöt: erot vanhaan laskentaan).

Shows, per series, which patrols' points, placements or tie marks would
change if the series were calculated with the new rules
(``scoring.rules.NEW``) instead of old Kipa's rules, and which rule causes
each change. Results themselves are still calculated with the legacy rules;
this page only reports.
"""

from django.shortcuts import render
from django.utils.translation import gettext_lazy as _

from scoring.compare import compare_series
from scoring.rules import CODES, NEW

from .access import Perm
from .cache import cached
from .decorators import competition_view
from .results import scoring_model, split_out

#: What each rule switch of ``scoring.rules`` changes, for people.
RULES = {
    "tie_break_3_alone": _("Tie-break 3 is used even when tie-break 2 is not set."),
    "tie_break_robust": _(
        "A tie-break task without points (S, H, E, K, error) counts as the lowest score. "
        "Old Kipa then ignored all tie-breaks of the series."
    ),
    "shared_placement": _(
        "Patrols still equal after the tie-breaks share a placement (1, 1, 3), and only they "
        "are marked tied. Old Kipa numbered them 1, 2, 3 and marked every equal total."
    ),
    "over_max_capped": _(
        "Points above the task's max points count as the max points. "
        "Old Kipa left the whole task out of the total."
    ),
    "decimal_max_points": _("Max points with decimals count in the series' max total."),
    "dropout_by_number": _(
        "A patrol that dropped out gets K from the task whose number is its dropout task "
        "(differs from old Kipa only when task numbers have gaps)."
    ),
    "jury_rounded": _(
        "Jury points are rounded to 0.1, and jury markers (h, e) show as H and E; "
        "other text is an error."
    ),
    "exact_arithmetic": _(
        "Points are calculated exactly, so a score exactly halfway between tenths rounds up "
        "(0.75 → 0.8). Old Kipa's arithmetic could round it down, e.g. between the best and "
        "zero point or with a mean."
    ),
    "stray_comma_error": _(
        "A formula with a comma outside a function's brackets, usually a decimal comma "
        "(a*0,25 instead of a*0.25), is an error. Old Kipa calculated it as something else."
    ),
}


def series_comparison(series):
    """The comparison of one series (cached like results)."""
    competition = series.competition

    def compute():
        model = scoring_model(competition, [series])
        return compare_series(model, model.series[0], NEW, legacy_display=split_out)

    return cached(competition, "new-rules", series.pk, compute=compute)


@competition_view(Perm.EDIT_SETUP)
def new_rules(request, competition, access):
    sections = []
    counts = dict.fromkeys(RULES, 0)
    for series in competition.series.all():
        series.competition = competition
        comparison = series_comparison(series)
        for name, count in comparison.causes.items():
            counts[name] += count
        sections.append({"series": series, "comparison": comparison})
    rules = [
        {"code": CODES[name], "text": text, "count": counts[name]} for name, text in RULES.items()
    ]
    return render(
        request,
        "competitions/new_rules.html",
        {
            "competition": competition,
            "access": access,
            "sections": sections,
            "rules": rules,
            "codes": CODES,
            "changed": sum(1 for s in sections if s["comparison"].changed),
        },
    )
