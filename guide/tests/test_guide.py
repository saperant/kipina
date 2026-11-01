import pytest
from django.conf import settings
from django.template.loader import get_template
from django.urls import reverse
from django.utils import translation

from guide.topics import TOPICS

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("language", [code for code, _ in settings.LANGUAGES])
@pytest.mark.parametrize("topic", TOPICS)
def test_every_topic_is_written_in_every_language(topic, language):
    get_template(f"guide/{language}/{topic}.html")


@pytest.mark.parametrize("topic", TOPICS)
def test_topic_page_and_panel(client, topic):
    url = reverse("guide:topic", kwargs={"topic": topic})
    page = client.get(url)
    assert page.status_code == 200
    assert "guide/page.html" in [t.name for t in page.templates]
    panel = client.get(url, headers={"HX-Request": "true"})
    assert "guide/panel.html" in [t.name for t in panel.templates]
    assert b"<html" not in panel.content


def test_unknown_topic_is_404(client):
    assert client.get("/help/no-such-topic/").status_code == 404


def test_help_follows_language(client):
    fi = client.get(reverse("guide:index")).content.decode()
    assert "Näin pääset alkuun" in fi
    client.cookies[settings.LANGUAGE_COOKIE_NAME] = "en"
    en = client.get(reverse("guide:index")).content.decode()
    assert "Getting started" in en


def test_missing_translation_falls_back(client):
    from guide.views import topic_template

    with translation.override("sv"):
        assert topic_template("index").template.name == "guide/en/index.html"


def test_pages_have_contextual_help_button(client, competition):
    client.force_login(competition.created_by)
    pages = {
        reverse("competitions:list"): "competitions",
        competition.get_absolute_url(): "competition",
        reverse("competitions:members", kwargs={"slug": competition.slug}): "members",
        reverse("competitions:access_codes", kwargs={"slug": competition.slug}): "access-codes",
        reverse("accounts:profile"): "account",
    }
    for url, topic in pages.items():
        content = client.get(url).content.decode()
        assert f'href="/help/{topic}/"' in content, url


def test_browser_language_is_ignored_by_default(client):
    response = client.get(reverse("guide:index"), headers={"Accept-Language": "en"})
    assert response.headers["Content-Language"] == "fi"


def test_browser_language_can_be_enabled(client, settings):
    settings.USE_BROWSER_LANGUAGE = True
    response = client.get(reverse("guide:index"), headers={"Accept-Language": "en"})
    assert response.headers["Content-Language"] == "en"
