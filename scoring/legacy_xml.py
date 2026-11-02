"""Read legacy Kipa XML backups into :mod:`scoring.model` objects.

The backup is Django's XML serialisation of the ``tupa`` models (see
legacy/kipa-spec/05 and 09). Legacy Kipa imported a backup by creating the
objects model by model in file order, so "creation order" (used to break ties
in ordering) is file order within each model. Missing fields take the legacy
model defaults, as Django's deserializer did.

Accepts ``.xml`` and gzip-compressed ``.xml.gz`` files, or bytes/str.
"""

import gzip
from collections import defaultdict
from pathlib import Path
from xml.etree.ElementTree import ParseError

from defusedxml import ElementTree as SafeElementTree
from defusedxml.common import DefusedXmlException

from .model import (
    Competition,
    InputDef,
    InputValue,
    JuryResult,
    Patrol,
    Series,
    SubTask,
    Task,
)


class LegacyFormatError(ValueError):
    pass


def _objects(root):
    by_model = defaultdict(list)
    # <kipina-object> holds Kipinä's additions (old Kipa skips the element).
    for obj in [*root.iter("object"), *root.iter("kipina-object")]:
        model = (obj.get("model") or "").lower()
        fields = {}
        for f in obj.findall("field"):
            if f.find("None") is not None:
                fields[f.get("name")] = None
            else:
                fields[f.get("name")] = f.text or ""
        by_model[model].append((int(obj.get("pk")), fields))
    return by_model


def _int(value):
    if value is None or value == "":
        return None
    return int(value)


def _bool(value, default=False):
    if value is None:
        return default
    return value.strip() in ("True", "true", "t", "1")


def _str(fields, name, default=""):
    value = fields.get(name, default)
    return default if value is None and default is not None else value


def read(source) -> Competition:
    if isinstance(source, str | Path) and Path(source).exists():
        path = Path(source)
        data = path.read_bytes()
        if path.suffix == ".gz":
            data = gzip.decompress(data)
    elif isinstance(source, bytes):
        data = source
    else:
        data = str(source).encode()
    try:
        # Backups are uploaded by users: refuse entity tricks (XML bombs).
        root = SafeElementTree.fromstring(data)
    except (ParseError, DefusedXmlException) as exc:
        raise LegacyFormatError(f"Not a valid XML file: {exc}") from exc

    objects = _objects(root)
    competitions = objects.get("tupa.kisa", [])
    if len(competitions) != 1:
        raise LegacyFormatError(f"Expected one competition, found {len(competitions)}")
    _, kisa = competitions[0]
    competition = Competition(
        name=_str(kisa, "nimi"), date_text=_str(kisa, "aika"), place=_str(kisa, "paikka")
    )

    series_by_id = {}
    for pk, f in objects.get("tupa.sarja", []):
        series = Series(
            id=pk,
            name=_str(f, "nimi"),
            tie_break=tuple(_int(f.get(f"tasapiste_teht{i}")) for i in (1, 2, 3)),
        )
        series_by_id[pk] = series
        competition.series.append(series)

    patrols = {}
    for pk, f in objects.get("tupa.vartio", []):
        patrol = Patrol(
            id=pk,
            number=_int(f.get("nro")),
            name=_str(f, "nimi"),
            group=_str(f, "lippukunta"),
            district=_str(f, "piiri"),
            dropped_out_from=_int(f.get("keskeyttanyt")),
            outside_from=_int(f.get("ulkopuolella")),
        )
        patrols[pk] = patrol
        _parent(series_by_id, f, "sarja", "patrol").patrols.append(patrol)

    tasks = {}
    for pk, f in objects.get("tupa.tehtava", []):
        task = Task(
            id=pk,
            name=_str(f, "nimi"),
            number=_int(f.get("jarjestysnro")),
            formula=_str(f, "kaava"),
            short_name=_str(f, "lyhenne"),
            max_points=_str(f, "maksimipisteet"),
            verified=_bool(f.get("tarkistettu")),
            instructions_url=_str(f, "rastikasky"),
        )
        tasks[pk] = task
        _parent(series_by_id, f, "sarja", "task").tasks.append(task)

    subtasks = {}
    for pk, f in objects.get("tupa.osatehtava", []):
        subtask = SubTask(
            id=pk, name=_str(f, "nimi"), type=_str(f, "tyyppi"), formula=_str(f, "kaava")
        )
        subtasks[pk] = subtask
        _parent(tasks, f, "tehtava", "sub-task").subtasks.append(subtask)

    input_defs = {}
    for pk, f in objects.get("tupa.syotemaarite", []):
        input_def = InputDef(
            id=pk, name=_str(f, "nimi"), type=_str(f, "tyyppi"), label=_str(f, "kali_vihje")
        )
        input_defs[pk] = input_def
        _parent(subtasks, f, "osa_tehtava", "input definition").inputs.append(input_def)

    for _pk, f in objects.get("tupa.parametri", []):
        _parent(subtasks, f, "osa_tehtava", "parameter").parameters.append(
            (_str(f, "nimi"), _str(f, "arvo"))
        )

    for pk, f in objects.get("tupa.syote", []):
        competition.inputs.append(
            InputValue(
                id=pk,
                patrol_id=_int(f.get("vartio")),
                input_id=_int(f.get("maarite")),
                value=f.get("arvo"),
                verification=f.get("tarkistus"),
            )
        )

    for pk, f in objects.get("tupa.tuomarineuvostulos", []):
        competition.jury_results.append(
            JuryResult(
                id=pk,
                patrol_id=_int(f.get("vartio")),
                task_id=_int(f.get("tehtava")),
                points=f.get("pisteet"),
            )
        )
    for pk, f in objects.get("tupa.testaustulos", []):
        competition.expected_results.append(
            JuryResult(
                id=pk,
                patrol_id=_int(f.get("vartio")),
                task_id=_int(f.get("tehtava")),
                points=f.get("pisteet"),
            )
        )

    competition.extras = {k: v for k, v in objects.items() if k.startswith("kipina.")}

    # Legacy orderings; Python's sort is stable, so ties keep creation order.
    for series in competition.series:
        series.patrols.sort(key=lambda p: p.number)
        series.tasks.sort(key=lambda t: t.number)
        for task in series.tasks:
            task.subtasks.sort(key=lambda s: s.name)
            for subtask in task.subtasks:
                subtask.inputs.sort(key=lambda i: i.name)
    return competition


def _parent(parents, fields, name, what):
    try:
        return parents[_int(fields.get(name))]
    except (KeyError, TypeError, ValueError):
        raise LegacyFormatError(
            f"A {what} refers to a missing {name} ({fields.get(name)!r})"
        ) from None
