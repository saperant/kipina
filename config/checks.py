from django.conf import settings
from django.core.checks import Tags, Warning, register


@register(Tags.security, deploy=False)
def kipina_settings(app_configs, **kwargs):
    problems = []
    if not settings.DEBUG and not settings.ALLOWED_HOSTS:
        problems.append(
            Warning(
                "KIPINA_ALLOWED_HOSTS is empty, so every request will be rejected (400).",
                hint="Set it to the host name(s) of this server, or * on a trusted LAN.",
                id="kipina.W001",
            )
        )
    if settings.SIGNUP_MODE == "open" and getattr(settings, "SESSION_COOKIE_SECURE", False):
        problems.append(
            Warning(
                "Open sign-up is on although this looks like an Internet installation (HTTPS).",
                hint="Use KIPINA_SIGNUP_MODE=invite unless anyone may create an account.",
                id="kipina.W002",
            )
        )
    return problems
