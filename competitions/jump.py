"""Targets for the quick-jump switcher (Ctrl+K).

Every place a user may want to go directly is listed here, filtered by
what the visitor may access. When series, tasks and patrols are added, their
entry and result pages are added to :func:`competition_targets`, so judges can
jump straight to e.g. "Task 5 – Series A" without going through menus.
"""

from django.urls import reverse
from django.utils.translation import gettext as _

from guide.topics import TOPICS

from .access import Perm, get_access, visible_competitions
from .models import Competition

MAX_COMPETITIONS = 50


def competition_targets(request, competition, access):
    group = competition.name
    slug = competition.slug
    targets = [
        {"label": _("Competition home"), "group": group, "url": competition.get_absolute_url()}
    ]
    if access.can(Perm.MANAGE_ACCESS):
        targets += [
            {
                "label": _("Members"),
                "group": group,
                "url": reverse("competitions:members", kwargs={"slug": slug}),
            },
            {
                "label": _("Access codes"),
                "group": group,
                "url": reverse("competitions:access_codes", kwargs={"slug": slug}),
            },
        ]
    if access.can(Perm.MANAGE_COMPETITION):
        targets.append(
            {
                "label": _("Settings"),
                "group": group,
                "url": reverse("competitions:settings", kwargs={"slug": slug}),
            }
        )
    return targets


def jump_targets(request, competition_slug=None):
    targets = []
    if competition_slug:
        competition = Competition.objects.filter(slug=competition_slug).first()
        if competition:
            access = get_access(request, competition)
            if access.can(Perm.VIEW_RESULTS):
                targets += competition_targets(request, competition, access)

    competitions_group = _("Competitions")
    targets.append(
        {
            "label": _("All competitions"),
            "group": competitions_group,
            "url": reverse("competitions:list"),
        }
    )
    for competition in visible_competitions(request)[:MAX_COMPETITIONS]:
        targets.append(
            {
                "label": competition.name,
                "group": competitions_group,
                "url": competition.get_absolute_url(),
            }
        )

    help_group = _("Help")
    targets += [
        {
            "label": str(title),
            "group": help_group,
            "url": reverse("guide:topic", kwargs={"topic": slug}),
        }
        for slug, title in TOPICS.items()
    ]
    if request.user.is_authenticated:
        targets.append(
            {"label": _("Your details"), "group": _("Account"), "url": reverse("accounts:profile")}
        )
        if request.user.is_superuser:
            targets.append(
                {
                    "label": _("Maintenance"),
                    "group": _("Administration"),
                    "url": reverse("admin:maintenance"),
                }
            )
    return targets
