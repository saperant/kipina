"""Importing legacy backups: the imported competition must score exactly as legacy Kipa."""

from decimal import Decimal
from pathlib import Path

import pytest
from django.core.management import call_command
from django.utils import translation

from competitions.importer import ImportError_, import_backup
from competitions.models import Competition, InputValue, Membership, Role
from competitions.results import scoring_model, series_results
from scoring import golden

pytestmark = pytest.mark.django_db

DATA = Path(__file__).resolve().parents[2] / "scoring" / "tests" / "data"
FIXTURES = sorted((DATA / "fixtures").glob("*.xml.gz"))
BROKEN = {"paska"}  # deliberately broken legacy fixture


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
