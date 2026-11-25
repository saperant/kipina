"""The matrix of patrols in rankings and selections."""

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from competitions.models import Competition, Patrol, Ranking, Role, Selection, Series

pytestmark = pytest.mark.django_db(transaction=True)


def test_selection_boxes_follow_the_ranking(live_server, page):
    user = get_user_model().objects.create_user("org", password="pw-For-tests-123")
    competition = Competition.objects.create(name="Kisa", slug="kisa")
    competition.memberships.create(user=user, role=Role.OWNER)
    series = Series.objects.create(competition=competition, name="A")
    one = Patrol.objects.create(series=series, number=1, name="Yksi")
    Patrol.objects.create(series=series, number=2, name="Kaksi")
    ranking = Ranking.objects.create(competition=competition, name="LSP")
    rovers = Selection.objects.create(competition=competition, ranking=ranking, name="Rovers")
    page.goto(f"{live_server.url}/accounts/login/")
    page.fill("#id_username", "org")
    page.fill("#id_password", "pw-For-tests-123")
    page.click("main button[type=submit]")
    page.goto(live_server.url + reverse("competitions:ranking_patrols", kwargs={"slug": "kisa"}))

    r, s = f"r{ranking.pk}", f"s{rovers.pk}"
    assert page.locator(f'input[data-all="{r}"]').is_visible()
    selection = page.locator(f'input[name="{s}"][value="{one.pk}"]')
    assert selection.is_disabled()
    page.check(f'input[name="{r}"][value="{one.pk}"]')
    assert selection.is_enabled()
    selection.check()
    # the series' "all" box is half set, and sets every patrol
    all_box = page.locator(f'input[data-all="{r}"]')
    assert all_box.evaluate("b => b.indeterminate")
    all_box.check()
    assert page.locator(f'input[name="{s}"]:disabled').count() == 0
    # out of the ranking: out of the selection
    page.uncheck(f'input[name="{r}"][value="{one.pk}"]')
    assert selection.is_disabled() and not selection.is_checked()
    with page.expect_navigation():
        page.click("form.membership button[type=submit]")
    assert sorted(ranking.patrols.values_list("number", flat=True)) == [2]
    assert not rovers.patrols.exists()
