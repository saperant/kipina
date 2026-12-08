"""The route planner: dragging checkpoints into series and tasks into order."""

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from playwright.sync_api import expect

from competitions import checkpoints
from competitions.models import Competition, Patrol, Role, Series, Task

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def board(live_server, page):
    user = get_user_model().objects.create_user("org", password="pw-For-tests-123")
    competition = Competition.objects.create(name="Kisa", slug="kisa")
    competition.memberships.create(user=user, role=Role.OWNER)
    a = Series.objects.create(competition=competition, name="A", position=0)
    Series.objects.create(competition=competition, name="B", position=1)
    for number, name in enumerate(["Kartta", "Ensiapu", "Solmut"], 1):
        task = Task.objects.create(series=a, name=name, number=number)
        task.subtasks.create(name="a", kind="kp", formula="a").inputs.create(
            name="a", kind="piste", label="Pisteet"
        )
    Patrol.objects.create(series=a, number=1, name="P")
    checkpoints.from_existing_tasks(competition)
    page.goto(f"{live_server.url}/accounts/login/")
    page.fill("#id_username", "org")
    page.fill("#id_password", "pw-For-tests-123")
    page.click("main button[type=submit]")
    page.goto(live_server.url + reverse("competitions:plan", kwargs={"slug": "kisa"}))
    return competition


def saved(page, action):
    """Run ``action`` and wait until the server has saved and the board is redrawn.

    The live server shares the in-memory test database connection with this
    thread, so the database is read only after the request has finished."""
    with page.expect_response(lambda r: r.request.method == "POST" and "/plan/" in r.url):
        action()
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(300)
    expect(page.locator("[data-autosave-status]")).to_have_attribute("data-state", "saved")


def drag(page, source, target, below=False):
    """Drag with real mouse moves (SortableJS listens to pointer events)."""
    a, b = source.bounding_box(), target.bounding_box()

    def move():
        page.mouse.move(a["x"] + 15, a["y"] + a["height"] / 2)
        page.mouse.down()
        page.mouse.move(a["x"] + 20, a["y"] + a["height"] / 2 + 4, steps=4)
        y = b["y"] + (b["height"] - 3 if below else 4)
        page.mouse.move(b["x"] + 20, y, steps=20)
        for dy in (1, 2, 3):  # after each reorder's animation, Sortable looks again
            page.wait_for_timeout(250)
            page.mouse.move(b["x"] + 21, y + dy, steps=2)
        page.mouse.up()

    saved(page, move)


def names(page, series_index):
    column = page.locator("[data-series]").nth(series_index)
    return column.locator(".plan-name").all_inner_texts()


def test_drag_checkpoint_into_series_and_reorder(page, board):
    assert names(page, 0) == ["Kartta", "Ensiapu", "Solmut"]
    assert names(page, 1) == []
    b = Series.objects.get(name="B")

    palette = page.locator("[data-palette] .plan-card")
    drag(page, palette.nth(1), page.locator("[data-series]").nth(1))
    assert names(page, 1) == ["Ensiapu"]
    assert [t.name for t in b.tasks.all()] == ["Ensiapu"]

    drag(page, palette.nth(0), page.locator("[data-series]").nth(1).locator(".plan-card").first)
    assert [(t.number, t.name) for t in b.tasks.all()] == [(1, "Kartta"), (2, "Ensiapu")]

    # reorder series A: Kartta last
    column = page.locator("[data-series]").first
    drag(page, column.locator(".plan-card").first, column.locator(".plan-card").nth(2), below=True)
    a = Series.objects.get(name="A")
    assert [t.name for t in a.tasks.all()] == ["Ensiapu", "Solmut", "Kartta"]
    assert names(page, 0) == ["Ensiapu", "Solmut", "Kartta"]


def test_drag_back_to_palette_removes_or_hides(page, board):
    a = Series.objects.get(name="A")
    kartta = a.tasks.get(name="Kartta")
    definition = kartta.subtasks.get().inputs.get()
    definition.values.create(patrol=a.patrols.get(), value="5")
    page.reload()
    column = page.locator("[data-series]").first
    drag(page, column.locator(".plan-card", has_text="Solmut"), page.locator("[data-palette]"))
    assert not Task.all_objects.filter(name="Solmut", series=a).exists()  # no results: deleted
    column = page.locator("[data-series]").first
    drag(page, column.locator(".plan-card", has_text="Kartta"), page.locator("[data-palette]"))
    kartta.refresh_from_db()
    assert kartta.hidden and kartta.number == 1  # results: hidden in its place
    assert page.locator(".message").first.is_visible()
    hidden = page.locator("[data-series] .plan-card-hidden")
    assert hidden.locator(".task-number").inner_text() == "1."
    # back into use with its button
    hidden.hover()  # with a mouse, the buttons appear on hover
    saved(page, hidden.locator("button[value=show]").click)
    kartta.refresh_from_db()
    assert not kartta.hidden and kartta.number == 1


def test_keyboard_buttons_reorder(page, board):
    column = page.locator("[data-series]").first
    column.locator(".plan-card").first.locator("button[value=down]").focus()
    saved(page, lambda: page.keyboard.press("Enter"))
    assert names(page, 0) == ["Ensiapu", "Kartta", "Solmut"]
