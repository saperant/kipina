import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from competitions.models import Competition, Role, Series

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def series(live_server, page):
    user = get_user_model().objects.create_user("org", password="pw-For-tests-123")
    competition = Competition.objects.create(name="Kisa", slug="kisa")
    competition.memberships.create(user=user, role=Role.OWNER)
    page.goto(f"{live_server.url}/accounts/login/")
    page.fill("#id_username", "org")
    page.fill("#id_password", "pw-For-tests-123")
    page.click("main button[type=submit]")
    return Series.objects.create(competition=competition, name="Sarja")


def test_type_choice_shows_its_fields(page, live_server, series):
    page.goto(
        live_server.url
        + reverse(
            "competitions:task_create",
            kwargs={"slug": series.competition.slug, "series_pk": series.pk},
        )
    )
    points = page.locator("input[name='s0-points']")
    second_input = page.locator("input[name='s0-i1-label']")
    assert not points.is_visible()  # "points entered directly"
    assert not second_input.is_visible()
    page.select_option("select[name='s0-kind']", "ala")
    assert points.is_visible()
    assert second_input.is_visible()
    assert not page.locator("input[name='s0-best_value']").is_visible()
    page.check("input[name='s0-best_mode'][value='fixed']")
    assert page.locator("input[name='s0-best_value']").get_attribute("placeholder") == "h:mm:ss"
    assert page.locator("input[name='s0-best_value']").is_visible()
