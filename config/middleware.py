from django.conf import settings
from django.middleware.locale import LocaleMiddleware
from django.utils import translation


class KipinaLocaleMiddleware(LocaleMiddleware):
    """Language from the user's explicit choice, else the site default.

    Django's own middleware falls back to the browser's Accept-Language,
    but many Finnish users run English browsers and still expect a Finnish
    UI. Set KIPINA_USE_BROWSER_LANGUAGE=true for the Django behaviour.
    """

    def process_request(self, request):
        if settings.USE_BROWSER_LANGUAGE or settings.LANGUAGE_COOKIE_NAME in request.COOKIES:
            return super().process_request(request)
        translation.activate(settings.LANGUAGE_CODE)
        request.LANGUAGE_CODE = translation.get_language()
