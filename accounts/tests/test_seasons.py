import datetime

import pytest

from accounts.seasons import current_season, season_for


@pytest.mark.parametrize(
    ("month", "season"),
    [(12, "winter"), (1, "winter"), (2, "winter"), (3, "spring"), (5, "spring")]
    + [(6, "summer"), (8, "summer"), (9, "autumn"), (11, "autumn")],
)
def test_finnish_seasons_by_month(month, season):
    assert season_for(datetime.date(2026, month, 15)) == season


def test_setting_forces_or_turns_off(settings):
    july = datetime.date(2026, 7, 1)
    settings.SEASON = "auto"
    assert current_season(july) == "summer"
    settings.SEASON = "winter"
    assert current_season(july) == "winter"
    settings.SEASON = "off"
    assert current_season(july) is None


@pytest.mark.django_db
def test_pages_carry_the_season_and_its_logo(client, settings):
    settings.SEASON = "autumn"
    content = client.get("/accounts/login/").content.decode()
    assert 'data-season="autumn"' in content
    assert "img/kipina-autumn.svg" in content
    settings.SEASON = "off"
    content = client.get("/accounts/login/").content.decode()
    assert "data-season" not in content
    assert "img/kipina.svg" in content


def test_every_season_has_a_logo():
    from pathlib import Path

    from accounts.seasons import SEASONS

    images = Path(__file__).resolve().parents[2] / "static" / "img"
    for season in SEASONS:
        assert (images / f"kipina-{season}.svg").exists()
