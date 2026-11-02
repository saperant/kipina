"""Browser tests for keyboard navigation (grid.js, jump.js, help panel)."""

import pytest
from playwright.sync_api import expect

from competitions.models import Competition

pytestmark = pytest.mark.django_db(transaction=True)


def cell(page, name):
    return page.get_by_label(name, exact=True)


@pytest.fixture
def grid(live_server, page):
    page.goto(f"{live_server.url}/help/keyboard/")
    cell(page, "1 a").focus()
    return page


def test_arrows_enter_and_tab_move_between_cells(grid):
    page = grid
    page.keyboard.press("ArrowRight")
    expect(cell(page, "1 b")).to_be_focused()
    page.keyboard.press("ArrowDown")
    expect(cell(page, "2 b")).to_be_focused()
    page.keyboard.press("Enter")
    expect(cell(page, "3 b")).to_be_focused()
    page.keyboard.press("Shift+Enter")
    expect(cell(page, "2 b")).to_be_focused()
    page.keyboard.press("ArrowLeft")
    expect(cell(page, "2 a")).to_be_focused()
    page.keyboard.press("ArrowUp")
    expect(cell(page, "1 a")).to_be_focused()
    # Tab wraps from the end of a row to the start of the next one.
    cell(page, "1 c").focus()
    page.keyboard.press("Tab")
    expect(cell(page, "2 a")).to_be_focused()
    page.keyboard.press("Shift+Tab")
    expect(cell(page, "1 c")).to_be_focused()


def test_typing_enters_edit_mode_where_left_right_move_the_caret(grid):
    page = grid
    page.keyboard.type("12")
    page.keyboard.press("ArrowLeft")
    expect(cell(page, "1 a")).to_be_focused()
    page.keyboard.press("ArrowDown")
    expect(cell(page, "2 a")).to_be_focused()
    expect(cell(page, "1 a")).to_have_value("12")
    # Arriving in a cell selects its value: typing replaces it.
    page.keyboard.press("ArrowUp")
    page.keyboard.type("7")
    expect(cell(page, "1 a")).to_have_value("7")


def test_escape_undoes_changes_to_the_cell(grid):
    page = grid
    page.keyboard.type("5")
    page.keyboard.press("Enter")
    page.keyboard.press("ArrowUp")
    page.keyboard.type("99")
    page.keyboard.press("Escape")
    expect(cell(page, "1 a")).to_have_value("5")


def test_f2_toggles_edit_mode(grid):
    page = grid
    page.keyboard.press("F2")
    page.keyboard.press("ArrowRight")
    expect(cell(page, "1 a")).to_be_focused()
    page.keyboard.press("F2")
    page.keyboard.press("ArrowRight")
    expect(cell(page, "1 b")).to_be_focused()


def test_jumps_to_edges(grid):
    page = grid
    page.keyboard.press("Control+ArrowDown")
    expect(cell(page, "5 a")).to_be_focused()
    page.keyboard.press("End")
    expect(cell(page, "5 c")).to_be_focused()
    page.keyboard.press("Control+Home")
    expect(cell(page, "1 a")).to_be_focused()
    page.keyboard.press("Control+End")
    expect(cell(page, "5 c")).to_be_focused()
    page.keyboard.press("Home")
    expect(cell(page, "5 a")).to_be_focused()
    page.keyboard.press("PageUp")
    expect(cell(page, "1 a")).to_be_focused()


def test_enter_in_last_row_does_not_submit_or_leave(grid):
    page = grid
    cell(page, "5 a").focus()
    page.keyboard.press("Enter")
    expect(cell(page, "5 a")).to_be_focused()


def test_quick_jump_finds_a_competition(live_server, page):
    Competition.objects.create(name="Kide 25", slug="kide25", results_public=True)
    Competition.objects.create(name="Vanha reissaaja", slug="vr", results_public=True)
    page.goto(f"{live_server.url}/")
    page.keyboard.press("Control+k")
    dialog = page.locator("#jump-dialog")
    expect(dialog).to_be_visible()
    page.keyboard.type("reiss")
    expect(dialog.get_by_role("option")).to_have_count(1)
    page.keyboard.press("Enter")
    expect(page).to_have_url(f"{live_server.url}/c/vr/")


def test_slash_opens_quick_jump_and_escape_closes(live_server, page):
    page.goto(f"{live_server.url}/")
    page.keyboard.press("/")
    expect(page.locator("#jump-dialog")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator("#jump-dialog")).to_be_hidden()


def test_question_mark_opens_contextual_help(live_server, page):
    page.goto(f"{live_server.url}/accounts/login/")
    page.evaluate("document.activeElement.blur()")
    page.keyboard.press("?")
    panel = page.locator("#help-panel")
    expect(panel).to_be_visible()
    expect(panel).to_contain_text("Kirjautuminen")
    page.keyboard.press("Escape")
    expect(panel).to_be_hidden()


def test_theme_switch_toggles_and_is_remembered(live_server, page):
    page.goto(f"{live_server.url}/accounts/login/")
    html = page.locator("html")
    page.emulate_media(color_scheme="light")
    page.click("[data-theme-switch]")
    assert html.get_attribute("data-theme") == "dark"
    page.reload()
    assert html.get_attribute("data-theme") == "dark"
    page.click("[data-theme-switch]")
    assert html.get_attribute("data-theme") == "light"


def test_theme_switch_shows_the_mode_in_use(live_server, page):
    page.emulate_media(color_scheme="dark")  # no choice made: the system's mode
    page.goto(f"{live_server.url}/accounts/login/")
    switch = page.locator("[data-theme-switch]")
    assert switch.get_attribute("aria-checked") == "true"
    knob = page.locator(".theme-knob")
    dark_x = knob.bounding_box()["x"]
    switch.click()
    assert switch.get_attribute("aria-checked") == "false"
    page.wait_for_timeout(300)  # knob slides
    assert knob.bounding_box()["x"] < dark_x
