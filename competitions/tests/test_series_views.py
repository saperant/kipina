from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from competitions.importer import import_backup
from competitions.models import Competition, Role

pytestmark = pytest.mark.django_db

DATA = Path(__file__).resolve().parents[2] / "scoring" / "tests" / "data" / "fixtures"


@pytest.fixture
def imported(user):
    return import_backup(
        DATA / "kisa_a.xml.gz", name="Kisa A", slug="kisa_a", owner=user
    ).competition


def series_url(name, competition, series):
    return reverse(
        f"competitions:{name}", kwargs={"slug": competition.slug, "series_pk": series.pk}
    )


def test_competition_home_lists_series(client, user, imported):
    client.force_login(user)
    content = client.get(imported.get_absolute_url()).content.decode()
    for series in imported.series.all():
        assert series.name in content


@pytest.mark.parametrize("page", ["series_results", "series_patrols", "series_tasks"])
def test_series_pages_render(client, user, imported, page):
    client.force_login(user)
    for series in imported.series.all():
        response = client.get(series_url(page, imported, series))
        assert response.status_code == 200


def test_results_page_shows_placements_and_scores(client, user, imported):
    client.force_login(user)
    series = imported.series.first()
    response = client.get(series_url("series_results", imported, series))
    first = response.context["groups"]["mukana"][0]
    content = response.content.decode()
    assert first.patrol.name in content
    assert response.context["result"].rows


def test_series_of_other_competition_is_404(client, user, imported, competition, member):
    client.force_login(user)
    other_series = imported.series.first()
    url = reverse(
        "competitions:series_results",
        kwargs={"slug": competition.slug, "series_pk": other_series.pk},
    )
    Competition.objects.filter(pk=competition.pk).update(results_public=True)
    assert client.get(url).status_code == 404


def test_results_need_view_permission(client, imported, make_user):
    url = series_url("series_results", imported, imported.series.first())
    assert client.get(url).status_code == 302  # anonymous → login
    client.force_login(make_user("outsider"))
    assert client.get(url).status_code == 403
    imported.results_public = True
    imported.save()
    client.logout()
    assert client.get(url).status_code == 200


def test_import_upload(client, user, settings):
    settings.SIGNUP_MODE = "open"
    client.force_login(user)
    upload = SimpleUploadedFile(
        "summa.xml", __import__("gzip").decompress((DATA / "summa.xml.gz").read_bytes())
    )
    response = client.post(
        reverse("competitions:import"), {"file": upload, "name": "Summa", "slug": "summa"}
    )
    competition = Competition.objects.get(slug="summa")
    assert response.url == competition.get_absolute_url()
    assert competition.memberships.get().role == Role.OWNER


def test_import_rejects_broken_file_with_reasons(client, user, settings):
    settings.SIGNUP_MODE = "open"
    client.force_login(user)
    upload = SimpleUploadedFile(
        "paska.xml", __import__("gzip").decompress((DATA / "paska.xml.gz").read_bytes())
    )
    response = client.post(reverse("competitions:import"), {"file": upload, "slug": "paska"})
    assert response.status_code == 200
    assert response.context["problems"]
    assert not Competition.objects.filter(slug="paska").exists()


def test_import_rejects_taken_slug(client, user, settings, competition):
    settings.SIGNUP_MODE = "open"
    client.force_login(user)
    upload = SimpleUploadedFile("x.xml", b"<x/>")
    response = client.post(
        reverse("competitions:import"), {"file": upload, "slug": competition.slug}
    )
    assert "slug" in response.context["form"].errors


def test_import_needs_permission(client, user, settings):
    settings.SIGNUP_MODE = "invite"
    client.force_login(user)
    assert client.get(reverse("competitions:import")).status_code == 403


def test_jump_targets_include_series(client, user, imported):
    client.force_login(user)
    data = client.get(reverse("competitions:jump"), {"competition": imported.slug}).json()
    urls = {t["url"] for t in data["targets"]}
    assert series_url("series_results", imported, imported.series.first()) in urls
