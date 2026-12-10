from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Q
from django.forms import BaseModelFormSet, modelformset_factory
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from accounts.models import Invitation
from accounts.services import create_and_send_invitation

from . import audit, checking
from .access import Perm, forget_access_codes, remember_access_code, visible_competitions
from .cache import bump_data_version
from .decorators import competition_view
from .forms import (
    AccessCodeForm,
    AddMemberForm,
    ChangeRoleForm,
    CompetitionForm,
    EntryModeForm,
    MemberTasksForm,
    PatrolStatusForm,
    RedeemCodeForm,
    TieBreakForm,
)
from .models import AccessCode, Competition, EntryMode, Membership, Patrol, Role, Task


def competition_list(request):
    competitions = visible_competitions(request)
    return render(request, "competitions/list.html", {"competitions": competitions})


@login_required
def competition_create(request):
    if not request.user.can_create_competitions:
        raise PermissionDenied
    form = CompetitionForm(request.POST or None)
    if form.is_valid():
        with transaction.atomic():
            competition = form.save(commit=False)
            competition.created_by = request.user
            competition.save()
            Membership.objects.create(competition=competition, user=request.user, role=Role.OWNER)
        messages.success(request, _("Competition created."))
        return redirect(competition)
    return render(request, "competitions/form.html", {"form": form})


@competition_view(Perm.VIEW_RESULTS)
def competition_detail(request, competition, access):
    series_list = competition.series.annotate(
        patrol_count=Count("patrols", filter=Q(patrols__absent=False), distinct=True),
        task_count=Count("tasks", distinct=True),
    )
    return render(
        request,
        "competitions/detail.html",
        {"competition": competition, "access": access, "Perm": Perm, "series_list": series_list},
    )


class _AllPatrolsFormSet(BaseModelFormSet):
    """Patrols that did not arrive are listed too (so the mark can be removed);
    Django would look the posted ids up in the default manager, which leaves them out."""

    def add_fields(self, form, index):
        super().add_fields(form, index)
        form.fields[self.model._meta.pk.name].queryset = Patrol.all_objects.all()


PatrolStatusFormSet = modelformset_factory(
    Patrol,
    form=PatrolStatusForm,
    formset=_AllPatrolsFormSet,
    fields=PatrolStatusForm.Meta.fields,
    extra=0,
)


def _tie_break_form(series, data=None):
    return TieBreakForm(data, instance=series, prefix=f"tb{series.pk}")


def _patrol_formset(series, data=None):
    return PatrolStatusFormSet(
        data,
        queryset=Patrol.all_objects.filter(series=series),
        prefix=f"p{series.pk}",
        form_kwargs={"series": series, "tasks": list(series.tasks.all())},
    )


@competition_view(Perm.EDIT_SETUP)
def competition_settings(request, competition, access):
    """The competition definition (Kisan määrittely): one page, one form and
    one Save button per section. Basic information needs MANAGE_COMPETITION
    (owners); the series' tie-break tasks and patrol lists need EDIT_SETUP.
    Every role with MANAGE_COMPETITION also has EDIT_SETUP (access.py)."""
    can_manage = access.can(Perm.MANAGE_COMPETITION)
    series_list = list(competition.series.all())
    for series in series_list:
        series.competition = competition
    basic_form = CompetitionForm(instance=competition, prefix="basic") if can_manage else None
    mode_form = EntryModeForm(instance=competition, prefix="mode") if can_manage else None
    invalid = {}  # the section that was posted, with its errors

    if request.method == "POST":
        section = request.POST.get("section")
        series = None
        if section in ("tie_breaks", "patrols"):
            series = next((s for s in series_list if str(s.pk) == request.POST.get("series")), None)
            if series is None:
                raise Http404
        if section == "basic":
            if not can_manage:
                raise PermissionDenied
            # a copy: an invalid slug must not reach the page's links
            stored = Competition.objects.get(pk=competition.pk)
            old_rules = stored.scoring_rules
            basic_form = CompetitionForm(request.POST, instance=stored, prefix="basic")
            if basic_form.is_valid():
                with transaction.atomic():
                    competition = basic_form.save()
                    if competition.scoring_rules != old_rules:
                        audit.record_rules(request, access, competition, old_rules)
                        bump_data_version(competition)  # every result may change
                messages.success(request, _("Basic information saved."))
                return redirect(_settings_url(competition, "basic"))
        elif section == "entry_mode":
            if not can_manage:
                raise PermissionDenied
            stored = Competition.objects.get(pk=competition.pk)
            mode_form = EntryModeForm(request.POST, instance=stored, prefix="mode")
            if mode_form.is_valid():
                _save_entry_mode(request, mode_form)
                return redirect(_settings_url(competition, "entry-mode"))
        elif section == "tie_breaks":
            form = _tie_break_form(series, request.POST)
            if form.is_valid():
                form.save()
                messages.success(
                    request, _("Tie-break tasks of %(series)s saved.") % {"series": series.name}
                )
                return redirect(_settings_url(competition, f"series-{series.pk}"))
            invalid[("tie_breaks", series.pk)] = form
        elif section == "patrols":
            formset = _patrol_formset(series, request.POST)
            if formset.is_valid():
                with transaction.atomic():
                    formset.save()
                messages.success(
                    request, _("Patrols of %(series)s saved.") % {"series": series.name}
                )
                return redirect(_settings_url(competition, f"patrols-{series.pk}"))
            invalid[("patrols", series.pk)] = formset
        else:
            raise Http404

    sections = []
    if access.can(Perm.EDIT_SETUP):
        for series in series_list:
            sections.append(
                {
                    "series": series,
                    "tie_break_form": invalid.get(("tie_breaks", series.pk))
                    or _tie_break_form(series),
                    "patrol_formset": invalid.get(("patrols", series.pk))
                    or _patrol_formset(series),
                }
            )
    return render(
        request,
        "competitions/definition.html",
        {
            "competition": competition,
            "access": access,
            "basic_form": basic_form,
            "mode_form": mode_form,
            "series_sections": sections,
        },
    )


def _save_entry_mode(request, form):
    """Switching to double entry recomputes every task's checked flag from its
    entries (not recorded one by one in the audit trail); switching back to
    single entry keeps the flags as they are."""
    competition = form.instance
    with transaction.atomic(), checking.paused(competition, record=False):
        form.save()
        bump_data_version(competition)
    messages.success(request, _("Data entry mode saved."))
    if competition.entry_mode == EntryMode.DOUBLE:
        tasks = Task.objects.filter(series__competition=competition)
        messages.info(
            request,
            _(
                "%(checked)s of %(total)s tasks have every result entered twice and agreeing, "
                "so they are checked. The others become checked when their entries are complete."
            )
            % {"checked": tasks.filter(verified=True).count(), "total": tasks.count()},
        )


def _settings_url(competition, anchor):
    return reverse("competitions:settings", kwargs={"slug": competition.slug}) + f"#{anchor}"


@competition_view(Perm.MANAGE_COMPETITION)
def competition_delete(request, competition, access):
    if request.method == "POST":
        if request.POST.get("confirm_slug") == competition.slug:
            competition.delete()
            messages.success(request, _("Competition deleted."))
            return redirect("competitions:list")
        messages.error(request, _("The short name did not match. Nothing was deleted."))
    return render(
        request, "competitions/delete.html", {"competition": competition, "access": access}
    )


# --- Members and invitations -----------------------------------------------


@competition_view(Perm.MANAGE_ACCESS)
def members(request, competition, access):
    roles = access.assignable_roles
    form = AddMemberForm(request.POST or None, roles=roles, competition=competition)
    created_invitation = None
    if form.is_valid():
        role = Role(form.cleaned_data["role"])
        user = form.cleaned_data["user"]
        tasks = form.cleaned_data["tasks"] if role == Role.JUDGE else []
        if user is not None:
            membership = Membership.objects.filter(competition=competition, user=user).first()
            if membership and user.pk == request.user.pk:
                # as in the member list: nobody changes their own role (the
                # last owner could leave the competition without one)
                messages.error(request, _("You can't change your own role."))
            elif membership and not access.can_assign(membership.role):
                messages.error(request, _("You may not change this member's role."))
            elif membership:
                membership.role = role
                membership.save(update_fields=["role"])
                membership.set_tasks(tasks)
                messages.success(
                    request, _("%(user)s is now %(role)s.") % {"user": user, "role": role.label}
                )
            else:
                membership = Membership.objects.create(
                    competition=competition, user=user, role=role
                )
                membership.set_tasks(tasks)
                messages.success(
                    request, _("%(user)s added as %(role)s.") % {"user": user, "role": role.label}
                )
            return redirect("competitions:members", slug=competition.slug)
        invitation, url, emailed = create_and_send_invitation(
            request,
            email=form.cleaned_data["identifier"],
            competition=competition,
            role=role,
            tasks=tasks,
        )
        created_invitation = {"invitation": invitation, "url": url, "emailed": emailed}
        form = AddMemberForm(roles=roles, competition=competition)

    memberships = (
        competition.memberships.select_related("user")
        .prefetch_related("tasks__series")
        .order_by("role", "user__username")
    )
    rows = [
        {
            "membership": m,
            "editable": access.can_assign(m.role) and m.user_id != request.user.pk,
            "form": ChangeRoleForm(initial={"role": m.role}, roles=roles),
        }
        for m in memberships
    ]
    return render(
        request,
        "competitions/members.html",
        {
            "competition": competition,
            "access": access,
            "rows": rows,
            "form": form,
            "created_invitation": created_invitation,
            "pending_invitations": Invitation.objects.pending()
            .filter(competition=competition)
            .prefetch_related("tasks__series"),
        },
    )


def _editable_membership(request, competition, access, pk):
    membership = get_object_or_404(Membership, pk=pk, competition=competition)
    if not access.can_assign(membership.role) or membership.user_id == request.user.pk:
        raise PermissionDenied
    return membership


@require_POST
@competition_view(Perm.MANAGE_ACCESS)
def member_change_role(request, competition, access, pk):
    membership = _editable_membership(request, competition, access, pk)
    form = ChangeRoleForm(request.POST, roles=access.assignable_roles)
    if form.is_valid():
        membership.role = form.cleaned_data["role"]
        membership.save(update_fields=["role"])
        if membership.role != Role.JUDGE:
            membership.set_tasks([])  # only judges are limited to tasks
        messages.success(request, _("Role changed."))
    return redirect("competitions:members", slug=competition.slug)


@competition_view(Perm.MANAGE_ACCESS)
def member_tasks(request, competition, access, pk):
    """Limit a judge membership to chosen tasks (or lift the limit)."""
    membership = _editable_membership(request, competition, access, pk)
    if membership.role != Role.JUDGE:
        messages.error(request, _("Only judges can be limited to tasks."))
        return redirect("competitions:members", slug=competition.slug)
    form = MemberTasksForm(
        request.POST if request.method == "POST" else None,
        competition=competition,
        initial={"tasks": list(membership.tasks.all()) if membership.tasks_limited else []},
    )
    if form.is_valid():
        membership.set_tasks(form.cleaned_data["tasks"])
        messages.success(request, _("Tasks of %(user)s saved.") % {"user": membership.user})
        return redirect("competitions:members", slug=competition.slug)
    return render(
        request,
        "competitions/member_tasks.html",
        {"competition": competition, "access": access, "membership": membership, "form": form},
    )


@require_POST
@competition_view(Perm.MANAGE_ACCESS)
def member_remove(request, competition, access, pk):
    membership = _editable_membership(request, competition, access, pk)
    membership.delete()
    messages.success(request, _("%(user)s removed.") % {"user": membership.user})
    return redirect("competitions:members", slug=competition.slug)


@require_POST
@competition_view(Perm.MANAGE_ACCESS)
def invitation_revoke(request, competition, access, pk):
    invitation = get_object_or_404(Invitation.objects.pending(), pk=pk, competition=competition)
    if invitation.role and not access.can_assign(invitation.role):
        raise PermissionDenied
    invitation.revoked_at = timezone.now()
    invitation.save(update_fields=["revoked_at"])
    messages.success(request, _("Invitation revoked."))
    return redirect("competitions:members", slug=competition.slug)


@require_POST
@login_required
def leave(request, slug):
    """A member removes themselves. The last owner cannot leave."""
    membership = get_object_or_404(Membership, competition__slug=slug, user=request.user)
    if (
        membership.role == Role.OWNER
        and not membership.competition.memberships.filter(role=Role.OWNER)
        .exclude(pk=membership.pk)
        .exists()
    ):
        messages.error(request, _("You are the only owner. Add another owner before leaving."))
        return redirect(membership.competition)
    membership.delete()
    messages.success(
        request, _("You left %(competition)s.") % {"competition": membership.competition}
    )
    return redirect("competitions:list")


# --- Access codes ------------------------------------------------------------


@competition_view(Perm.MANAGE_ACCESS)
def access_codes(request, competition, access):
    form = AccessCodeForm(request.POST or None, competition=competition)
    created = None
    if form.is_valid():
        code_obj, code = AccessCode.create(
            competition=competition,
            created_by=request.user,
            label=form.cleaned_data["label"],
            role=form.cleaned_data["role"],
            expires_at=form.cleaned_data["expires_at"],
        )
        code_obj.set_tasks(form.cleaned_data["tasks"])
        url = request.build_absolute_uri(
            reverse("competitions:redeem_code_link", kwargs={"code": code})
        )
        created = {"access_code": code_obj, "code": code, "url": url}
        form = AccessCodeForm(competition=competition)
    return render(
        request,
        "competitions/access_codes.html",
        {
            "competition": competition,
            "access": access,
            "form": form,
            "created": created,
            "codes": competition.access_codes.prefetch_related("tasks__series"),
            "now": timezone.now(),
        },
    )


@require_POST
@competition_view(Perm.MANAGE_ACCESS)
def access_code_revoke(request, competition, access, pk):
    code = get_object_or_404(AccessCode, pk=pk, competition=competition, revoked_at__isnull=True)
    code.revoked_at = timezone.now()
    code.save(update_fields=["revoked_at"])
    messages.success(request, _("Access code “%(label)s” revoked.") % {"label": code.label})
    return redirect("competitions:access_codes", slug=competition.slug)


def redeem_code(request, code=""):
    """Enter an access code (typed, or prefilled from a QR/link)."""
    if request.method == "POST":
        form = RedeemCodeForm(request.POST)
        if form.is_valid():
            access_code = form.cleaned_data["access_code"]
            remember_access_code(request, access_code)
            messages.success(
                request,
                _("Access code accepted: %(label)s.") % {"label": access_code.label},
            )
            tasks = list(access_code.tasks.all())
            if access_code.role == Role.JUDGE and len(tasks) == 1:
                # A checkpoint's code: straight to its task's entry grid.
                return redirect(
                    "competitions:task_entry",
                    slug=access_code.competition.slug,
                    task_pk=tasks[0].pk,
                )
            return redirect(access_code.competition)
    else:
        form = RedeemCodeForm(initial={"code": code})
    return render(request, "competitions/redeem_code.html", {"form": form})


@require_POST
def forget_codes(request):
    forget_access_codes(request)
    messages.success(request, _("Access codes removed from this browser."))
    return redirect("competitions:list")


def jump(request):
    """JSON list of quick-jump targets for the Ctrl+K switcher."""
    from django.http import JsonResponse

    from .jump import jump_targets

    return JsonResponse({"targets": jump_targets(request, request.GET.get("competition"))})
