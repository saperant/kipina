"""Error pages are Kipinä pages in the user's language, not Django's bare ones."""

import pytest
from django.test import Client
from django.urls import path

from competitions.models import Role


def _boom(request):
    raise RuntimeError("test")


urlpatterns = [path("boom/", _boom)]


@pytest.mark.django_db
def test_403_is_a_kipina_page_in_finnish(client, member, competition):
    client.force_login(member(Role.VIEWER))
    response = client.get(f"/c/{competition.slug}/settings/", HTTP_ACCEPT_LANGUAGE="fi")
    assert response.status_code == 403
    page = response.content.decode()
    assert "Ei oikeutta" in page
    assert "pääsykoodi" in page.lower()
    assert 'class="site-header"' in page


@pytest.mark.django_db
def test_404_is_a_kipina_page_in_finnish(client):
    response = client.get("/c/no-such-competition/", HTTP_ACCEPT_LANGUAGE="fi")
    assert response.status_code == 404
    page = response.content.decode()
    assert "Sivua ei löydy" in page
    assert 'class="site-header"' in page


@pytest.mark.django_db
def test_500_page_needs_no_context(settings):
    settings.ROOT_URLCONF = __name__
    client = Client(raise_request_exception=False)
    response = client.get("/boom/", HTTP_ACCEPT_LANGUAGE="fi")
    assert response.status_code == 500
    assert "Palvelinvirhe" in response.content.decode()
