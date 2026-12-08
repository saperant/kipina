"""Targets for the quick-jump switcher (Ctrl+K).

Every place a user may want to go directly is listed here, filtered by
what the visitor may access: competitions, each series' results, patrols and
tasks, management pages and help. When result entry exists, its per-task
pages belong here too, so judges can jump straight to "Series A – task 5".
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
    if access.can(Perm.ENTER_RESULTS):
        targets.append(
            {
                "label": _("Enter results"),
                "group": group,
                "url": reverse("competitions:entry_index", kwargs={"slug": slug}),
            }
        )
        targets.append(
            {
                "label": _("Progress of result entry"),
                "group": group,
                "url": reverse("competitions:progress", kwargs={"slug": slug}),
            }
        )
    if access.can(Perm.EDIT_SETUP):
        for name, label in (("checkpoint_list", _("Checkpoints")), ("plan", _("Route planner"))):
            url = reverse(f"competitions:{name}", kwargs={"slug": slug})
            targets.append({"label": label, "group": group, "url": url})
    for series in competition.series.prefetch_related("tasks"):
        for page, label in (
            ("series_results", _("results")),
            ("series_patrols", _("patrols")),
            ("series_tasks", _("tasks")),
        ):
            url = reverse(f"competitions:{page}", kwargs={"slug": slug, "series_pk": series.pk})
            targets.append({"label": f"{series.name} – {label}", "group": group, "url": url})
        if access.can(Perm.ENTER_RESULTS):
            for task in series.tasks.all():
                if not access.can_enter_task(task):
                    continue
                url = reverse("competitions:task_entry", kwargs={"slug": slug, "task_pk": task.pk})
                label = _("enter results")
                targets.append(
                    {
                        "label": f"{series.name} – {task.number}. {task.name} ({label})",
                        "group": group,
                        "url": url,
                    }
                )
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
    if access.can(Perm.EDIT_SETUP):
        targets.append(
            {
                "label": _("Competition definition"),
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
