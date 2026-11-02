"""Seasonal look: which season's header colours and logo to show.

Finnish seasons by month, as people think of them (not the thermal
definition, which differs between the south and Lapland).
"""

from django.conf import settings
from django.utils import timezone

SEASONS = ("winter", "spring", "summer", "autumn")
_BY_MONTH = {
    12: "winter",
    1: "winter",
    2: "winter",
    3: "spring",
    4: "spring",
    5: "spring",
    6: "summer",
    7: "summer",
    8: "summer",
    9: "autumn",
    10: "autumn",
    11: "autumn",
}


def season_for(day):
    return _BY_MONTH[day.month]


def current_season(today=None):
    """The season to show, or ``None`` when the seasonal look is off."""
    if settings.SEASON == "off":
        return None
    if settings.SEASON in SEASONS:
        return settings.SEASON
    return season_for(today or timezone.localdate())
