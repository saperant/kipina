from django.conf import settings
from django.contrib.auth.models import Permission
from django.core.mail import send_mail
from django.db import transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from .models import Invitation


def invitation_url(request, token):
    return request.build_absolute_uri(reverse("accounts:invitation", kwargs={"token": token}))


def create_and_send_invitation(request, *, email, **kwargs):
    """Create an invitation and email it if email is configured.

    Returns ``(invitation, url, emailed)``. The URL must be shown to the
    inviter when it was not emailed, as it cannot be recovered later.
    """
    invitation, token = Invitation.create(email=email, invited_by=request.user, **kwargs)
    url = invitation_url(request, token)
    emailed = False
    if settings.EMAIL_ENABLED:
        context = {"invitation": invitation, "url": url, "inviter": request.user}
        send_mail(
            subject=render_to_string("accounts/email/invitation_subject.txt", context).strip(),
            message=render_to_string("accounts/email/invitation.txt", context),
            from_email=None,
            recipient_list=[email],
        )
        emailed = True
    return invitation, url, emailed


@transaction.atomic
def accept_invitation(invitation, user):
    """Give ``user`` everything the invitation grants and mark it used."""
    from competitions.access import ROLE_RANK
    from competitions.models import Membership, Role

    if invitation.can_create_competitions:
        user.user_permissions.add(
            Permission.objects.get(
                codename="add_competition", content_type__app_label="competitions"
            )
        )
    if invitation.competition_id and invitation.role:
        membership, created = Membership.objects.get_or_create(
            competition_id=invitation.competition_id,
            user=user,
            defaults={"role": invitation.role},
        )
        # Never downgrade an existing membership through an invitation.
        if not created and ROLE_RANK[Role(invitation.role)] > ROLE_RANK[Role(membership.role)]:
            membership.role = invitation.role
            membership.save(update_fields=["role"])
    invitation.accepted_at = timezone.now()
    invitation.accepted_by = user
    invitation.save(update_fields=["accepted_at", "accepted_by"])
