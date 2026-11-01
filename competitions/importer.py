"""Import competitions from legacy Kipa XML backups.

1. Read the backup with :mod:`scoring.legacy_xml` (safe XML parsing).
2. Check it against Kipinä's rules (unique patrol numbers, one value per
   patrol and input, inputs belong to the same series as their patrol).
3. Create everything in one transaction, in the original creation order, so
   that ties in ordering resolve exactly as in legacy Kipa.
4. Verify: calculate the results from the backup itself and from the
   imported database rows; they must be identical, otherwise nothing is
   imported.
"""

from collections import Counter
from dataclasses import dataclass, field

from django.db import transaction
from django.utils.translation import gettext as _

from scoring import golden, legacy_xml

from .cache import bump_data_version
from .models import (
    Competition,
    InputDefinition,
    InputValue,
    JuryOverride,
    Membership,
    Parameter,
    Patrol,
    Role,
    Series,
    SubTask,
    Task,
)
from .results import scoring_model


class ImportError_(Exception):  # noqa: N801, N818 - avoid shadowing the builtin
    """The backup cannot be imported. The message explains why."""

    def __init__(self, message, problems=()):
        super().__init__(message)
        self.problems = list(problems)


@dataclass
class ImportReport:
    competition: Competition
    counts: dict
    warnings: list = field(default_factory=list)


def check(model):
    """Problems that prevent the import, and warnings that don't."""
    problems, warnings = [], []
    patrol_series, input_series = {}, {}
    for series in model.series:
        for number, count in Counter(p.number for p in series.patrols).items():
            if count > 1:
                problems.append(
                    _("Series %(series)s has %(count)s patrols with number %(number)s.")
                    % {"series": series.name, "count": count, "number": number}
                )
        for key, count in Counter(t.key for t in series.tasks).items():
            if count > 1:
                warnings.append(
                    _("Series %(series)s has %(count)s tasks named “%(name)s”.")
                    % {"series": series.name, "count": count, "name": key}
                )
        unchecked = [t.name for t in series.tasks if not t.verified]
        if unchecked:
            warnings.append(
                _("Series %(series)s: tasks not marked as checked show S: %(tasks)s.")
                % {"series": series.name, "tasks": ", ".join(unchecked)}
            )
        for position, setting in enumerate(series.tie_break, start=1):
            if setting and setting <= len(series.tasks):
                task = series.tasks[setting - 1]
                if task.number != setting:
                    warnings.append(
                        _(
                            "Series %(series)s: tie-break %(n)s is task position %(setting)s, "
                            "which is task number %(number)s (%(name)s)."
                        )
                        % {
                            "series": series.name,
                            "n": position,
                            "setting": setting,
                            "number": task.number,
                            "name": task.name,
                        }
                    )
        for p in series.patrols:
            patrol_series[p.id] = series.id
        for t in series.tasks:
            for st in t.subtasks:
                for i in st.inputs:
                    input_series[i.id] = series.id
    pairs = Counter((v.patrol_id, v.input_id) for v in model.inputs)
    duplicates = sum(1 for count in pairs.values() if count > 1)
    if duplicates:
        problems.append(
            _("%(count)s inputs have more than one stored value.") % {"count": duplicates}
        )
    orphans = sum(
        1
        for v in model.inputs
        if v.patrol_id not in patrol_series
        or v.input_id not in input_series
        or patrol_series[v.patrol_id] != input_series[v.input_id]
    )
    if orphans:
        problems.append(
            _("%(count)s input values belong to a missing patrol or to another series.")
            % {"count": orphans}
        )
    return problems, warnings


@transaction.atomic
def import_backup(source, *, name, slug, owner=None, results_public=False):
    """Import a legacy backup (path, bytes or file content) as a new competition."""
    try:
        model = legacy_xml.read(source)
    except legacy_xml.LegacyFormatError as exc:
        raise ImportError_(_("The file is not a Kipa backup: %(error)s") % {"error": exc}) from exc

    problems, warnings = check(model)
    if problems:
        raise ImportError_(_("The backup has errors and was not imported."), problems)

    competition = Competition.objects.create(
        name=name,
        slug=slug,
        date_text=model.date_text or "",
        place=model.place or "",
        results_public=results_public,
        created_by=owner,
    )
    if owner is not None:
        Membership.objects.create(competition=competition, user=owner, role=Role.OWNER)

    ids = {"patrol": {}, "task": {}, "input": {}}
    # Lists from the reader are in legacy order with ties in creation (file)
    # order; creating rows in that order makes the database order identical.
    series_objs = Series.objects.bulk_create(
        Series(
            competition=competition,
            name=s.name,
            position=position,
            tie_break_1=s.tie_break[0],
            tie_break_2=s.tie_break[1],
            tie_break_3=s.tie_break[2],
            legacy_id=s.id,
        )
        for position, s in enumerate(model.series)
    )
    series_by_legacy = {s.legacy_id: s for s in series_objs}

    patrols = [(p, s) for s in model.series for p in s.patrols]
    for obj, (p, _s) in zip(
        Patrol.objects.bulk_create(
            Patrol(
                series=series_by_legacy[s.id],
                number=p.number,
                name=p.name or "",
                group=p.group or "",
                district=p.district or "",
                dropped_out_from=p.dropped_out_from,
                outside_from=p.outside_from,
                legacy_id=p.id,
            )
            for p, s in patrols
        ),
        patrols,
        strict=True,
    ):
        ids["patrol"][p.id] = obj

    tasks = [(t, s) for s in model.series for t in s.tasks]
    for obj, (t, _s) in zip(
        Task.objects.bulk_create(
            Task(
                series=series_by_legacy[s.id],
                number=t.number,
                name=t.name or "",
                short_name=t.short_name or "",
                formula=t.formula or "",
                max_points=t.max_points or "",
                verified=t.verified,
                instructions_url=t.instructions_url or "",
                legacy_id=t.id,
            )
            for t, s in tasks
        ),
        tasks,
        strict=True,
    ):
        ids["task"][t.id] = obj

    subtasks = [(st, t) for s in model.series for t in s.tasks for st in t.subtasks]
    subtask_objs = SubTask.objects.bulk_create(
        SubTask(
            task=ids["task"][t.id],
            name=st.name,
            kind=st.type or "",
            formula=st.formula or "",
            legacy_id=st.id,
        )
        for st, t in subtasks
    )
    by_subtask = {st.id: obj for (st, _t), obj in zip(subtasks, subtask_objs, strict=True)}

    # Parameters have no legacy id in the model; their list order is creation order.
    Parameter.objects.bulk_create(
        Parameter(subtask=by_subtask[st.id], name=n or "", value=v or "")
        for st, _t in subtasks
        for n, v in st.parameters
    )

    definitions = [
        (i, st) for s in model.series for t in s.tasks for st in t.subtasks for i in st.inputs
    ]
    for obj, (i, _st) in zip(
        InputDefinition.objects.bulk_create(
            InputDefinition(
                subtask=by_subtask[st.id],
                name=i.name,
                kind=i.type or "piste",
                label=i.label or "",
                legacy_id=i.id,
            )
            for i, st in definitions
        ),
        definitions,
        strict=True,
    ):
        ids["input"][i.id] = obj

    InputValue.objects.bulk_create(
        (
            InputValue(
                patrol=ids["patrol"][v.patrol_id],
                definition=ids["input"][v.input_id],
                value=v.value,
                verification=v.verification,
            )
            for v in model.inputs
        ),
        batch_size=2000,
    )
    jury_skipped = 0
    seen = set()
    jury = []
    for j in model.jury_results:
        key = (j.patrol_id, j.task_id)
        if key in seen or j.patrol_id not in ids["patrol"] or j.task_id not in ids["task"]:
            jury_skipped += 1  # legacy uses the first decision only
            continue
        seen.add(key)
        jury.append(
            JuryOverride(
                patrol=ids["patrol"][j.patrol_id],
                task=ids["task"][j.task_id],
                points=j.points or "",
            )
        )
    JuryOverride.objects.bulk_create(jury)
    if jury_skipped:
        warnings.append(
            _("%(count)s duplicate or orphan jury decisions were skipped.")
            % {"count": jury_skipped}
        )

    bump_data_version(competition)
    _verify(model, competition)
    return ImportReport(
        competition=competition,
        counts={
            "series": len(model.series),
            "patrols": len(patrols),
            "tasks": len(tasks),
            "inputs": len(model.inputs),
        },
        warnings=warnings,
    )


def _verify(model, competition):
    """The imported data must give exactly the results of the backup."""
    expected = golden.snapshot(model)
    actual = golden.snapshot(scoring_model(competition))
    # Series may be renamed later, but right after import they are identical.
    differences = golden.differences(expected, actual, limit=10)
    if differences:
        raise ImportError_(
            _("The imported data does not give the same results as the backup."), differences
        )
