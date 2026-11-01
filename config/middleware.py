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


class HealthCheckMiddleware:
    """Answer /healthz before host validation and everything else.

    Container health checks call http://127.0.0.1:8000/healthz, which is not
    in ALLOWED_HOSTS on a production install.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path == "/healthz":
            from django.http import HttpResponse

            return HttpResponse("ok", content_type="text/plain")
        return self.get_response(request)
