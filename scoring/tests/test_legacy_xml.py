from decimal import Decimal
from pathlib import Path

import pytest

from scoring import legacy_xml

DATA = Path(__file__).parent / "data" / "fixtures"


def test_reads_structure_in_legacy_order():
    competition = legacy_xml.read(DATA / "tehtavan_kaava.xml.gz")
    series = competition.series[0]
    assert [p.number for p in series.patrols] == sorted(p.number for p in series.patrols)
    assert [t.number for t in series.tasks] == sorted(t.number for t in series.tasks)
    for task in series.tasks:
        assert [s.name for s in task.subtasks] == sorted(s.name for s in task.subtasks)
    assert competition.inputs


def test_django_1_1_era_file_gets_defaults_for_missing_fields():
    competition = legacy_xml.read(DATA / "tuomarineuvos_django_1_1.xml.gz")
    task = competition.series[0].tasks[0]
    assert task.max_points == ""
    assert competition.series[0].patrols[0].dropped_out_from is None


def test_jury_results_are_read():
    xml = b"""<django-objects>
<object pk="1" model="tupa.kisa"><field name="nimi">x</field></object>
<object pk="5" model="tupa.tuomarineuvostulos"><field name="vartio">7</field>
<field name="tehtava">8</field><field name="pisteet">4.5</field></object>
</django-objects>"""
    [jury] = legacy_xml.read(xml).jury_results
    assert (jury.patrol_id, jury.task_id, Decimal(jury.points)) == (7, 8, Decimal("4.5"))


def test_rejects_entity_expansion():
    bomb = b"""<?xml version="1.0"?>
<!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;">]>
<django-objects version="1.0"><object pk="1" model="tupa.kisa">
<field name="nimi">&lol2;</field></object></django-objects>"""
    with pytest.raises(legacy_xml.LegacyFormatError):
        legacy_xml.read(bomb)


def test_requires_exactly_one_competition():
    with pytest.raises(legacy_xml.LegacyFormatError, match="one competition"):
        legacy_xml.read(b"<django-objects></django-objects>")


def test_reports_missing_parent():
    xml = b"""<django-objects>
<object pk="1" model="tupa.kisa"><field name="nimi">x</field></object>
<object pk="2" model="tupa.vartio"><field name="nro">1</field>
<field name="sarja">99</field></object>
</django-objects>"""
    with pytest.raises(legacy_xml.LegacyFormatError, match="missing sarja"):
        legacy_xml.read(xml)


def test_not_xml():
    with pytest.raises(legacy_xml.LegacyFormatError):
        legacy_xml.read(b"this is not xml")
