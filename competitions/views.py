from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from accounts.models import Invitation
from accounts.services import create_and_send_invitation

from .access import Perm, forget_access_codes, remember_access_code, visible_competitions
from .decorators import competition_view
from .forms import AccessCodeForm, AddMemberForm, ChangeRoleForm, CompetitionForm, RedeemCodeForm
from .models import AccessCode, Membership, Role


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
        patrol_count=Count("patrols", distinct=True), task_count=Count("tasks", distinct=True)
    )
    return render(
        request,
        "competitions/detail.html",
        {"competition": competition, "access": access, "Perm": Perm, "series_list": series_list},
    )


@competition_view(Perm.MANAGE_COMPETITION)
def competition_settings(request, competition, access):
    form = CompetitionForm(request.POST or None, instance=competition)
    if form.is_valid():
        competition = form.save()
        messages.success(request, _("Settings saved."))
        return redirect(competition)
    return render(
        request,
        "competitions/form.html",
        {"form": form, "competition": competition, "access": access},
    )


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
    form = AddMemberForm(request.POST or None, roles=roles)
    created_invitation = None
    if form.is_valid():
        role = Role(form.cleaned_data["role"])
        user = form.cleaned_data["user"]
        if user is not None:
            membership = Membership.objects.filter(competition=competition, user=user).first()
            if membership and not access.can_assign(membership.role):
                messages.error(request, _("You may not change this member's role."))
            elif membership:
                membership.role = role
                membership.save(update_fields=["role"])
                messages.success(
                    request, _("%(user)s is now %(role)s.") % {"user": user, "role": role.label}
                )
            else:
                Membership.objects.create(competition=competition, user=user, role=role)
                messages.success(
                    request, _("%(user)s added as %(role)s.") % {"user": user, "role": role.label}
                )
            return redirect("competitions:members", slug=competition.slug)
        invitation, url, emailed = create_and_send_invitation(
            request,
            email=form.cleaned_data["identifier"],
            competition=competition,
            role=role,
        )
        created_invitation = {"invitation": invitation, "url": url, "emailed": emailed}
        form = AddMemberForm(roles=roles)

    memberships = competition.memberships.select_related("user").order_by("role", "user__username")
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
            "pending_invitations": Invitation.objects.pending().filter(competition=competition),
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
        messages.success(request, _("Role changed."))
    return redirect("competitions:members", slug=competition.slug)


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
        code_obj.tasks.set(form.cleaned_data["tasks"])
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
