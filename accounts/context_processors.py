from django.conf import settings

from .seasons import current_season


def site(request):
    season = current_season()
    return {
        "SIGNUP_OPEN": settings.SIGNUP_MODE == "open",
        "EMAIL_ENABLED": settings.EMAIL_ENABLED,
        "SEASON": season,
        "LOGO": f"img/kipina-{season}.svg" if season else "img/kipina.svg",
    }
