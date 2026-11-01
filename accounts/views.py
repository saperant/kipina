from django.conf import settings
from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth import login
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from .forms import InvitationSignupForm, ProfileForm, SignupForm, SiteInvitationForm
from .models import Invitation
from .services import accept_invitation, create_and_send_invitation

BACKEND = "accounts.backends.UsernameOrEmailBackend"


def signup(request):
    if settings.SIGNUP_MODE != "open":
        raise Http404
    if request.user.is_authenticated:
        return redirect(settings.LOGIN_REDIRECT_URL)
    form = SignupForm(request.POST or None)
    if form.is_valid():
        user = form.save()
        login(request, user, backend=BACKEND)
        messages.success(request, _("Welcome to Kipinä, %(name)s!") % {"name": user})
        return redirect(settings.LOGIN_REDIRECT_URL)
    return render(request, "accounts/signup.html", {"form": form})


def invitation(request, token):
    invitation = Invitation.find_pending(token)
    if invitation is None:
        return render(request, "accounts/invitation_invalid.html", status=404)

    if request.user.is_authenticated:
        # An existing user accepts the invitation for their own account.
        if request.method == "POST":
            accept_invitation(invitation, request.user)
            messages.success(request, _("Invitation accepted."))
            return redirect(_after_invitation(invitation))
        return render(request, "accounts/invitation_accept.html", {"invitation": invitation})

    form = InvitationSignupForm(request.POST or None, email=invitation.email)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        accept_invitation(invitation, user)
        login(request, user, backend=BACKEND)
        messages.success(request, _("Welcome to Kipinä, %(name)s!") % {"name": user})
        return redirect(_after_invitation(invitation))
    return render(
        request, "accounts/invitation_signup.html", {"invitation": invitation, "form": form}
    )


def _after_invitation(invitation):
    if invitation.competition_id:
        return invitation.competition.get_absolute_url()
    return settings.LOGIN_REDIRECT_URL


@login_required
def profile(request):
    form = ProfileForm(request.POST or None, instance=request.user)
    if form.is_valid():
        form.save()
        messages.success(request, _("Your details were saved."))
        return redirect("accounts:profile")
    return render(request, "accounts/profile.html", {"form": form})


@staff_member_required
def site_invitations(request):
    form = SiteInvitationForm(request.POST or None)
    created = None
    if form.is_valid():
        invitation, url, emailed = create_and_send_invitation(
            request,
            email=form.cleaned_data["email"],
            can_create_competitions=form.cleaned_data["can_create_competitions"],
        )
        created = {"invitation": invitation, "url": url, "emailed": emailed}
        form = SiteInvitationForm()
    pending = Invitation.objects.pending().filter(competition__isnull=True)
    return render(
        request,
        "accounts/site_invitations.html",
        {"form": form, "created": created, "pending": pending},
    )


@staff_member_required
@require_POST
def revoke_site_invitation(request, pk):
    invitation = get_object_or_404(Invitation.objects.pending(), pk=pk, competition__isnull=True)
    invitation.revoked_at = timezone.now()
    invitation.save(update_fields=["revoked_at"])
    messages.success(request, _("Invitation revoked."))
    return redirect("accounts:site_invitations")


class PasswordResetView(auth_views.PasswordResetView):
    template_name = "accounts/password_reset.html"
    email_template_name = "accounts/email/password_reset.txt"
    subject_template_name = "accounts/email/password_reset_subject.txt"
    success_url = reverse_lazy("accounts:password_reset_done")

    def dispatch(self, request, *args, **kwargs):
        if not settings.EMAIL_ENABLED:
            return render(request, "accounts/password_reset_unavailable.html")
        return super().dispatch(request, *args, **kwargs)


urls_kwargs = {
    "login": {"template_name": "accounts/login.html", "redirect_authenticated_user": True},
    "password_change": {
        "template_name": "accounts/password_change.html",
        "success_url": reverse_lazy("accounts:password_change_done"),
    },
    "password_change_done": {"template_name": "accounts/password_change_done.html"},
    "password_reset_done": {"template_name": "accounts/password_reset_done.html"},
    "password_reset_confirm": {
        "template_name": "accounts/password_reset_confirm.html",
        "success_url": reverse_lazy("accounts:password_reset_complete"),
    },
    "password_reset_complete": {"template_name": "accounts/password_reset_complete.html"},
}
