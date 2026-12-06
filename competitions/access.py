"""Who may do what in a competition.

Every permission check for competition data goes through :func:`get_access`.
A visitor's role in a competition is the strongest of:

* their :class:`~competitions.models.Membership` (logged-in users),
* owner, if they are a superuser (site administrator),
* any :class:`~competitions.models.AccessCode` redeemed in this browser session,
* viewer, if the competition's results are public (also anonymous visitors).

Roles map to permissions in :data:`ROLE_PERMISSIONS`. Views should check
permissions (``access.can(Perm.ENTER_RESULTS)``), never roles directly.
"""

from dataclasses import dataclass, field
from datetime import timedelta
from enum import StrEnum

from django.utils import timezone

from .models import AccessCode, Competition, Membership, Role

SESSION_KEY = "kipina_access_codes"

# Higher number = more powerful.
ROLE_RANK = {Role.VIEWER: 1, Role.JUDGE: 2, Role.ORGANISER: 3, Role.OWNER: 4}


class Perm(StrEnum):
    VIEW_RESULTS = "view_results"
    ENTER_RESULTS = "enter_results"
    EDIT_SETUP = "edit_setup"  # series, patrols, tasks, formulas
    MANAGE_ACCESS = "manage_access"  # members, invitations, access codes
    MANAGE_COMPETITION = "manage_competition"  # settings, delete, replace


ROLE_PERMISSIONS = {
    Role.OWNER: frozenset(Perm),
    Role.ORGANISER: frozenset(
        {Perm.VIEW_RESULTS, Perm.ENTER_RESULTS, Perm.EDIT_SETUP, Perm.MANAGE_ACCESS}
    ),
    Role.JUDGE: frozenset({Perm.VIEW_RESULTS, Perm.ENTER_RESULTS}),
    Role.VIEWER: frozenset({Perm.VIEW_RESULTS}),
}

# Roles a member with MANAGE_ACCESS may grant (and revoke). Organisers can
# bring in judges and viewers but cannot create other organisers or owners.
ASSIGNABLE_ROLES = {
    Role.OWNER: [Role.OWNER, Role.ORGANISER, Role.JUDGE, Role.VIEWER],
    Role.ORGANISER: [Role.JUDGE, Role.VIEWER],
}

_TOUCH_INTERVAL = timedelta(minutes=5)


def strongest(roles):
    roles = [r for r in roles if r]
    return max(roles, key=lambda r: ROLE_RANK[Role(r)], default=None)


@dataclass
class Access:
    competition: Competition
    role: Role | None
    membership: Membership | None = None
    access_codes: list[AccessCode] = field(default_factory=list)
    member_role: Role | None = None  # from membership or superuser status only
    # Tasks a judge membership is limited to; None = no limit (or no membership).
    member_tasks: frozenset[int] | None = None

    @property
    def permissions(self):
        return ROLE_PERMISSIONS.get(self.role, frozenset())

    def can(self, perm: Perm) -> bool:
        return perm in self.permissions

    @property
    def assignable_roles(self):
        if not self.can(Perm.MANAGE_ACCESS):
            return []
        return ASSIGNABLE_ROLES.get(self.role, [])

    def can_assign(self, role) -> bool:
        return role in self.assignable_roles

    def can_enter_task(self, task) -> bool:
        """May results be entered for this task?

        Judge memberships and access codes may be limited to some tasks:
        they then allow entry for those only. The visitor may enter a task
        if any of their membership or codes allows it, so a limited judge
        who also redeems an unlimited code may enter every task. Organisers,
        owners and superusers are never limited.
        """
        if not self.can(Perm.ENTER_RESULTS):
            return False
        member_may_enter = (
            self.member_role and Perm.ENTER_RESULTS in ROLE_PERMISSIONS[self.member_role]
        )
        if member_may_enter and (self.member_tasks is None or task.pk in self.member_tasks):
            return True
        for code in self.access_codes:
            if Perm.ENTER_RESULTS not in ROLE_PERMISSIONS.get(Role(code.role), ()):
                continue
            task_ids = {t.pk for t in code.tasks.all()}
            if not task_ids or task.pk in task_ids:
                return True
        return False


def session_access_code_ids(request):
    return list(request.session.get(SESSION_KEY, []))


def remember_access_code(request, access_code):
    ids = session_access_code_ids(request)
    if access_code.pk not in ids:
        ids.append(access_code.pk)
    request.session[SESSION_KEY] = ids
    access_code.last_used_at = timezone.now()
    access_code.save(update_fields=["last_used_at"])


def forget_access_codes(request):
    request.session.pop(SESSION_KEY, None)


def get_access(request, competition: Competition) -> Access:
    user = request.user
    roles = []
    membership = None
    member_tasks = None

    if user.is_authenticated and user.is_active:
        if user.is_superuser:
            roles.append(Role.OWNER)
        membership = Membership.objects.filter(competition=competition, user=user).first()
        if membership:
            roles.append(membership.role)
            if not user.is_superuser:
                member_tasks = membership.task_limit()
    member_role = strongest(roles)

    codes = []
    code_ids = session_access_code_ids(request)
    if code_ids:
        codes = list(
            AccessCode.objects.usable()
            .filter(pk__in=code_ids, competition=competition)
            .prefetch_related("tasks")
        )
        roles.extend(code.role for code in codes)
        _touch(codes)

    if competition.results_public:
        roles.append(Role.VIEWER)

    role = strongest(roles)
    return Access(
        competition=competition,
        role=Role(role) if role else None,
        membership=membership,
        access_codes=codes,
        member_role=Role(member_role) if member_role else None,
        member_tasks=member_tasks,
    )


def _touch(codes):
    now = timezone.now()
    stale = [c.pk for c in codes if not c.last_used_at or now - c.last_used_at > _TOUCH_INTERVAL]
    if stale:
        AccessCode.objects.filter(pk__in=stale).update(last_used_at=now)


def visible_competitions(request):
    """Competitions to list for this visitor."""
    from django.db.models import Q

    user = request.user
    if user.is_authenticated and user.is_superuser:
        return Competition.objects.all()
    q = Q(results_public=True)
    if user.is_authenticated:
        q |= Q(memberships__user=user)
    code_ids = session_access_code_ids(request)
    if code_ids:
        q |= Q(pk__in=AccessCode.objects.usable().filter(pk__in=code_ids).values("competition"))
    return Competition.objects.filter(q).distinct()
