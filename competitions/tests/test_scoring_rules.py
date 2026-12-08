"""The competition's choice of scoring rules (new rules or old Kipa's)."""

import io
import re
from decimal import Decimal
from pathlib import Path

import pytest
from django.urls import reverse

from competitions import trials
from competitions.backup import export_xml
from competitions.importer import import_backup, replace_from_backup
from competitions.models import AuditEntry, Competition, TrialPatrol
from competitions.results import scoring_model, series_results
from scoring.rules import LEGACY, NEW

pytestmark = pytest.mark.django_db
DATA = Path(__file__).resolve().parents[2] / "scoring" / "tests" / "data" / "fixtures"


def exported(competition):
    buffer = io.BytesIO()
    export_xml(competition, buffer)
    return buffer.getvalue()


@pytest.fixture
def over_max(user):
    """Old Kipa's competition where scores above max points are left out."""
    competition = import_backup(
        DATA / "max_pisteet_ylitetty.xml.gz", name="Max", slug="max", owner=user
    ).competition
    competition.series_ = competition.series.get()
    competition.series_.competition = competition
    return competition


def totals(series):
    series.competition.refresh_from_db()
    return sorted(row.total for row in series_results(series).rows)


def test_new_competition_uses_new_rules(user):
    competition = Competition.objects.create(name="Uusi", slug="uusi")
    assert competition.scoring_rules == "new"
    assert competition.rules is NEW
    assert scoring_model(competition).rules is NEW


def test_create_form_offers_new_rules_first(client, settings, user):
    settings.SIGNUP_MODE = "open"
    client.force_login(user)
    html = client.get(reverse("competitions:create")).content.decode()
    assert 'value="new"' in html and 'value="legacy"' in html
    checked = re.search(r'<input[^>]*name="scoring_rules"[^>]*checked[^>]*>', html)
    assert checked and 'value="new"' in checked.group()


def test_old_kipa_backup_uses_old_rules(over_max):
    assert over_max.scoring_rules == "legacy"
    assert over_max.rules is LEGACY
    result = series_results(over_max.series_)
    assert result.rules == LEGACY
    assert any(" (?)" in str(c) for row in result.rows for c in row.cells)


def test_switching_rules_changes_results_and_is_audited(client, user, over_max):
    series = over_max.series_
    legacy_totals = totals(series)
    version = over_max.data_version
    client.force_login(user)
    url = reverse("competitions:settings", kwargs={"slug": over_max.slug})
    form = {"section": "basic", "basic-slug": over_max.slug, "basic-scoring_rules": "new"}
    response = client.post(url, {**form, "basic-name": over_max.name})
    assert response.status_code == 302
    over_max.refresh_from_db()
    assert over_max.scoring_rules == "new" and over_max.data_version > version
    new_totals = totals(series)
    assert new_totals != legacy_totals
    assert series_results(series).rules == NEW
    entry = AuditEntry.objects.get(competition=over_max, kind=AuditEntry.Kind.RULES)
    assert (entry.old, entry.new, entry.who) == ("legacy", "new", user.get_username())
    # saving other settings is not a rules change
    client.post(url, {**form, "basic-name": "Toinen"})
    assert Competition.objects.get(pk=over_max.pk).name == "Toinen"
    assert AuditEntry.objects.filter(kind=AuditEntry.Kind.RULES).count() == 1


def test_backup_keeps_the_rules(user, over_max):
    legacy_copy = import_backup(exported(over_max), name="a", slug="a", owner=user).competition
    assert legacy_copy.scoring_rules == "legacy"
    Competition.objects.filter(pk=over_max.pk).update(scoring_rules="new")
    over_max.refresh_from_db()
    assert b'model="kipina.asetukset"' in exported(over_max)
    new_copy = import_backup(exported(over_max), name="b", slug="b", owner=user).competition
    assert new_copy.scoring_rules == "new"
    series = new_copy.series.get()
    series.competition = new_copy
    assert totals(series) == totals(over_max.series_)


def test_replacing_from_old_kipa_backup_switches_to_old_rules(user):
    competition = Competition.objects.create(name="Uusi", slug="uusi")
    replace_from_backup(competition, DATA / "max_pisteet_ylitetty.xml.gz")
    competition.refresh_from_db()
    assert competition.scoring_rules == "legacy"


def test_test_patrols_follow_the_rules(over_max):
    series = over_max.series_
    task = next(t for t in series.tasks.all() if t.max_points)
    patrol = TrialPatrol.objects.create(series=series, number=1, name="T")
    for subtask in task.subtasks.all():
        for definition in subtask.inputs.all():
            patrol.values.create(definition=definition, value="1000")
    legacy = trials.calculate(series)[(patrol.pk, task.pk)]
    Competition.objects.filter(pk=over_max.pk).update(scoring_rules="new")
    series.competition.refresh_from_db()
    new = trials.calculate(series)[(patrol.pk, task.pk)]
    assert str(legacy).endswith(" (?)")
    assert new == Decimal(task.max_points)
