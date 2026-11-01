from django.contrib import admin
from django.http import HttpResponse
from django.urls import include, path


def healthz(request):
    """Liveness probe for containers and reverse proxies."""
    return HttpResponse("ok", content_type="text/plain")


urlpatterns = [
    path("", include("competitions.urls")),
    path("accounts/", include("accounts.urls")),
    path("admin/", admin.site.urls),
    path("healthz", healthz, name="healthz"),
]
