import re
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone, translation

from accounts.models import Invitation
from competitions.models import AccessCode, Competition, Membership, Role, Series

pytestmark = pytest.mark.django_db


def url(name, competition, **kwargs):
    return reverse(f"competitions:{name}", kwargs={"slug": competition.slug, **kwargs})


def test_create_competition_makes_creator_owner(client, settings, user):
    settings.SIGNUP_MODE = "open"
    client.force_login(user)
    response = client.post(
        reverse("competitions:create"),
        {"name": "Kevätkisa", "slug": "kevatkisa", "scoring_rules": "new"},
    )
    assert response.status_code == 302
    competition = Competition.objects.get(slug="kevatkisa")
    assert Membership.objects.get(competition=competition).role == Role.OWNER
    assert competition.scoring_rules == "new"


def test_invite_mode_requires_permission_to_create(client, settings, user):
    settings.SIGNUP_MODE = "invite"
    client.force_login(user)
    assert client.get(reverse("competitions:create")).status_code == 403


def test_owner_adds_existing_user_by_username(client, competition, user):
    client.force_login(competition.created_by)
    client.post(url("members", competition), {"identifier": "alice", "role": "judge"})
    assert Membership.objects.get(user=user).role == Role.JUDGE


def test_unknown_email_creates_invitation(client, settings, competition, mailoutbox):
    settings.EMAIL_ENABLED = True
    client.force_login(competition.created_by)
    response = client.post(
        url("members", competition), {"identifier": "new@example.com", "role": "organiser"}
    )
    assert response.status_code == 200
    invitation = Invitation.objects.get()
    assert (invitation.competition, invitation.role) == (competition, "organiser")
    assert len(mailoutbox) == 1


def test_unknown_username_is_an_error(client, competition):
    client.force_login(competition.created_by)
    response = client.post(url("members", competition), {"identifier": "ghost", "role": "judge"})
    assert response.context["form"].errors
    assert not Invitation.objects.exists()


def test_organiser_cannot_grant_organiser(client, competition, member, user):
    client.force_login(member(Role.ORGANISER))
    response = client.post(
        url("members", competition), {"identifier": "alice", "role": "organiser"}
    )
    assert "role" in response.context["form"].errors
    assert not Membership.objects.filter(user=user).exists()


def test_organiser_cannot_change_or_remove_owner(client, competition, member):
    client.force_login(member(Role.ORGANISER))
    owner_membership = Membership.objects.get(role=Role.OWNER)
    assert (
        client.post(
            url("member_change_role", competition, pk=owner_membership.pk), {"role": "viewer"}
        ).status_code
        == 403
    )
    assert client.post(url("member_remove", competition, pk=owner_membership.pk)).status_code == 403


def test_member_cannot_change_own_role(client, competition):
    client.force_login(competition.created_by)
    own = Membership.objects.get(user=competition.created_by)
    response = client.post(url("member_change_role", competition, pk=own.pk), {"role": "viewer"})
    assert response.status_code == 403


def test_owner_changes_role_and_removes(client, competition, member):
    judge = member(Role.JUDGE)
    membership = Membership.objects.get(user=judge)
    client.force_login(competition.created_by)
    client.post(url("member_change_role", competition, pk=membership.pk), {"role": "viewer"})
    membership.refresh_from_db()
    assert membership.role == Role.VIEWER
    client.post(url("member_remove", competition, pk=membership.pk))
    assert not Membership.objects.filter(pk=membership.pk).exists()


def test_judge_cannot_manage_members(client, competition, member):
    client.force_login(member(Role.JUDGE))
    assert client.get(url("members", competition)).status_code == 403
    assert client.get(url("access_codes", competition)).status_code == 403


def test_last_owner_cannot_leave(client, competition, member):
    client.force_login(competition.created_by)
    client.post(url("leave", competition))
    assert Membership.objects.filter(user=competition.created_by).exists()
    member(Role.OWNER, username="second")
    client.post(url("leave", competition))
    assert not Membership.objects.filter(user=competition.created_by).exists()


def test_delete_requires_typing_the_slug(client, competition):
    client.force_login(competition.created_by)
    client.post(url("delete", competition), {"confirm_slug": "wrong"})
    assert Competition.objects.filter(pk=competition.pk).exists()
    client.post(url("delete", competition), {"confirm_slug": competition.slug})
    assert not Competition.objects.filter(pk=competition.pk).exists()


def test_organiser_cannot_change_basic_settings(client, competition, member):
    client.force_login(member(Role.ORGANISER))
    assert client.get(url("settings", competition)).context["basic_form"] is None
    response = client.post(
        url("settings", competition),
        {"section": "basic", "basic-name": "X", "basic-slug": competition.slug},
    )
    assert response.status_code == 403
    competition.refresh_from_db()
    assert competition.name == "Kide 25"


# --- Access codes -----------------------------------------------------------


def test_create_code_shows_it_once_and_stores_only_hash(client, competition):
    client.force_login(competition.created_by)
    response = client.post(url("access_codes", competition), {"label": "Rasti 3", "role": "judge"})
    code = response.context["created"]["code"]
    assert code in response.content.decode()
    stored = AccessCode.objects.get()
    assert code.replace("-", "") not in stored.code_hash
    assert code not in client.get(url("access_codes", competition)).content.decode()


@pytest.mark.parametrize("transform", [str, str.lower, lambda c: c.replace("-", " ")])
def test_redeem_code_grants_access(client, competition, transform):
    _, code = AccessCode.create(competition=competition, label="Rasti 3", role=Role.JUDGE)
    detail = url("detail", competition)
    assert client.get(detail).status_code == 302
    response = client.post(reverse("competitions:redeem_code"), {"code": transform(code)})
    assert response.url == detail
    assert client.get(detail).status_code == 200


def test_redeem_link_prefills_code(client, competition):
    _, code = AccessCode.create(competition=competition, label="x")
    response = client.get(reverse("competitions:redeem_code_link", kwargs={"code": code}))
    assert response.context["form"].initial["code"] == code
    # Opening the link alone does not grant access.
    assert client.get(url("detail", competition)).status_code == 302


def test_invalid_code_is_rejected(client):
    response = client.post(reverse("competitions:redeem_code"), {"code": "AAAA-BBBB-CCCC"})
    assert response.context["form"].errors


def test_revoking_code_ends_access_immediately(client, competition):
    code_obj, code = AccessCode.create(competition=competition, label="x")
    client.post(reverse("competitions:redeem_code"), {"code": code})
    assert client.get(url("detail", competition)).status_code == 200
    AccessCode.objects.filter(pk=code_obj.pk).update(revoked_at=timezone.now())
    assert client.get(url("detail", competition)).status_code == 302


def test_expired_code_cannot_be_redeemed(client, competition):
    _, code = AccessCode.create(
        competition=competition, label="x", expires_at=timezone.now() - timedelta(seconds=1)
    )
    response = client.post(reverse("competitions:redeem_code"), {"code": code})
    assert response.context["form"].errors


def test_owner_revokes_code(client, competition):
    code_obj, _ = AccessCode.create(competition=competition, label="x")
    client.force_login(competition.created_by)
    client.post(url("access_code_revoke", competition, pk=code_obj.pk))
    code_obj.refresh_from_db()
    assert code_obj.revoked_at is not None


def test_forget_codes(client, competition):
    _, code = AccessCode.create(competition=competition, label="x")
    client.post(reverse("competitions:redeem_code"), {"code": code})
    client.post(reverse("competitions:forget_codes"))
    assert client.get(url("detail", competition)).status_code == 302


def test_email_address_finds_the_user_with_that_email_first(client, competition, make_user):
    """An older username that looks like an email must not take its owner's place."""
    make_user("vic@example.com")
    real = make_user("vic", email="vic@example.com")
    client.force_login(competition.created_by)
    client.post(url("members", competition), {"identifier": "vic@example.com", "role": "judge"})
    assert list(competition.memberships.values_list("user", flat=True).exclude(role="owner")) == [
        real.pk
    ]


def test_owner_cannot_change_own_role_through_the_add_form(client, competition):
    owner = competition.created_by
    client.force_login(owner)
    client.post(url("members", competition), {"identifier": owner.username, "role": "judge"})
    assert Membership.objects.get(competition=competition, user=owner).role == Role.OWNER


# --- Home page menu ----------------------------------------------------------


def menu_links(client, competition):
    """The hrefs of the main menu and of the secondary links, in page order."""
    html = client.get(competition.get_absolute_url()).content.decode()
    main = html[html.index('class="actions-bar main-actions"') :]
    main, _sep, rest = main.partition("</nav>")
    return re.findall(r'href="([^"]+)"', main), re.findall(r'href="([^"]+)"', rest)


def test_home_menu_order_for_owner(client, competition):
    Series.objects.create(competition=competition, name="A")
    client.force_login(competition.created_by)
    main, rest = menu_links(client, competition)
    assert main == [
        url(name, competition)
        for name in (
            "entry_index",
            "series_create",
            "checkpoint_list",
            "plan",
            "patrol_import",
            "progress",
            "result_views",
            "settings",
        )
    ]
    for name in ("rankings", "backup", "members", "access_codes"):
        assert url(name, competition) in rest
    assert rest.index(url("rankings", competition)) < rest.index(url("members", competition))


def test_home_menu_follows_permissions(client, competition, member):
    Series.objects.create(competition=competition, name="A")
    client.force_login(member(Role.JUDGE))
    main, rest = menu_links(client, competition)
    assert main == [url(n, competition) for n in ("entry_index", "progress", "result_views")]
    assert url("settings", competition) not in rest
    assert url("members", competition) not in rest


def test_home_menu_labels_in_finnish(client, competition):
    Series.objects.create(competition=competition, name="A")
    client.force_login(competition.created_by)
    with translation.override("fi"):
        html = client.get(competition.get_absolute_url(), HTTP_ACCEPT_LANGUAGE="fi").content
    html = html.decode()
    labels = [
        "Syötä tuloksia",
        "Uusi sarja",
        ">Uusi tehtävä</a>",
        ">Tehtäväjärjestys</a>",
        "Tuo vartiot",
        "Laskennan tilanne",
        "Kisan määrittely",
    ]
    positions = [html.index(label) for label in labels]
    assert positions == sorted(positions)
    # Jäpi's feedback: no old names in brackets.
    assert "(rastit)" not in html
    assert "(reittisuunnittelu)" not in html


def test_new_task_and_task_order_pages_are_titled_as_in_the_menu(client, competition):
    Series.objects.create(competition=competition, name="A")
    client.force_login(competition.created_by)
    with translation.override("fi"):
        for name, title in (("checkpoint_list", "Uusi tehtävä"), ("plan", "Tehtäväjärjestys")):
            html = client.get(url(name, competition), HTTP_ACCEPT_LANGUAGE="fi").content.decode()
            assert f"<h1>{title}</h1>" in html
            assert f"<title>{title} – " in html


def test_autosave_status_is_translated_and_live():
    """The shared save status of the autosaving pages (see docs/ui.md)."""
    from django.template.loader import render_to_string

    with translation.override("fi"):
        html = render_to_string("competitions/_autosave_status.html")
    assert 'aria-live="polite"' in html
    assert "Tallentuu automaattisesti" in html
    assert "Kaikki tallennettu" in html
    assert "Tallennetaan…" in html
    assert "Tallennus epäonnistui" in html
