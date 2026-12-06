"""Importing patrols from a registration list in two batches, through the pages."""

import os

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from competitions.models import Competition, Patrol, Role

pytestmark = pytest.mark.django_db(transaction=True)


BATCH_1 = """Ilmoittautuneet vartiot

Sarja,Numero,Vartion nimi,Lippukunta,Piiri
Seikkailijat,101,Kotkat,Kolohonka,LSP
Seikkailijat,102,Haukat,Erämiehet,HP
"""
BATCH_2 = """Sarja;Numero;Vartion nimi;Lippukunta;Piiri
Seikkailijat;101;Kotkat;Kolohonka;LSP
Seikkailijat;102;Haukat II;Erämiehet;HP
Tarpojat;201;Ketut;Kolohonka;LSP
"""


def test_import_csv_in_two_batches(live_server, page, tmp_path):
    user = get_user_model().objects.create_user("org", password="pw-For-tests-123")
    competition = Competition.objects.create(name="Kisa", slug="kisa")
    competition.memberships.create(user=user, role=Role.OWNER)
    first, second = tmp_path / "seikkailijat.csv", tmp_path / "kaikki.csv"
    first.write_text(BATCH_1, encoding="cp1252")
    second.write_text(BATCH_2, encoding="utf-8")
    page.goto(f"{live_server.url}/accounts/login/")
    page.fill("#id_username", "org")
    page.fill("#id_password", "pw-For-tests-123")
    page.click("main button[type=submit]")
    page.goto(live_server.url + reverse("competitions:detail", kwargs={"slug": "kisa"}))
    page.click('a[href$="/patrols/import/"]')
    page.set_input_files("#id_file", str(first))
    page.click("main button[type=submit]")

    # the settings and the columns are guessed from the file
    assert page.input_value("#id_encoding") == "cp1252"
    assert page.input_value("#id_delimiter") == "comma"
    assert page.input_value("#id_skip") == "3"
    assert page.input_value("#id_name") == "2"
    # read with another separator the columns are gone; back again they are guessed anew
    page.select_option("#id_delimiter", "semicolon")
    page.click("button[name=reread]")
    assert page.locator(".import-preview thead th").count() == 2
    page.select_option("#id_delimiter", "comma")
    page.click("button[name=reread]")
    assert page.input_value("#id_district") == "4"
    page.check("#id_create_series")
    page.click("button[name=preview]")
    assert page.locator("form table:not(.import-preview) tbody tr").count() == 2
    assert not Patrol.objects.exists()
    page.click("button[name=confirm]")
    page.wait_for_url(f"{live_server.url}/c/kisa/")
    assert sorted(Patrol.objects.values_list("number", flat=True)) == [101, 102]

    # the second batch: one patrol is there already, one differs, one is new
    page.click('a[href$="/patrols/import/"]')
    page.set_input_files("#id_file", str(second))
    page.click("main button[type=submit]")
    page.check("#id_create_series")
    page.click("button[name=preview]")
    assert page.locator("tr.import-conflict").count() == 1
    assert "Haukat → Haukat II" in page.locator("tr.import-conflict").inner_text()
    shot = os.environ.get("KIPINA_SCREENSHOT")
    if shot:
        page.screenshot(path=shot, full_page=True)
    page.click("button[name=confirm]")
    page.wait_for_url(f"{live_server.url}/c/kisa/")
    assert "Haukat → Haukat II" in page.locator(".messages").inner_text()
    assert list(Patrol.objects.order_by("number").values_list("number", "name")) == [
        (101, "Kotkat"),
        (102, "Haukat II"),
        (201, "Ketut"),
    ]


def test_paste_rows_from_a_spreadsheet(live_server, page):
    user = get_user_model().objects.create_user("org", password="pw-For-tests-123")
    competition = Competition.objects.create(name="Kisa", slug="kisa")
    competition.memberships.create(user=user, role=Role.OWNER)
    page.goto(f"{live_server.url}/accounts/login/")
    page.fill("#id_username", "org")
    page.fill("#id_password", "pw-For-tests-123")
    page.click("main button[type=submit]")
    page.goto(live_server.url + reverse("competitions:patrol_import", kwargs={"slug": "kisa"}))
    page.fill(
        "#id_text", "Sarja\tNumero\tVartion nimi\nTarpojat\t201\tKetut\nTarpojat\t202\tIlvekset\n"
    )
    shot = os.environ.get("KIPINA_SCREENSHOT_PASTE")
    if shot:
        page.screenshot(path=shot, full_page=True)
    page.click("main button[type=submit]")
    assert page.input_value("#id_delimiter") == "tab"
    assert page.locator("#id_encoding").count() == 0
    assert page.input_value("#id_name") == "2"
    page.check("#id_create_series")
    page.click("button[name=preview]")
    page.click("button[name=confirm]")
    page.wait_for_url(f"{live_server.url}/c/kisa/")
    assert sorted(Patrol.objects.values_list("number", flat=True)) == [201, 202]
