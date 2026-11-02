"""Competition backups in old Kipa's XML format (legacy/kipa-spec/05).

The file is Django's XML serialisation of old Kipa's ``tupa`` models, so it
can be restored in Kipinä *and* in old Kipa. Kipinä-only data (test patrols)
is added as ``<kipina-object model="kipina.…">`` elements: Django's XML
deserializer (old Kipa's importer) reads only ``<object>`` elements and would
reject unknown model names, but skips other elements.

Objects are written in the order the reader needs for identical results:
series in their order, everything else by primary key (= creation order),
which breaks ties in the legacy orderings the same way.
"""

from xml.sax.saxutils import XMLGenerator

from .models import (
    InputDefinition,
    InputValue,
    JuryOverride,
    Parameter,
    Patrol,
    SubTask,
    Task,
    TrialExpectation,
    TrialPatrol,
    TrialValue,
)


class _Writer:
    def __init__(self, stream):
        self.xml = XMLGenerator(stream, encoding="utf-8")
        self.xml.startDocument()
        self.stream = stream

    def text(self, text):
        self.xml.characters(text)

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
    for p in Patrol.objects.filter(series__in=series_ids).order_by("pk"):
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
    for t in Task.objects.filter(series__in=series_ids).order_by("pk"):
        w.object(
            "tupa.tehtava",
            t.pk,
            [
                ("nimi", "CharField", t.name),
                ("lyhenne", "CharField", t.short_name),
                ("tehtavaryhma", "CharField", ""),
                ("tehtavaluokka", "CharField", ""),
                ("rastikasky", "TextField", t.instructions_url),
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
    w.text("\n")
    w.end("django-objects")
    w.xml.endDocument()
