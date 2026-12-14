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


def test_dragging_to_the_right_edge_scrolls_to_far_series(page, board):
    """Many series: the templates stay in place while the series scroll."""
    for position in range(2, 12):
        Series.objects.create(competition=board, name=f"S{position}", position=position)
    page.set_viewport_size({"width": 1000, "height": 800})
    page.reload()
    grid = page.locator(".plan-grid")
    assert grid.evaluate("g => g.scrollWidth > g.clientWidth")
    last = page.locator("[data-series]").last
    assert not last.is_visible() or last.bounding_box()["x"] > 1000
    card = page.locator("[data-palette] .plan-card").nth(2)
    a = card.bounding_box()

    def move():
        page.mouse.move(a["x"] + 15, a["y"] + a["height"] / 2)
        page.mouse.down()
        page.mouse.move(a["x"] + 25, a["y"] + a["height"] / 2 + 4, steps=4)
        # beyond the board, in the window's margin: still scrolls
        page.mouse.move(995, a["y"] + 30, steps=15)
        for i in range(60):
            page.wait_for_timeout(50)
            page.mouse.move(995 - i % 2, a["y"] + 30)
            if grid.evaluate("g => g.scrollLeft + g.clientWidth >= g.scrollWidth - 1"):
                break
        b = last.bounding_box()
        assert b["x"] + b["width"] <= 1000  # the last series is now in sight
        for dy in (0, 1, 2, 3):
            page.mouse.move(b["x"] + 20 + dy, b["y"] + 40 + dy, steps=3)
            page.wait_for_timeout(150)
        page.mouse.up()

    saved(page, move)
    # the templates stayed in place, and the redrawn board kept its position
    assert page.locator("[data-palette]").bounding_box()["x"] < 100
    assert grid.evaluate("g => g.scrollLeft") > 0
    bar = page.locator("[data-plan-scrollbar]")
    assert bar.evaluate("b => b.scrollLeft") == grid.evaluate("g => g.scrollLeft")
    assert [t.name for t in Series.objects.get(name="S11").tasks.all()] == ["Solmut"]


def test_failed_save_leaves_links_usable(page, board):
    """A drag whose save fails must not leave the board dimmed and unclickable."""
    page.route(
        "**/plan/",
        lambda route: (
            route.fulfill(status=500, body="error")
            if route.request.method == "POST"
            else route.continue_()
        ),
    )
    palette = page.locator("[data-palette] .plan-card")
    a, b = palette.nth(1).bounding_box(), page.locator("[data-series]").nth(1).bounding_box()
    with page.expect_response(lambda r: r.request.method == "POST" and "/plan/" in r.url):
        page.mouse.move(a["x"] + 15, a["y"] + a["height"] / 2)
        page.mouse.down()
        page.mouse.move(a["x"] + 20, a["y"] + a["height"] / 2 + 4, steps=4)
        page.mouse.move(b["x"] + 20, b["y"] + 4, steps=20)
        page.wait_for_timeout(250)
        page.mouse.move(b["x"] + 21, b["y"] + 5, steps=2)
        page.mouse.up()
    expect(page.locator("#request-error")).to_be_visible()
    expect(page.locator("#plan-board.plan-saving")).to_have_count(0)
    # the board is drawn again as the server has it: nothing was added
    expect(page.locator("[data-series]").nth(1).locator(".plan-card")).to_have_count(0)
    page.unroute("**/plan/")
    kartta = Task.objects.get(name="Kartta")
    with page.expect_navigation():
        page.locator("[data-series] .plan-name", has_text="Kartta").click()
    assert page.url.endswith(
        reverse("competitions:task_edit", kwargs={"slug": "kisa", "task_pk": kartta.pk})
    )


def test_scrollbar_is_above_the_series(page, board):
    for position in range(2, 12):
        Series.objects.create(competition=board, name=f"S{position}", position=position)
    page.set_viewport_size({"width": 1000, "height": 800})
    page.reload()
    bar = page.locator("[data-plan-scrollbar]")
    grid = page.locator(".plan-grid")
    expect(bar).to_be_visible()
    assert bar.bounding_box()["y"] < grid.bounding_box()["y"]
    # the board's own scrollbar (below) is hidden
    assert grid.evaluate("g => g.offsetHeight - g.clientHeight") == 0
    bar.evaluate("b => { b.scrollLeft = 400; }")
    expect(grid).to_have_js_property("scrollLeft", 400)
    grid.evaluate("g => { g.scrollLeft = 100; }")
    expect(bar).to_have_js_property("scrollLeft", 100)


def test_no_scrollbar_when_the_series_fit(page, board):
    expect(page.locator("[data-plan-scrollbar]")).to_be_hidden()
