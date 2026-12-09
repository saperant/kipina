"""Result entry in a real browser: keyboard, autosave, live score, errors."""

from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from playwright.sync_api import expect

from competitions.importer import import_backup
from competitions.models import InputValue

pytestmark = pytest.mark.django_db(transaction=True)

DATA = Path(__file__).resolve().parents[1] / "scoring" / "tests" / "data" / "fixtures"


@pytest.fixture
def entry_page(live_server, page):
    user = get_user_model().objects.create_user("judge", password="pw-For-tests-123")
    competition = import_backup(
        DATA / "tehtavan_kaava.xml.gz", name="T", slug="t", owner=user
    ).competition
    task = competition.series.first().tasks.first()
    page.goto(f"{live_server.url}/accounts/login/")
    page.fill("#id_username", "judge")
    page.fill("#id_password", "pw-For-tests-123")
    page.click("main button[type=submit]")
    page.goto(f"{live_server.url}/c/t/enter/{task.pk}/")
    yield page, task
    # Let in-flight saves finish before the database is cleaned up.
    page.wait_for_load_state("networkidle")


def grid_inputs(page):
    return page.locator("table[data-grid] tbody input:not([type=hidden])")


def test_typing_saves_and_updates_score(entry_page):
    page, task = entry_page
    first = grid_inputs(page).nth(0)
    first.focus()
    page.keyboard.type("1,5")
    page.keyboard.press("Enter")
    expect(page.locator("#entry-status")).to_contain_text("1")
    patrol = task.series.patrols.first()
    definition = task.subtasks.first().inputs.first()
    expect(page.locator("td.cell-saved").first).to_be_visible()
    assert InputValue.objects.get(patrol=patrol, definition=definition).value == "1.5"


def test_invalid_value_is_marked_and_not_saved(entry_page):
    page, task = entry_page
    first = grid_inputs(page).nth(0)
    before = first.input_value()
    first.focus()
    page.keyboard.type("xyz")
    page.keyboard.press("Enter")
    expect(page.locator("td.cell-invalid input:not([type=hidden])")).to_have_value("xyz")
    expect(page.locator("#entry-status")).to_have_class("entry-status entry-status-error")
    patrol = task.series.patrols.first()
    definition = task.subtasks.first().inputs.first()
    stored = InputValue.objects.filter(patrol=patrol, definition=definition).first()
    assert (stored.value if stored else "") in (before.replace(",", "."), before, "")


def test_navigation_continues_after_save(entry_page):
    page, _task = entry_page
    inputs = grid_inputs(page)
    inputs.nth(0).focus()
    page.keyboard.type("2")
    page.keyboard.press("ArrowDown")
    page.keyboard.type("3")
    page.keyboard.press("ArrowUp")
    # The first cell was replaced by the server's response; it is still reachable.
    expect(
        page.locator("table[data-grid] tbody tr").nth(0).locator("input:not([type=hidden])").first
    ).to_be_focused()


def test_values_saved_by_others_appear_but_not_over_my_typing(entry_page):
    page, task = entry_page
    patrols = list(task.series.patrols.all())
    definition = task.subtasks.first().inputs.first()
    inputs = grid_inputs(page)
    # I am typing in the second patrol's cell
    mine = inputs.nth(len(task.subtasks.first().inputs.all()))
    mine.focus()
    page.keyboard.type("4")
    # meanwhile someone else saves both patrols' values
    for patrol, value in ((patrols[0], "8"), (patrols[1], "9")):
        InputValue.objects.update_or_create(
            patrol=patrol, definition=definition, defaults={"value": value}
        )
    expect(inputs.nth(0)).to_have_value("8", timeout=10000)
    expect(mine).to_have_value("4")
    expect(mine).to_be_focused()


def test_enter_on_the_last_row_saves(entry_page):
    page, task = entry_page
    definition = task.subtasks.first().inputs.first()
    last_row = page.locator("table[data-grid] tbody tr").last
    number = last_row.locator("th .patrol-number").inner_text()
    last_row.locator("input:not([type=hidden])").first.focus()
    page.keyboard.type("7")
    page.keyboard.press("Enter")  # no row below: the value must still be saved
    expect(page.locator("#entry-status")).to_contain_text(number)
    page.wait_for_load_state("networkidle")
    patrol = task.series.patrols.get(number=number)
    assert InputValue.objects.get(patrol=patrol, definition=definition).value == "7"


def test_phone_header_does_not_widen_the_page(entry_page):
    page, task = entry_page
    competition = task.series.competition
    competition.name = "Joulukisa 2026"
    competition.save()
    page.set_viewport_size({"width": 360, "height": 780})
    page.reload()
    width = page.evaluate("document.documentElement.scrollWidth")
    assert width <= 360


def test_save_status_follows_typing_saving_and_failures(entry_page):
    """The always-visible save status: unsent typing, saving, saved, failed."""
    page, _task = entry_page
    status = page.locator("[data-autosave-status]")
    expect(status).to_be_visible()
    expect(status).to_have_attribute("aria-live", "polite")
    expect(status).to_have_attribute("data-state", "saved")
    expect(status).to_contain_text("Kaikki tallennettu")

    # Typed but not yet sent (still in the cell): unsaved.
    first = grid_inputs(page).nth(0)
    first.focus()
    page.keyboard.type("6")
    expect(status).to_have_attribute("data-state", "unsaved")

    # Held on its way: saving; then saved once the server answers.
    held = []
    page.route("**/cell/**", lambda route: held.append(route))
    page.keyboard.press("Enter")
    expect(status).to_have_attribute("data-state", "saving")
    expect(status).to_contain_text("Tallennetaan")
    while not held:  # let the route handler run
        page.wait_for_timeout(50)
    held[0].continue_()
    page.unroute("**/cell/**")
    expect(status).to_have_attribute("data-state", "saved")

    # A rejected value is not saved.
    second = grid_inputs(page).nth(1)
    second.focus()
    page.keyboard.press("Control+a")
    page.keyboard.type("xyz")
    page.keyboard.press("Enter")
    expect(status).to_have_attribute("data-state", "invalid")
    page.locator("td.cell-invalid input:not([type=hidden])").focus()
    page.keyboard.press("Control+a")
    page.keyboard.type("1")
    page.keyboard.press("Enter")
    expect(status).to_have_attribute("data-state", "saved")

    # The server fails: the banner and the status say so.
    page.route("**/cell/**", lambda route: route.fulfill(status=500, body="boom"))
    third = grid_inputs(page).nth(2)
    third.focus()
    page.keyboard.type("2")
    page.keyboard.press("Enter")
    expect(page.locator("#request-error")).to_be_visible()
    expect(status).to_have_attribute("data-state", "failed")
    expect(status).to_contain_text("Tallennus epäonnistui")


def test_count_check_warns_live_when_a_row_does_not_add_up(live_server, page):
    from competitions.models import (
        Competition,
        InputDefinition,
        Membership,
        Patrol,
        Role,
        Series,
        SubTask,
        Task,
    )

    user = get_user_model().objects.create_user("judge", password="pw-For-tests-123")
    competition = Competition.objects.create(name="K", slug="k", created_by=user)
    Membership.objects.create(competition=competition, user=user, role=Role.OWNER)
    series = Series.objects.create(competition=competition, name="S")
    Patrol.objects.create(series=series, number=1, name="P")
    task = Task.objects.create(series=series, number=1, name="Ensiapu", formula="ss")
    subtask = SubTask.objects.create(
        task=task, name="a", kind="pk", formula="0.5*b+c", expected_count=12
    )
    for name in "abc":
        InputDefinition.objects.create(subtask=subtask, name=name, label=name, counted=True)
    page.goto(f"{live_server.url}/accounts/login/")
    page.fill("#id_username", "judge")
    page.fill("#id_password", "pw-For-tests-123")
    page.click("main button[type=submit]")
    page.goto(f"{live_server.url}/c/k/enter/{task.pk}/")

    inputs = grid_inputs(page)
    inputs.nth(0).focus()
    for value in ("1", "4", "6"):  # 0 p, 0.5 p and 1 p items: 11, not 12
        page.keyboard.type(value)
        page.keyboard.press("Tab")
    warning = page.locator("td.counts-mismatch")
    expect(warning).to_contain_text("11")
    expect(page.locator("#check-status .badge-warn")).to_be_visible()
    inputs.nth(0).focus()
    page.keyboard.type("2")
    page.keyboard.press("Enter")
    expect(warning).to_have_count(0)
    expect(page.locator("#check-status .badge-warn")).to_have_count(0)
