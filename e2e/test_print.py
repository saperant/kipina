"""Printing a large series: all columns fit the page width, rows page naturally."""

from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from competitions.importer import import_backup

pytestmark = pytest.mark.django_db(transaction=True)

DATA = Path(__file__).resolve().parents[1] / "scoring" / "tests" / "data" / "fixtures"
A4_LANDSCAPE_CONTENT_WIDTH = round(277 / 25.4 * 96)  # 297 mm minus 2 × 10 mm margins, in px


@pytest.fixture
def screen(live_server, page):
    user = get_user_model().objects.create_user("org", password="pw-For-tests-123")
    competition = import_backup(
        DATA / "kisa_b.xml.gz", name="Kisa B", slug="kisa-b", owner=user
    ).competition
    series = competition.series.get(name="Harmaa")  # 28 patrols, 24 tasks
    page.goto(f"{live_server.url}/accounts/login/")
    page.fill("#id_username", "org")
    page.fill("#id_password", "pw-For-tests-123")
    page.click("main button[type=submit]")
    page.goto(
        live_server.url
        + reverse(
            "competitions:screen_series",
            kwargs={"slug": competition.slug, "series_pk": series.pk},
        )
        + "?refresh=0"
    )
    return page


def test_wide_series_fits_page_width_and_repeats_header(screen):
    screen.set_viewport_size({"width": A4_LANDSCAPE_CONTENT_WIDTH, "height": 700})
    screen.emulate_media(media="print")
    width = screen.evaluate("document.querySelector('table').getBoundingClientRect().width")
    assert width <= A4_LANDSCAPE_CONTENT_WIDTH
    assert screen.locator("tr.print-head").is_visible()
    assert not screen.locator("header.screen").is_visible()

    pdf = screen.pdf(prefer_css_page_size=True)
    pages = pdf.count(b"/Type /Page") - pdf.count(b"/Type /Pages")
    assert pages >= 2  # 28 patrols do not fit one sheet; rows continue on the next


def test_too_wide_table_is_zoomed_to_the_page_width(screen):
    # Bigger type than the print rules give: the table no longer fits by itself.
    screen.evaluate(
        "document.getElementById('print-style').textContent +="
        " ' table { font-size: 28pt !important; }'"
    )
    screen.evaluate("window.dispatchEvent(new Event('beforeprint'))")
    zoom = float(screen.evaluate("document.querySelector('table').style.zoom") or 1)
    assert zoom < 1
    screen.set_viewport_size({"width": A4_LANDSCAPE_CONTENT_WIDTH, "height": 700})
    screen.emulate_media(media="print")
    width = screen.evaluate("document.querySelector('table').getBoundingClientRect().width")
    assert width <= A4_LANDSCAPE_CONTENT_WIDTH + 1
    screen.evaluate("window.dispatchEvent(new Event('afterprint'))")
    assert screen.evaluate("document.querySelector('table').style.zoom") == ""


@pytest.mark.parametrize("view", ["screen_all", "all_results"])
def test_every_series_starts_on_a_new_sheet(screen, live_server, view):
    """Both "Print all series" and the "All series" page (Ctrl+P) break between series."""
    screen.goto(live_server.url + reverse(f"competitions:{view}", kwargs={"slug": "kisa-b"}))
    screen.emulate_media(media="print")
    sections = "section.series" if view == "screen_all" else "section.all-results-series"
    breaks = screen.evaluate(
        f"[...document.querySelectorAll('{sections}')].map(s => getComputedStyle(s).breakBefore)"
    )
    assert len(breaks) >= 2
    assert breaks[0] != "page"  # no blank first sheet
    assert set(breaks[1:]) == {"page"}
