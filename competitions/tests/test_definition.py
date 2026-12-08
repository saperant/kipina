"""The competition definition page (Kisan määrittely): sections, their
permissions and saving each section on its own."""

from pathlib import Path

import pytest
from django.urls import reverse

from competitions.importer import import_backup
from competitions.models import Competition, Membership, Patrol, Role, Series

pytestmark = pytest.mark.django_db
DATA = Path(__file__).resolve().parents[2] / "scoring" / "tests" / "data" / "fixtures"


@pytest.fixture
def imported(user):
    competition = import_backup(
        DATA / "tasapisteet.xml.gz", name="T", slug="t", owner=user
    ).competition
    other = Series.objects.create(competition=competition, name="Toinen", position=9)
    Patrol.objects.create(series=other, number=1, name="Ketut")
    return competition


def page_url(competition):
    return reverse("competitions:settings", kwargs={"slug": competition.slug})


def patrol_data(series, changes=None):
    """The posted patrol table of ``series`` with ``changes`` {patrol pk: {field: value}}."""
    patrols = list(series.patrols.all())
    prefix = f"p{series.pk}"
    data = {
        "section": "patrols",
        "series": series.pk,
        f"{prefix}-TOTAL_FORMS": len(patrols),
        f"{prefix}-INITIAL_FORMS": len(patrols),
    }
    for i, patrol in enumerate(patrols):
        values = {
            "id": patrol.pk,
            "outside_from": patrol.outside_from or "",
            "dropped_out_from": patrol.dropped_out_from or "",
        }
        values.update((changes or {}).get(patrol.pk, {}))
        for name, value in values.items():
            data[f"{prefix}-{i}-{name}"] = value
    return data


def test_owner_sees_every_section_with_its_save_button(client, user, imported):
    client.force_login(user)
    page = client.get(page_url(imported))
    html = page.content.decode()
    assert page.context["basic_form"] is not None
    assert len(page.context["series_sections"]) == imported.series.count()
    assert 'name="section" value="basic"' in html
    for series in imported.series.all():
        assert f'id="series-{series.pk}"' in html
        assert f'id="patrols-{series.pk}"' in html
    # one Save button per form
    assert html.count('<form method="post"') == html.count('type="submit"')
    assert reverse("competitions:delete", kwargs={"slug": imported.slug}) in html


def test_organiser_sees_only_setup_sections(client, imported, make_user):
    organiser = make_user("org")
    Membership.objects.create(competition=imported, user=organiser, role=Role.ORGANISER)
    client.force_login(organiser)
    page = client.get(page_url(imported))
    assert page.status_code == 200
    assert page.context["basic_form"] is None
    assert 'value="basic"' not in page.content.decode()
    assert page.context["series_sections"]
    response = client.post(
        page_url(imported), {"section": "basic", "basic-name": "X", "basic-slug": "x"}
    )
    assert response.status_code == 403
    imported.refresh_from_db()
    assert imported.name == "T"


@pytest.mark.parametrize("role", [Role.JUDGE, Role.VIEWER])
def test_judges_and_viewers_cannot_open_it(client, imported, make_user, role):
    other = make_user("other")
    Membership.objects.create(competition=imported, user=other, role=role)
    client.force_login(other)
    assert client.get(page_url(imported)).status_code == 403
    series = imported.series.first()
    data = {"section": "tie_breaks", "series": series.pk, f"tb{series.pk}-tie_break_1": "1"}
    assert client.post(page_url(imported), data).status_code == 403


def test_basic_information_saves_name_date_and_place(client, user, imported):
    client.force_login(user)
    response = client.post(
        page_url(imported),
        {
            "section": "basic",
            "basic-name": "Kide 26",
            "basic-slug": "kide26",
            "basic-date_text": "5.–7.6.2026",
            "basic-place": "Evo",
            "basic-results_public": "on",
            "basic-scoring_rules": "legacy",
        },
    )
    competition = Competition.objects.get(pk=imported.pk)
    assert response.url == reverse("competitions:settings", kwargs={"slug": "kide26"}) + "#basic"
    assert (competition.name, competition.date_text, competition.place) == (
        "Kide 26",
        "5.–7.6.2026",
        "Evo",
    )
    assert competition.results_public


def test_invalid_slug_keeps_the_page_working(client, user, imported):
    Competition.objects.create(name="Other", slug="taken")
    client.force_login(user)
    response = client.post(
        page_url(imported), {"section": "basic", "basic-name": "T", "basic-slug": "taken"}
    )
    assert response.status_code == 200
    assert "slug" in response.context["basic_form"].errors
    assert response.context["competition"].slug == "t"


def test_tie_breaks_are_saved_per_series_with_task_names(client, user, imported):
    client.force_login(user)
    series = imported.series.get(name="tiukka")
    other = imported.series.exclude(pk=series.pk).first()
    page = client.get(page_url(imported))
    section = next(s for s in page.context["series_sections"] if s["series"] == series)
    choices = section["tie_break_form"].fields["tie_break_1"].choices
    first = series.tasks.first()
    assert choices[1] == (1, f"{first.number}. {first.name}")
    before = (other.tie_break_1, other.tie_break_2)
    response = client.post(
        page_url(imported),
        {
            "section": "tie_breaks",
            "series": series.pk,
            f"tb{series.pk}-tie_break_1": "2",
            f"tb{series.pk}-tie_break_2": "1",
        },
    )
    assert response.url.endswith(f"#series-{series.pk}")
    series.refresh_from_db()
    other.refresh_from_db()
    assert (series.tie_break_1, series.tie_break_2, series.tie_break_3) == (2, 1, None)
    assert (other.tie_break_1, other.tie_break_2) == before


def test_invalid_tie_break_shows_the_error_in_its_series(client, user, imported):
    client.force_login(user)
    series = imported.series.get(name="tiukka")
    response = client.post(
        page_url(imported),
        {"section": "tie_breaks", "series": series.pk, f"tb{series.pk}-tie_break_1": "99"},
    )
    assert response.status_code == 200
    section = next(s for s in response.context["series_sections"] if s["series"] == series)
    assert "tie_break_1" in section["tie_break_form"].errors


def test_patrol_statuses_are_saved_per_series(client, user, imported):
    client.force_login(user)
    series = imported.series.get(name="tiukka")
    first, second = list(series.patrols.all())[:2]
    task = series.tasks.last()
    response = client.post(
        page_url(imported),
        patrol_data(
            series,
            {first.pk: {"outside_from": 1}, second.pk: {"dropped_out_from": task.number}},
        ),
    )
    assert response.url.endswith(f"#patrols-{series.pk}")
    first.refresh_from_db()
    second.refresh_from_db()
    assert (first.outside_from, first.dropped_out_from) == (1, None)
    assert (second.outside_from, second.dropped_out_from) == (None, task.number)
    # and cleared again
    client.post(page_url(imported), patrol_data(series, {first.pk: {"outside_from": ""}}))
    first.refresh_from_db()
    assert first.outside_from is None


def test_patrol_status_must_be_a_task_of_the_series(client, user, imported):
    client.force_login(user)
    series = imported.series.get(name="tiukka")
    patrol = series.patrols.first()
    response = client.post(
        page_url(imported), patrol_data(series, {patrol.pk: {"dropped_out_from": 999}})
    )
    assert response.status_code == 200
    patrol.refresh_from_db()
    assert patrol.dropped_out_from is None


def test_patrols_of_another_series_are_not_changed(client, user, imported):
    client.force_login(user)
    series, other = list(imported.series.all())[:2]
    stranger = other.patrols.first()
    data = patrol_data(series)
    data[f"p{series.pk}-0-id"] = stranger.pk
    data[f"p{series.pk}-0-outside_from"] = 1
    client.post(page_url(imported), data)
    stranger.refresh_from_db()
    assert stranger.outside_from is None


def test_unknown_section_or_series_is_404(client, user, imported, competition):
    client.force_login(user)
    assert client.post(page_url(imported), {"section": "nonsense"}).status_code == 404
    data = {"section": "patrols", "series": 999999}
    assert client.post(page_url(imported), data).status_code == 404
