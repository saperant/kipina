import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from playwright.sync_api import expect

from competitions.models import Competition, Role, Series

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def series(live_server, page):
    user = get_user_model().objects.create_user("org", password="pw-For-tests-123")
    competition = Competition.objects.create(name="Kisa", slug="kisa")
    competition.memberships.create(user=user, role=Role.OWNER)
    page.goto(f"{live_server.url}/accounts/login/")
    page.fill("#id_username", "org")
    page.fill("#id_password", "pw-For-tests-123")
    page.click("main button[type=submit]")
    return Series.objects.create(competition=competition, name="Sarja")


def test_type_choice_shows_its_fields(page, live_server, series):
    page.goto(
        live_server.url
        + reverse(
            "competitions:task_create",
            kwargs={"slug": series.competition.slug, "series_pk": series.pk},
        )
    )
    points = page.locator("input[name='s0-points']")
    second_input = page.locator("input[name='s0-i1-label']")
    assert not points.is_visible()  # "points entered directly"
    assert not second_input.is_visible()
    page.select_option("select[name='s0-kind']", "ala")
    assert points.is_visible()
    assert second_input.is_visible()
    assert not page.locator("input[name='s0-best_value']").is_visible()
    page.check("input[name='s0-best_mode'][value='fixed']")
    assert page.locator("input[name='s0-best_value']").get_attribute("placeholder") == "h:mm:ss"
    assert page.locator("input[name='s0-best_value']").is_visible()


def test_time_limit_shows_its_fields(page, live_server, series):
    page.goto(
        live_server.url
        + reverse(
            "competitions:task_create",
            kwargs={"slug": series.competition.slug, "series_pk": series.pk},
        )
    )
    allowed = page.locator("input[name='s0-allowed_time']")
    finish = page.locator("input[name='s0-t1-label']")
    assert not allowed.is_visible()
    page.check("input[name='s0-time_limit']")
    assert allowed.is_visible()
    assert not finish.is_visible()
    page.check("input[name='s0-time_mode'][value='start_end']")
    assert finish.is_visible()
    page.check("input[name='s0-time_mode'][value='overtime']")
    assert not allowed.is_visible()
    assert page.locator("input[name='s0-zero_overtime']").is_visible()
    # Target time: the time limit alone, with points and no other inputs.
    page.select_option("select[name='s0-kind']", "ta")
    assert not page.locator("input[name='s0-time_limit']").is_visible()
    assert page.locator("input[name='s0-zero_overtime']").is_visible()
    assert page.locator("input[name='s0-points']").is_visible()
    assert not page.locator("input[name='s0-i0-label']").is_visible()
    assert not page.locator("input[name='s0-best_value']").is_visible()


def test_formula_brackets_are_coloured_by_depth(page, live_server, series):
    page.goto(
        live_server.url
        + reverse(
            "competitions:task_create",
            kwargs={"slug": series.competition.slug, "series_pk": series.pk},
        )
    )
    page.select_option("select[name='s0-kind']", "pk")
    field = page.locator("textarea[name='s0-formula']")
    field.fill("max([a, min(b, .c)]) + (d")
    mirror = page.locator(".formula-edit:has(textarea[name='s0-formula']) .formula-hl")
    depth = mirror.locator(".f-b").evaluate_all("els => els.map(e => e.textContent + e.className)")
    assert depth[:6] == [
        "(f-b f-d0",
        "[f-b f-d1",
        "(f-b f-d2",
        ")f-b f-d2",
        "]f-b f-d1",
        ")f-b f-d0",
    ]
    assert mirror.locator(".f-fn.f-d2").text_content() == "min"
    assert mirror.locator(".f-bad").text_content() == "("  # never closed
    assert mirror.locator("b.f-var").all_text_contents() == ["a", "b", ".c", "d"]

    field.press("Home")
    for _ in range(len("max([a, min(b, .c)")):
        field.press("ArrowRight")
    assert mirror.locator(".f-match").all_text_contents() == ["(", ")"]

    # 0,2 typed for 0.2: commas outside a call or a list are red, others not
    field.fill("max(a, 0)*0,2+(b*0,25)+min([a,b])")
    assert mirror.locator(".f-bad").all_text_contents() == [",", ","]


def test_parameter_names_are_not_variables(page, live_server, series):
    page.goto(
        live_server.url
        + reverse(
            "competitions:task_create",
            kwargs={"slug": series.competition.slug, "series_pk": series.pk},
        )
    )
    page.select_option("select[name='s0-kind']", "custom")
    page.locator("textarea[name='s0-parameters']").fill("raja = 10")
    page.locator("textarea[name='s0-formula']").fill("min(a, raja)")
    mirror = page.locator(".formula-edit:has(textarea[name='s0-formula']) .formula-hl")
    assert mirror.locator(".f-param").all_text_contents() == ["raja"]
    assert mirror.locator(".f-var").all_text_contents() == ["a"]


def test_read_only_formulas_are_highlighted(page, live_server, series):
    page.goto(f"{live_server.url}/help/")
    page.set_content(
        '<code class="formula" data-parameters="raja">min(a, raja)</code>'
        f'<script src="{live_server.url}/static/js/formula.js"></script>'
    )
    code = page.locator("code.formula")
    assert code.locator(".f-param").all_text_contents() == ["raja"]
    assert code.locator(".f-fn").all_text_contents() == ["min"]


def test_short_name_counter_warns_above_the_recommendation(page, live_server, series):
    page.goto(
        live_server.url
        + reverse(
            "competitions:task_create",
            kwargs={"slug": series.competition.slug, "series_pk": series.pk},
        )
    )
    counter = page.locator("#id_short_name-count")
    expect(counter).to_have_text("0/10")
    page.fill("#id_short_name", "Ä-ty")
    expect(counter).to_have_text("4/10")
    expect(counter).not_to_have_class("char-count char-count-over")
    page.fill("#id_short_name", "Ensiapukilpailu")
    expect(counter).to_contain_text("15/10")
    expect(counter).to_have_class("char-count char-count-over")


def test_mouse_wheel_does_not_change_a_number_field(page, live_server, series):
    page.goto(
        live_server.url
        + reverse(
            "competitions:task_create",
            kwargs={"slug": series.competition.slug, "series_pk": series.pk},
        )
    )
    page.select_option("select[name='s0-kind']", "pk")
    expected = page.locator("input[name='s0-expected_count']")
    expected.scroll_into_view_if_needed()
    expected.fill("12")
    expected.focus()
    box = expected.bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    for _ in range(3):
        page.mouse.wheel(0, -100)
        page.mouse.wheel(0, 100)
    expect(expected).to_have_value("12")
    expect(expected).not_to_be_focused()
