"""Competition backups in old Kipa's XML format (legacy/kipa-spec/05).

The file is Django's XML serialisation of old Kipa's ``tupa`` models, so it
can be restored in Kipinä *and* in old Kipa. Kipinä-only data (test patrols,
checkpoints, links of tasks to checkpoints, hidden tasks, count checks,
patrols that did not arrive) is added as
``<kipina-object model="kipina.…">`` elements (also the competition's
settings that old Kipa lacks, ``kipina.asetukset``): Django's XML deserializer
(old Kipa's importer) reads only ``<object>`` elements and would reject
unknown model names, but skips other elements. Hidden tasks are written as
normal tasks, so old Kipa shows them; so are patrols that did not arrive.

Objects are written in the order the reader needs for identical results:
series in their order, everything else by primary key (= creation order),
which breaks ties in the legacy orderings the same way.
"""

import base64
import json
import re
from xml.sax.saxutils import XMLGenerator

from django.db.models import Q

from .models import (
    Checkpoint,
    InputDefinition,
    InputValue,
    InstructionFile,
    JuryOverride,
    Parameter,
    Patrol,
    SubTask,
    Task,
    TrialExpectation,
    TrialPatrol,
    TrialValue,
)

#: Characters XML 1.0 can't contain at all (control characters other than
#: tab and newlines). A name typed with one would make the whole backup
#: unreadable, so they are left out.
_NOT_XML = re.compile("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


class _Writer:
    def __init__(self, stream):
        self.xml = XMLGenerator(stream, encoding="utf-8")
        self.xml.startDocument()
        self.stream = stream

    def text(self, text):
        self.xml.characters(_NOT_XML.sub("", text))

    def start(self, name, attrs=None):
        self.xml.startElement(name, attrs or {})

    def end(self, name):
        self.xml.endElement(name)

    def object(self, model, pk, fields, element="object"):
        self.text("\n  ")
        self.start(element, {"model": model, "pk": str(pk)})
        for name, kind, value in fields:
            self.text("\n    ")
            if kind.startswith("FK:"):
                attrs = {"name": name, "rel": "ManyToOneRel", "to": kind[3:]}
            else:
                attrs = {"name": name, "type": kind}
            self.start("field", attrs)
            if value is None:
                self.start("None")
                self.end("None")
            elif isinstance(value, bool):
                self.text("True" if value else "False")
            else:
                self.text(str(value))
            self.end("field")
        self.text("\n  ")
        self.end(element)


def _int_or_none(value):
    return None if value is None else int(value)


def template_json(template):
    """A checkpoint's definition (its template task) as JSON."""
    subtasks = []
    for st in template.subtasks.order_by("name", "pk").prefetch_related("parameters", "inputs"):
        subtasks.append(
            {
                "name": st.name,
                "kind": st.kind,
                "formula": st.formula,
                "parameters": [[p.name, p.value] for p in st.parameters.order_by("pk")],
                "inputs": [[i.name, i.kind, i.label] for i in st.inputs.order_by("name", "pk")],
                # the count check (count_check): the total and the count columns' indexes
                "expected_count": st.expected_count,
                "counted": [
                    index for index, i in enumerate(st.inputs.order_by("name", "pk")) if i.counted
                ],
            }
        )
    return json.dumps(
        {
            "name": template.name,
            "short_name": template.short_name,
            "formula": template.formula,
            "max_points": template.max_points,
            "instructions_url": template.instructions_url,
            "subtasks": subtasks,
        },
        ensure_ascii=False,
    )


def _sources(task, subtask_index, input_index):
    """Which template sub-task and input each of the task's copies follows."""
    subtasks, inputs = {}, {}
    for st in task.subtasks.all():
        if st.source_id in subtask_index:
            subtasks[str(st.pk)] = subtask_index[st.source_id]
        for i in st.inputs.all():
            if i.source_id in input_index:
                inputs[str(i.pk)] = input_index[i.source_id]
    return json.dumps({"subtasks": subtasks, "inputs": inputs})


def _write_checkpoints(w, competition, series_ids):
    """Checkpoints and the series tasks' links to them (and hidden tasks)."""
    # template sub-task pk → [index], input pk → [sub-task index, input index]
    subtask_index, input_index = {}, {}
    for checkpoint in Checkpoint.objects.filter(competition=competition).order_by("pk"):
        template = checkpoint.template
        for s_index, st in enumerate(template.subtasks.order_by("name", "pk")):
            subtask_index[st.pk] = [s_index]
            for i_index, i in enumerate(st.inputs.order_by("name", "pk")):
                input_index[i.pk] = [s_index, i_index]
        w.object(
            "kipina.rasti",
            checkpoint.pk,
            [
                ("nro", "IntegerField", checkpoint.number),
                ("maaritys", "TextField", template_json(template)),
            ],
            element="kipina-object",
        )
    tasks = (
        Task.all_objects.filter(series__in=series_ids)
        .exclude(checkpoint=None, hidden=False)
        .prefetch_related("subtasks__inputs")
        .order_by("pk")
    )
    for t in tasks:
        w.object(
            "kipina.tehtavatiedot",
            t.pk,
            [
                ("tehtava", "FK:tupa.tehtava", t.pk),
                ("rasti", "FK:kipina.rasti", t.checkpoint_id),
                ("oma_arvostelu", "BooleanField", t.own_scoring),
                ("piilotettu", "BooleanField", t.hidden),
                ("lahteet", "TextField", _sources(t, subtask_index, input_index)),
            ],
            element="kipina-object",
        )


def _write_count_checks(w, series_ids):
    """Series sub-tasks' count checks (``kipina.lukumaarat``): the expected
    total and the count columns (a JSON list of input pks)."""
    subtasks = (
        SubTask.objects.filter(task__series__in=series_ids)
        .filter(Q(expected_count__isnull=False) | Q(inputs__counted=True))
        .distinct()
        .prefetch_related("inputs")
        .order_by("pk")
    )
    for st in subtasks:
        w.object(
            "kipina.lukumaarat",
            st.pk,
            [
                ("osa_tehtava", "FK:tupa.osatehtava", st.pk),
                ("odotettu", "IntegerField", st.expected_count),
                (
                    "sarakkeet",
                    "TextField",
                    json.dumps(sorted(i.pk for i in st.inputs.all() if i.counted)),
                ),
            ],
            element="kipina-object",
        )


def _write_instruction_files(w, competition, series_ids):
    """Uploaded PDFs (base64): of a series task (``tehtava``) or a checkpoint (``rasti``)."""
    files = InstructionFile.objects.filter(task__series__in=series_ids) | (
        InstructionFile.objects.filter(task__series=None, task__checkpoint__competition=competition)
    )
    for f in files.select_related("task").order_by("pk"):
        of_series = f.task.series_id is not None
        w.object(
            "kipina.tehtavakasky",
            f.pk,
            [
                ("tehtava", "FK:tupa.tehtava", f.task_id if of_series else None),
                ("rasti", "FK:kipina.rasti", None if of_series else f.task.checkpoint_id),
                ("nimi", "CharField", f.name),
                ("pdf", "TextField", base64.b64encode(bytes(f.data)).decode("ascii")),
            ],
            element="kipina-object",
        )


def _write_rankings(w, competition, series_ids):
    """Rankings and selections with their patrols (``kipina.laskenta``,
    ``kipina.poiminta``); the patrols as a JSON list of patrol pks."""

    def patrols(obj):
        through = type(obj).patrols.through.objects.filter(  # absent patrols too
            **{type(obj)._meta.model_name: obj}, patrol__series__in=series_ids
        )
        return json.dumps(sorted(through.values_list("patrol_id", flat=True)))

    for r in competition.rankings.order_by("pk"):
        w.object(
            "kipina.laskenta",
            r.pk,
            [("nimi", "CharField", r.name), ("vartiot", "TextField", patrols(r))],
            element="kipina-object",
        )
    for s in competition.selections.order_by("pk"):
        w.object(
            "kipina.poiminta",
            s.pk,
            [
                ("nimi", "CharField", s.name),
                ("laskenta", "FK:kipina.laskenta", s.ranking_id),
                ("vartiot", "TextField", patrols(s)),
            ],
            element="kipina-object",
        )


def export_xml(competition, stream):
    """Write the competition's backup to a binary ``stream``."""
    w = _Writer(stream)
    w.start("django-objects", {"version": "1.0"})
    w.object(
        "tupa.kisa",
        competition.pk,
        [
            ("nimi", "CharField", competition.name),
            ("aika", "CharField", competition.date_text),
            ("paikka", "CharField", competition.place),
            ("tunnistus", "BooleanField", False),
        ],
    )
    # Kipinä's settings of the competition (old Kipa ignores kipina-object).
    w.object(
        "kipina.asetukset",
        competition.pk,
        [
            ("laskentasaannot", "CharField", competition.scoring_rules),
            ("syottotapa", "CharField", competition.entry_mode),
        ],
        element="kipina-object",
    )
    series_list = list(competition.series.order_by("position", "pk"))
    series_ids = [s.pk for s in series_list]
    for s in series_list:
        w.object(
            "tupa.sarja",
            s.pk,
            [
                ("nimi", "CharField", s.name),
                ("vartion_maksimikoko", "IntegerField", 0),
                ("vartion_minimikoko", "IntegerField", 0),
                ("kisa", "FK:tupa.kisa", competition.pk),
                ("tasapiste_teht1", "IntegerField", _int_or_none(s.tie_break_1)),
                ("tasapiste_teht2", "IntegerField", _int_or_none(s.tie_break_2)),
                ("tasapiste_teht3", "IntegerField", _int_or_none(s.tie_break_3)),
            ],
        )
    for p in Patrol.all_objects.filter(series__in=series_ids).order_by("pk"):
        w.object(
            "tupa.vartio",
            p.pk,
            [
                ("nro", "IntegerField", p.number),
                ("nimi", "CharField", p.name),
                ("sarja", "FK:tupa.sarja", p.series_id),
                ("piiri", "CharField", p.district),
                ("lippukunta", "CharField", p.group),
                ("puhelinnro", "CharField", ""),
                ("sahkoposti", "CharField", ""),
                ("osoite", "CharField", ""),
                ("keskeyttanyt", "IntegerField", p.dropped_out_from),
                ("ulkopuolella", "IntegerField", p.outside_from),
            ],
        )
    # Patrols that did not arrive: old Kipa doesn't know the mark and shows them.
    for p in Patrol.all_objects.filter(series__in=series_ids, absent=True).order_by("pk"):
        w.object(
            "kipina.eisaapunut",
            p.pk,
            [("vartio", "FK:tupa.vartio", p.pk)],
            element="kipina-object",
        )
    # A series task following its checkpoint's link writes that link, so old
    # Kipa shows it; Kipinä's import clears it again when it is the checkpoint's.
    template_links = dict(
        Task.all_objects.filter(series=None, checkpoint__competition=competition).values_list(
            "checkpoint", "instructions_url"
        )
    )
    # Hidden tasks too: old Kipa doesn't know them and shows them (see
    # kipina.tehtavatiedot); Kipinä restores them hidden.
    for t in Task.all_objects.filter(series__in=series_ids).order_by("pk"):
        w.object(
            "tupa.tehtava",
            t.pk,
            [
                ("nimi", "CharField", t.name),
                ("lyhenne", "CharField", t.short_name),
                ("tehtavaryhma", "CharField", ""),
                ("tehtavaluokka", "CharField", ""),
                (
                    "rastikasky",
                    "TextField",
                    t.instructions_url or template_links.get(t.checkpoint_id, ""),
                ),
                ("jarjestysnro", "IntegerField", t.number),
                ("kaava", "CharField", t.formula),
                ("sarja", "FK:tupa.sarja", t.series_id),
                ("tarkistettu", "BooleanField", t.verified),
                ("maksimipisteet", "CharField", t.max_points),
                ("svirhe", "BooleanField", False),
            ],
        )
    for j in JuryOverride.objects.filter(task__series__in=series_ids).order_by("pk"):
        w.object(
            "tupa.tuomarineuvostulos",
            j.pk,
            [
                ("vartio", "FK:tupa.vartio", j.patrol_id),
                ("tehtava", "FK:tupa.tehtava", j.task_id),
                ("pisteet", "CharField", j.points),
            ],
        )
    for st in SubTask.objects.filter(task__series__in=series_ids).order_by("pk"):
        w.object(
            "tupa.osatehtava",
            st.pk,
            [
                ("nimi", "CharField", st.name),
                ("tyyppi", "CharField", st.kind),
                ("kaava", "CharField", st.formula),
                ("tehtava", "FK:tupa.tehtava", st.task_id),
            ],
        )
    for d in InputDefinition.objects.filter(subtask__task__series__in=series_ids).order_by("pk"):
        w.object(
            "tupa.syotemaarite",
            d.pk,
            [
                ("nimi", "CharField", d.name),
                ("tyyppi", "CharField", d.kind),
                ("kali_vihje", "CharField", d.label),
                ("osa_tehtava", "FK:tupa.osatehtava", d.subtask_id),
            ],
        )
    for v in InputValue.objects.filter(patrol__series__in=series_ids).order_by("pk").iterator():
        w.object(
            "tupa.syote",
            v.pk,
            [
                ("arvo", "CharField", v.value),
                ("vartio", "FK:tupa.vartio", v.patrol_id),
                ("maarite", "FK:tupa.syotemaarite", v.definition_id),
                ("tarkistus", "CharField", v.verification),
            ],
        )
    for p in Parameter.objects.filter(subtask__task__series__in=series_ids).order_by("pk"):
        w.object(
            "tupa.parametri",
            p.pk,
            [
                ("nimi", "CharField", p.name),
                ("arvo", "CharField", p.value),
                ("osa_tehtava", "FK:tupa.osatehtava", p.subtask_id),
            ],
        )
    # Kipinä additions (ignored by old Kipa)
    for tp in TrialPatrol.objects.filter(series__in=series_ids).order_by("pk"):
        w.object(
            "kipina.testivartio",
            tp.pk,
            [
                ("nro", "IntegerField", tp.number),
                ("nimi", "CharField", tp.name),
                ("sarja", "FK:tupa.sarja", tp.series_id),
            ],
            element="kipina-object",
        )
    for tv in TrialValue.objects.filter(patrol__series__in=series_ids).order_by("pk"):
        w.object(
            "kipina.testisyote",
            tv.pk,
            [
                ("arvo", "CharField", tv.value),
                ("vartio", "FK:kipina.testivartio", tv.patrol_id),
                ("maarite", "FK:tupa.syotemaarite", tv.definition_id),
            ],
            element="kipina-object",
        )
    for te in TrialExpectation.objects.filter(patrol__series__in=series_ids).order_by("pk"):
        w.object(
            "kipina.testiodotus",
            te.pk,
            [
                ("pisteet", "CharField", te.points),
                ("vartio", "FK:kipina.testivartio", te.patrol_id),
                ("tehtava", "FK:tupa.tehtava", te.task_id),
            ],
            element="kipina-object",
        )
    _write_checkpoints(w, competition, series_ids)
    _write_count_checks(w, series_ids)
    _write_instruction_files(w, competition, series_ids)
    _write_rankings(w, competition, series_ids)
    w.text("\n")
    w.end("django-objects")
    w.xml.endDocument()
