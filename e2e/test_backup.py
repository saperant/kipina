"""Backups through the pages: download, restore as a new competition, and
replace a competition from a backup. Each time the results shown on the
pages must stay the same, also for rankings and selections."""

from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from competitions.importer import import_backup
from competitions.models import Patrol, Ranking, Selection

pytestmark = pytest.mark.django_db(transaction=True)
DATA = Path(__file__).resolve().parents[1] / "scoring" / "tests" / "data" / "fixtures"


@pytest.fixture
def kisa_a(live_server, page):
    user = get_user_model().objects.create_superuser("org", password="pw-For-tests-123")
    competition = import_backup(
        DATA / "kisa_a.xml.gz", name="Kisa A", slug="kisa_a", owner=user
    ).competition
    oranssi = competition.series.get(name="Oranssi")
    ranking = Ranking.objects.create(competition=competition, name="LSP")
    ranking.patrols.set(oranssi.patrols.exclude(number__in=[101, 104, 105]))
    rovers = Selection.objects.create(competition=competition, ranking=ranking, name="Vaeltajat")
    rovers.patrols.set(oranssi.patrols.filter(number__in=[102, 103]))
    page.goto(f"{live_server.url}/accounts/login/")
    page.fill("#id_username", "org")
    page.fill("#id_password", "pw-For-tests-123")
    page.click("main button[type=submit]")
    return competition


def results_text(page, base, slug):
    """Every result table of the competition as shown, by result view."""
    page.goto(base + reverse("competitions:result_views", kwargs={"slug": slug}))
    links = page.locator("table tbody td:nth-child(2) a")  # the Results column
    hrefs = [links.nth(i).get_attribute("href") for i in range(links.count())]
    shown = {}
    for href in hrefs:
        page.goto(base + href)
        heading = page.locator("main h1").inner_text()
        shown[heading] = page.locator("table.results").inner_text()
    return shown


def download_backup(page, base, slug, tmp_path):
    page.goto(base + reverse("competitions:detail", kwargs={"slug": slug}))
    with page.expect_download() as info:
        page.click('a[href$="/backup.xml"]')
    path = tmp_path / info.value.suggested_filename
    info.value.save_as(path)
    return path


def test_backup_restores_as_a_new_competition(live_server, page, kisa_a, tmp_path):
    base = live_server.url
    before = results_text(page, base, "kisa_a")
    # both series, and Oranssi's ranking and selection
    assert sorted(before) == ["Oranssi", "Oranssi – LSP", "Oranssi – LSP, Vaeltajat", "Vihreä"]
    assert all(table.count("\n") > 3 for table in before.values())
    backup = download_backup(page, base, "kisa_a", tmp_path)
    assert backup.name.startswith("kisa_a-") and backup.suffix == ".xml"

    page.goto(base + reverse("competitions:list"))
    page.click(f'a[href="{reverse("competitions:import")}"]')
    page.set_input_files("#id_file", str(backup))
    page.fill("#id_name", "Kisa A kopio")
    page.fill("#id_slug", "kisa_a-kopio")
    page.click("main form button[type=submit]")
    page.wait_for_url(base + reverse("competitions:detail", kwargs={"slug": "kisa_a-kopio"}))
    assert page.locator(".message-error").count() == 0

    assert results_text(page, base, "kisa_a-kopio") == before
    page.goto(base + reverse("competitions:rankings", kwargs={"slug": "kisa_a-kopio"}))
    assert "LSP" in page.locator("main").inner_text()


def test_replace_from_a_backup_restores_the_competition(live_server, page, kisa_a, tmp_path):
    base = live_server.url
    before = results_text(page, base, "kisa_a")
    backup = download_backup(page, base, "kisa_a", tmp_path)

    # changes after the backup
    Patrol.objects.filter(series__competition=kisa_a, number=102).delete()
    Ranking.objects.filter(competition=kisa_a).update(name="Renamed")
    Ranking.objects.create(competition=kisa_a, name="Later")
    assert results_text(page, base, "kisa_a") != before

    settings = base + reverse("competitions:settings", kwargs={"slug": "kisa_a"})
    page.goto(settings)
    page.click(f'a[href="{reverse("competitions:replace", kwargs={"slug": "kisa_a"})}"]')

    # a file that is not a backup changes nothing
    garbage = tmp_path / "not-a-backup.xml"
    garbage.write_text("<nothing/>")
    page.set_input_files("#id_file", str(garbage))
    page.check("#id_confirm")
    page.click("main form button[type=submit]")
    assert page.locator(".message-error").count() > 0
    assert Ranking.objects.filter(competition=kisa_a, name="Later").exists()

    page.set_input_files("#id_file", str(backup))
    page.check("#id_confirm")
    page.click("main form button[type=submit]")
    page.wait_for_url(base + reverse("competitions:detail", kwargs={"slug": "kisa_a"}))

    assert results_text(page, base, "kisa_a") == before
    assert list(kisa_a.rankings.values_list("name", flat=True)) == ["LSP"]
    assert Patrol.objects.filter(series__competition=kisa_a, number=102).exists()
