"""Import competitions from legacy Kipa XML backups.

1. Read the backup with :mod:`scoring.legacy_xml` (safe XML parsing).
2. Check it against Kipinä's rules (unique patrol numbers, inputs belong to
   the same series as their patrol). A patrol's input stored more than once
   keeps its first value (lowest pk, as in legacy Kipa), with a warning.
3. Create everything in one transaction, in the original creation order, so
   that ties in ordering resolve exactly as in legacy Kipa.
   Old Kipa has no checkpoints: a backup without Kipinä's checkpoints gets
   them from its series tasks (``checkpoints.from_existing_tasks``).
4. Verify: calculate the results from the backup itself and from the
   imported database rows; they must be identical, otherwise nothing is
   imported.
"""

import base64
import json
from collections import Counter
from dataclasses import dataclass, field

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from scoring import golden, legacy_xml

from . import checking, checkpoints, entry, instructions
from .cache import bump_data_version
from .models import (
    AccessCode,
    Competition,
    EntryMode,
    InputDefinition,
    InputValue,
    InstructionFile,
    JuryOverride,
    Membership,
    Parameter,
    Patrol,
    Ranking,
    Role,
    Selection,
    Series,
    SubTask,
    Task,
    TrialExpectation,
    TrialPatrol,
    TrialValue,
    limit_tasks,
)
from .results import close_gaps, scoring_model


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
        warnings.append(
            _("%(count)s inputs had more than one stored value; the first one was kept.")
            % {"count": duplicates}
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


def _read(source):
    try:
        model = legacy_xml.read(source)
    except legacy_xml.LegacyFormatError as exc:
        raise ImportError_(_("The file is not a Kipa backup: %(error)s") % {"error": exc}) from exc
    problems, warnings = check(model)
    if problems:
        raise ImportError_(_("The backup has errors and was not imported."), problems)
    return model, warnings


@transaction.atomic
def import_backup(source, *, name, slug, owner=None, results_public=False):
    """Import a legacy backup (path, bytes or file content) as a new competition."""
    model, warnings = _read(source)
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
    # the results are verified against the backup's checked flags; in
    # double-entry mode they are recomputed from the entries afterwards
    with checking.paused(competition, record=False):
        report = _load(model, competition, warnings)
        _set_entry_mode(model, competition, default=EntryMode.SINGLE)
    return report


def _set_entry_mode(model, competition, default=None):
    """The backup's data entry mode (``syottotapa`` in ``kipina.asetukset``); ``default``
    (None = keep the current one) for backups without it, e.g. old Kipa's."""
    found = model.extras.get("kipina.asetukset") or []
    mode = found[0][1].get("syottotapa") if found else None
    mode = mode if mode in EntryMode.values else default
    if mode is not None and mode != competition.entry_mode:
        competition.entry_mode = mode
        competition.save(update_fields=["entry_mode"])


@transaction.atomic
def replace_from_backup(competition, source):
    """Replace a competition's series, patrols, tasks and results with a backup.

    The competition itself (name, address, settings, members, access codes)
    stays. Access codes and judge memberships limited to tasks are linked to
    the new tasks with the same series name and task name. A code whose tasks
    can't all be found is revoked, so that it never silently allows entry for
    every task; a judge keeps only the tasks that were found (possibly none).
    The backup's data entry mode is taken if it has one.
    """
    model, warnings = _read(source)
    with checking.paused(competition, record=False):
        return _replace(model, warnings, competition)


def _replace(model, warnings, competition):
    limited = {}
    # hidden tasks too: they are in the backup and stay in the limits
    for code in AccessCode.objects.filter(competition=competition, tasks_limited=True):
        limited[code.pk] = [(t.series.name, t.name) for t in limit_tasks(code)]
    limited_judges = {
        m.pk: [(t.series.name, t.name) for t in limit_tasks(m)]
        for m in competition.memberships.filter(tasks_limited=True)
    }
    competition.series.all().delete()
    Task.all_objects.filter(checkpoint__competition=competition, series=None).delete()
    competition.checkpoints.all().delete()
    competition.selections.all().delete()
    competition.rankings.all().delete()
    competition.date_text = model.date_text or ""
    competition.place = model.place or ""
    competition.save(update_fields=["date_text", "place"])
    report = _load(model, competition, warnings)
    _set_entry_mode(model, competition)

    new_tasks = {
        (t.series.name, t.name): t
        for t in Task.all_objects.filter(series__competition=competition).select_related("series")
    }
    revoked = 0
    for code in AccessCode.objects.filter(pk__in=limited):
        found = [new_tasks.get(key) for key in limited[code.pk]]
        if all(found):
            code.tasks.set(found)
        elif code.revoked_at is None:
            code.revoked_at = timezone.now()
            code.save(update_fields=["revoked_at"])
            revoked += 1
    narrowed = 0
    for membership in Membership.objects.filter(pk__in=limited_judges):
        keys = limited_judges[membership.pk]
        found = [new_tasks[key] for key in keys if key in new_tasks]
        membership.tasks.set(found)  # stays limited even if nothing was found
        narrowed += len(found) < len(keys)
    if narrowed:
        report.warnings.append(
            _(
                "%(count)s judges limited to tasks that are not in the backup lost those "
                "tasks. Check their tasks on the Members page."
            )
            % {"count": narrowed}
        )
    if revoked:
        report.warnings.append(
            _("%(count)s access codes limited to tasks that are not in the backup were revoked.")
            % {"count": revoked}
        )
    return report


def _load(model, competition, warnings):
    """Create the backup's contents in ``competition`` and verify the results."""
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
                instructions_url=entry.web_link(t.instructions_url)[:500],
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
    ids["subtask"] = by_subtask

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

    first_values = {}
    for v in sorted(model.inputs, key=lambda v: v.id):  # legacy keeps the lowest pk
        first_values.setdefault((v.patrol_id, v.input_id), v)
    InputValue.objects.bulk_create(
        (
            InputValue(
                patrol=ids["patrol"][v.patrol_id],
                definition=ids["input"][v.input_id],
                value=v.value,
                verification=v.verification,
            )
            for v in model.inputs
            if first_values[(v.patrol_id, v.input_id)] is v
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

    _load_trials(model, competition, ids)
    _load_count_checks(model, ids)
    hidden, checkpoint_ids = _load_checkpoints(model, competition, ids)
    _load_instruction_files(model, ids, checkpoint_ids)
    _load_rankings(model, competition, ids)
    absent = _load_absent(model, ids)
    if not model.extras.get("kipina.rasti"):
        checkpoints.from_existing_tasks(competition)  # an old Kipa backup
    competition.scoring_rules = _scoring_rules(model)
    competition.save(update_fields=["scoring_rules"])
    bump_data_version(competition)
    _verify(model, competition, hidden, absent)
    return ImportReport(
        competition=competition,
        counts={
            "series": len(model.series),
            "patrols": len(patrols),
            "tasks": len(tasks),
            "inputs": len(model.inputs),
            "checkpoints": competition.checkpoints.count(),
        },
        warnings=warnings,
    )


def _load_trials(model, competition, ids):
    """Kipinä's test patrols (``kipina.*`` objects; absent in old Kipa's files)."""
    series_by_legacy = {s.legacy_id: s for s in competition.series.all()}
    trial_ids = {}
    for pk, f in model.extras.get("kipina.testivartio", []):
        series = series_by_legacy.get(_int(f.get("sarja")))
        if series is None:
            continue
        trial_ids[pk] = TrialPatrol.objects.create(
            series=series,
            number=_int(f.get("nro")) or (len(trial_ids) + 1),
            name=(f.get("nimi") or "")[:100],
        )
    TrialValue.objects.bulk_create(
        TrialValue(
            patrol=trial_ids[_int(f.get("vartio"))],
            definition=ids["input"][_int(f.get("maarite"))],
            value=f.get("arvo") or "",
        )
        for _pk, f in model.extras.get("kipina.testisyote", [])
        if _int(f.get("vartio")) in trial_ids and _int(f.get("maarite")) in ids["input"]
    )
    TrialExpectation.objects.bulk_create(
        TrialExpectation(
            patrol=trial_ids[_int(f.get("vartio"))],
            task=ids["task"][_int(f.get("tehtava"))],
            points=(f.get("pisteet") or "")[:32],
        )
        for _pk, f in model.extras.get("kipina.testiodotus", [])
        if _int(f.get("vartio")) in trial_ids and _int(f.get("tehtava")) in ids["task"]
    )


def _load_rankings(model, competition, ids):
    """Rankings and selections (``kipina.laskenta`` / ``kipina.poiminta``).
    A selection keeps only the patrols that are in its ranking."""

    def patrols(f):
        try:
            pks = json.loads(f.get("vartiot") or "[]")
        except ValueError:
            return []
        found = (ids["patrol"].get(_int(pk)) for pk in pks if isinstance(pk, int | str))
        return [p for p in found if p is not None]

    rankings = {}
    for pk, f in model.extras.get("kipina.laskenta", []):
        name = (f.get("nimi") or "").strip()[:200]
        if not name or competition.rankings.filter(name=name).exists():
            continue
        ranking = Ranking.objects.create(competition=competition, name=name)
        ranking.patrols.set(patrols(f))
        rankings[_int(pk)] = (ranking, {p.pk for p in ranking.patrols.all()})
    for _pk, f in model.extras.get("kipina.poiminta", []):
        name = (f.get("nimi") or "").strip()[:200]
        parent = f.get("laskenta")
        ranking, members = rankings.get(_int(parent), (None, None))
        if not name or (parent not in (None, "") and ranking is None):
            continue  # its ranking was not restored
        if Selection.objects.filter(competition=competition, ranking=ranking, name=name).exists():
            continue
        selection = Selection.objects.create(competition=competition, ranking=ranking, name=name)
        selection.patrols.set([p for p in patrols(f) if members is None or p.pk in members])


def _load_absent(model, ids):
    """Patrols that did not arrive (``kipina.eisaapunut``); none in old files.
    Returns the backup's ids of those patrols."""
    absent = set()
    for _pk, f in model.extras.get("kipina.eisaapunut", []):
        legacy_id = _int(f.get("vartio"))
        patrol = ids["patrol"].get(legacy_id)
        if patrol is not None:
            absent.add(legacy_id)
            patrol.absent = True
            patrol.save(update_fields=["absent"])
    return absent


def _load_count_checks(model, ids):
    """Series sub-tasks' count checks (``kipina.lukumaarat``); none in old files."""
    for _pk, f in model.extras.get("kipina.lukumaarat", []):
        subtask = ids["subtask"].get(_int(f.get("osa_tehtava")))
        if subtask is None:
            continue
        expected = _positive(f.get("odotettu"))
        if expected != subtask.expected_count:
            subtask.expected_count = expected
            SubTask.objects.filter(pk=subtask.pk).update(expected_count=expected)
        try:
            columns = json.loads(f.get("sarakkeet") or "[]")
        except ValueError:
            columns = []
        counted = [
            ids["input"][pk].pk
            for pk in (_int(c) for c in columns if isinstance(c, int | str))
            if pk in ids["input"] and ids["input"][pk].subtask_id == subtask.pk
        ]
        InputDefinition.objects.filter(
            pk__in=counted, kind__in=InputDefinition.NUMBER_KINDS
        ).update(counted=True)


def _positive(value):
    """A positive whole number from a backup, or None."""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _load_checkpoints(model, competition, ids):
    """Kipinä's checkpoints and the tasks' links to them; returns hidden task ids."""
    checkpoint_ids = {}
    for pk, f in model.extras.get("kipina.rasti", []):
        try:
            definition = json.loads(f.get("maaritys") or "{}")
        except ValueError:
            continue
        number = _int(f.get("nro")) or None
        checkpoint = checkpoints.create_checkpoint(
            competition,
            number,
            name=str(definition.get("name", ""))[:200],
            short_name=str(definition.get("short_name", ""))[:50],
            formula=str(definition.get("formula", "ss"))[:255],
            max_points=str(definition.get("max_points", ""))[:32],
            instructions_url=entry.web_link(str(definition.get("instructions_url", "")))[:500],
        )
        parts = []
        for st in definition.get("subtasks", []):
            subtask = SubTask.objects.create(
                task=checkpoint.template,
                name=str(st.get("name", ""))[:20],
                kind=str(st.get("kind", ""))[:10],
                formula=str(st.get("formula", "")),
                expected_count=_positive(st.get("expected_count")),
            )
            Parameter.objects.bulk_create(
                Parameter(subtask=subtask, name=str(n)[:100], value=str(v))
                for n, v in st.get("parameters", [])
            )
            counted = st.get("counted") or []
            inputs = InputDefinition.objects.bulk_create(
                InputDefinition(
                    subtask=subtask,
                    name=str(n)[:20],
                    kind=k if k in dict(InputDefinition.KINDS) else "piste",
                    label=str(label)[:255],
                    counted=index in counted and k in InputDefinition.NUMBER_KINDS,
                )
                for index, (n, k, label) in enumerate(st.get("inputs", []))
            )
            parts.append((subtask, inputs))
        checkpoint_ids[pk] = (checkpoint, parts)

    hidden = set()
    for _pk, f in model.extras.get("kipina.tehtavatiedot", []):
        legacy_task = _int(f.get("tehtava"))
        task = ids["task"].get(legacy_task)
        if task is None:
            continue
        task.hidden = f.get("piilotettu") == "True"
        if task.hidden:
            hidden.add(legacy_task)
        linked = checkpoint_ids.get(_int(f.get("rasti")))
        if linked is not None:
            task.checkpoint = linked[0]
            task.own_scoring = f.get("oma_arvostelu") == "True"
            if task.instructions_url == linked[0].template.instructions_url:
                task.instructions_url = ""  # written for old Kipa; empty = the checkpoint's
        task.save(update_fields=["hidden", "checkpoint", "own_scoring", "instructions_url"])
        if linked is None:
            continue
        try:
            sources = json.loads(f.get("lahteet") or "{}")
        except ValueError:
            sources = {}
        parts = linked[1]

        def source(index, parts=parts):
            try:
                subtask, inputs = parts[index[0]]
                return inputs[index[1]] if len(index) > 1 else subtask
            except (IndexError, TypeError, KeyError):
                return None

        for legacy_id, index in sources.get("subtasks", {}).items():
            obj = ids["subtask"].get(_int(legacy_id))
            if obj is not None:
                SubTask.objects.filter(pk=obj.pk).update(source=source(index))
        for legacy_id, index in sources.get("inputs", {}).items():
            obj = ids["input"].get(_int(legacy_id))
            if obj is not None:
                InputDefinition.objects.filter(pk=obj.pk).update(source=source(index))
    return hidden, checkpoint_ids


def _load_instruction_files(model, ids, checkpoint_ids):
    """Uploaded PDFs (``kipina.tehtavakasky``, base64); anything else is skipped."""
    for _pk, f in model.extras.get("kipina.tehtavakasky", []):
        task = ids["task"].get(_int(f.get("tehtava")))
        if task is None and _int(f.get("rasti")) in checkpoint_ids:
            task = checkpoint_ids[_int(f.get("rasti"))][0].template
        if task is None or InstructionFile.objects.filter(task=task).exists():
            continue
        try:
            data = base64.b64decode(f.get("pdf") or "", validate=True)
        except ValueError:
            continue
        if data.startswith(instructions.PDF_MAGIC) and len(data) <= instructions.MAX_SIZE:
            InstructionFile.objects.create(
                task=task, name=(f.get("nimi") or "")[:200], data=data, size=len(data)
            )


def _scoring_rules(model):
    """The backup's scoring rules (``kipina.asetukset``, written by Kipinä).
    A backup without them comes from old Kipa: old Kipa's rules."""
    for _pk, f in model.extras.get("kipina.asetukset", []):
        if f.get("laskentasaannot") in Competition.ScoringRules.values:
            return f["laskentasaannot"]
    return Competition.ScoringRules.LEGACY


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _verify(model, competition, hidden=frozenset(), absent=frozenset()):
    """The imported data must give exactly the results of the backup.

    Hidden tasks and patrols that did not arrive (Kipinä only) are left out
    of the backup's results too."""
    for series in model.series:
        series.patrols = [p for p in series.patrols if p.id not in absent]
        if any(t.id in hidden for t in series.tasks):
            series.tasks = [t for t in series.tasks if t.id not in hidden]
            close_gaps(series)
    expected = golden.snapshot(model)  # the backup's rows, with old Kipa's rules
    imported = scoring_model(competition)
    imported.rules = model.rules
    actual = golden.snapshot(imported)
    # Series may be renamed later, but right after import they are identical.
    differences = golden.differences(expected, actual, limit=10)
    if differences:
        raise ImportError_(
            _("The imported data does not give the same results as the backup."), differences
        )
