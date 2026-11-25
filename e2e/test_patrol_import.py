"""Importing patrols from an Excel registration list, through the pages."""

import os

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from competitions.models import Competition, Patrol, Role
from competitions.tests.test_patrol_import import KUKSA, xlsx

pytestmark = pytest.mark.django_db(transaction=True)


def test_upload_check_columns_and_import(live_server, page, tmp_path):
    user = get_user_model().objects.create_user("org", password="pw-For-tests-123")
    competition = Competition.objects.create(name="Kisa", slug="kisa")
    competition.memberships.create(user=user, role=Role.OWNER)
    path = tmp_path / "ilmoittautuneet.xlsx"
    path.write_bytes(xlsx(KUKSA))
    page.goto(f"{live_server.url}/accounts/login/")
    page.fill("#id_username", "org")
    page.fill("#id_password", "pw-For-tests-123")
    page.click("main button[type=submit]")
    page.goto(live_server.url + reverse("competitions:detail", kwargs={"slug": "kisa"}))
    page.click('a[href$="/patrols/import/"]')
    page.set_input_files("#id_file", str(path))
    page.click("main button[type=submit]")

    # the columns are guessed from the header row
    assert page.input_value("#id_name") == "2"
    assert page.input_value("#id_district") == "4"
    page.check("#id_create_series")
    page.click("button[name=preview]")
    assert page.locator("form table tbody tr").count() == 3
    shot = os.environ.get("KIPINA_SCREENSHOT")
    if shot:
        page.screenshot(path=shot, full_page=True)
    assert not Patrol.objects.exists()
    page.click("button[name=confirm]")
    page.wait_for_url(f"{live_server.url}/c/kisa/")
    assert sorted(Patrol.objects.values_list("number", flat=True)) == [101, 102, 201]
