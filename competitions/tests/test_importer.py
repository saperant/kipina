"""Importing legacy backups: the imported competition must score exactly as legacy Kipa."""

import gzip
from decimal import Decimal
from pathlib import Path

import pytest
from django.core.management import call_command
from django.utils import translation

from competitions.importer import ImportError_, import_backup
from competitions.models import Competition, InputValue, Membership, Role, Task
from competitions.results import scoring_model, series_results
from scoring import golden

pytestmark = pytest.mark.django_db

DATA = Path(__file__).resolve().parents[2] / "scoring" / "tests" / "data"
FIXTURES = sorted((DATA / "fixtures").glob("*.xml.gz"))
BROKEN = {"paska"}  # deliberately broken legacy fixture
# Real competitions, kept outside the repository (see scoring/tests/test_golden.py).
LEGACY = Path(__file__).resolve().parents[2] / "legacy" / "kisat"
REAL = [
    p for p in sorted(LEGACY.glob("*.xml")) if (LEGACY / "golden" / (p.stem + ".json")).exists()
]


def stem(path):
    return path.name[: -len(".xml.gz")]


@pytest.mark.parametrize("path", [p for p in FIXTURES if stem(p) not in BROKEN], ids=stem)
def test_imported_fixture_scores_like_legacy(path, user):
    report = import_backup(path, name=stem(path), slug=stem(path).replace("_", "-"), owner=user)
    competition = report.competition
    ours = golden.snapshot(scoring_model(competition))
    expected = golden.load(DATA / "golden" / (stem(path) + ".json.gz"))
    assert golden.differences(expected, ours) == []
    assert Membership.objects.get(competition=competition).role == Role.OWNER


@pytest.mark.parametrize("path", REAL, ids=lambda p: p.stem)
def test_imported_real_competition_scores_like_legacy(path, user, client):
    from django.urls import reverse

    from .test_tasks import form_data

    expected = golden.load(LEGACY / "golden" / (path.stem + ".json"))
    competition = import_backup(path, name=path.stem, slug="real", owner=user).competition
    assert golden.differences(expected, golden.snapshot(scoring_model(competition))) == []
    # every series task follows a checkpoint; saving each unchanged keeps the results
    assert not Task.objects.filter(series__competition=competition, checkpoint=None).exists()
    client.force_login(user)
    for checkpoint in competition.checkpoints.all():
        edit = reverse(
            "competitions:checkpoint_edit", kwargs={"slug": "real", "checkpoint_pk": checkpoint.pk}
        )
        response = client.post(edit, form_data(client.get(edit)) | {"action": "save"})
        assert response.status_code == 302
    competition.refresh_from_db()
    # The editor stores max points "7.0" as "7", so the series maximum in the
    # header is then the real sum (legacy int("7.0") fails and shows 0).
    ours = golden.snapshot(scoring_model(competition))
    for theirs, mine in zip(expected["series"], ours["series"], strict=True):
        theirs["max_total"] = mine["max_total"]
    assert golden.differences(expected, ours) == []


def test_old_kipa_tasks_become_checkpoints(user):
    report = import_backup(DATA / "fixtures" / "kisa_a.xml.gz", name="j", slug="j", owner=user)
    competition = report.competition
    tasks = list(Task.objects.filter(series__competition=competition))
    assert tasks and all(t.checkpoint_id for t in tasks)
    # the same task name in different series is the same checkpoint
    by_name = {}
    for t in tasks:
        by_name.setdefault(t.name, set()).add(t.checkpoint_id)
    assert all(len(ids) == 1 for ids in by_name.values())
    assert report.counts["checkpoints"] == competition.checkpoints.count() == len(by_name)


def _with_duplicate_input():
    """summa.xml with patrol 196's input 264 stored twice (the later pk first in the file)."""
    xml = gzip.decompress((DATA / "fixtures" / "summa.xml.gz").read_bytes()).decode()
    original = """<object pk="4194" model="tupa.syote">"""
    duplicate = """<object pk="99999" model="tupa.syote">
        <field type="CharField" name="arvo">1</field>
        <field to="tupa.vartio" name="vartio" rel="ManyToOneRel">196</field>
        <field to="tupa.syotemaarite" name="maarite" rel="ManyToOneRel">264</field>
        <field type="CharField" name="tarkistus">1</field>
    </object>
    """
    assert xml.count(original) == 1
    return xml.replace(original, duplicate + original).encode()


@translation.override("en")
def test_duplicate_input_keeps_the_first_value(user, monkeypatch):
    # Here legacy Kipa's results differ (see the next test); skip the results check.
    monkeypatch.setattr("competitions.importer._verify", lambda *args: None)
    report = import_backup(_with_duplicate_input(), name="s", slug="s", owner=user)
    assert any("more than one stored value" in w for w in report.warnings)
    value = InputValue.objects.get(patrol__legacy_id=196, definition__legacy_id=264)
    assert value.verification == ""  # the lowest pk, as legacy Kipa's other lookups


@translation.override("en")
def test_duplicate_input_that_changes_results_is_rejected(user):
    """Legacy Kipa leaves a duplicated input out of its formulas; when keeping
    one value gives other results, the results check refuses the import."""
    with pytest.raises(ImportError_) as excinfo:
        import_backup(_with_duplicate_input(), name="s", slug="s", owner=user)
    assert "same results" in str(excinfo.value)
    assert any("summa" in p for p in excinfo.value.problems)
    assert not Competition.objects.exists()


@translation.override("en")
def test_broken_backup_is_rejected_with_reasons(user):
    with pytest.raises(ImportError_) as excinfo:
        import_backup(DATA / "fixtures" / "paska.xml.gz", name="x", slug="x", owner=user)
    assert any("patrols with number 5" in p for p in excinfo.value.problems)
    assert not Competition.objects.exists()


def test_not_a_backup_is_rejected(user):
    with pytest.raises(ImportError_):
        import_backup(b"<html></html>", name="x", slug="x", owner=user)


@translation.override("en")
def test_warnings_for_legacy_quirks(user):
    report = import_backup(DATA / "fixtures" / "tarkistettu.xml.gz", name="t", slug="t", owner=user)
    assert any("not marked as checked" in w for w in report.warnings)


def test_results_are_cached_and_refreshed_after_changes(user, django_assert_num_queries):
    report = import_backup(DATA / "fixtures" / "summa.xml.gz", name="s", slug="s", owner=user)
    series = report.competition.series.get()
    first = series_results(series)
    assert [str(c) for c in first.rows[0].cells] == ["3.0"]
    with django_assert_num_queries(0):
        series_results(series)

    value = InputValue.objects.filter(patrol__series=series).first()
    value.value = "10"
    value.save()
    series.competition.refresh_from_db()
    refreshed = series_results(series)
    totals = sorted((row.total for row in refreshed.rows), reverse=True)
    assert totals[0] > Decimal("3")


def test_import_command(user, tmp_path, capsys):
    call_command(
        "import_kipa",
        str(DATA / "fixtures" / "summa.xml.gz"),
        "--slug",
        "summa",
        "--owner",
        "alice",
    )
    assert Competition.objects.get(slug="summa").memberships.get().user == user
    assert "Imported summa" in capsys.readouterr().out
