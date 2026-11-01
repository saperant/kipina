"""Housekeeping: remove data that is no longer needed."""

from datetime import timedelta

from django.contrib.sessions.models import Session
from django.db.models import Q
from django.utils import timezone

from accounts.models import Invitation

# Keep used/revoked/expired invitations this long so admins can see history.
INVITATION_RETENTION = timedelta(days=90)


def cleanup():
    now = timezone.now()
    sessions, _ = Session.objects.filter(expire_date__lt=now).delete()
    cutoff = now - INVITATION_RETENTION
    invitations, _ = Invitation.objects.filter(
        Q(expires_at__lt=cutoff) | Q(accepted_at__lt=cutoff) | Q(revoked_at__lt=cutoff)
    ).delete()
    return {"sessions": sessions, "invitations": invitations}
