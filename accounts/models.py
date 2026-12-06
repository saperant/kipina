import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import AbstractUser, UserManager
from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class User(AbstractUser):
    """Kipinä user.

    A custom user model from day one so that we can add fields later without
    painful migrations. Email is optional (on-site accounts may not have one)
    but unique, case-insensitively, when given.
    """

    email = models.EmailField(_("email address"), blank=True)

    objects = UserManager()

    class Meta:
        verbose_name = _("user")
        verbose_name_plural = _("users")
        constraints = [
            models.UniqueConstraint(
                Lower("email"),
                condition=~models.Q(email=""),
                name="accounts_user_email_ci_unique",
                violation_error_message=_("A user with this email address already exists."),
            ),
        ]

    def __str__(self):
        return self.get_full_name() or self.username

    @property
    def can_create_competitions(self):
        if settings.SIGNUP_MODE == "open":
            return self.is_active
        return self.has_perm("competitions.add_competition")


def hash_token(token: str) -> str:
    """Tokens have plenty of entropy, so a plain SHA-256 is enough."""
    return hashlib.sha256(token.encode()).hexdigest()


class InvitationQuerySet(models.QuerySet):
    def pending(self):
        return self.filter(
            accepted_at__isnull=True, revoked_at__isnull=True, expires_at__gt=timezone.now()
        )


class Invitation(models.Model):
    """An invitation to create an account (and optionally join a competition).

    Only the hash of the token is stored. The link with the plain token is
    emailed to the invitee and/or shown once to the inviter, so it can be
    passed on by other means when no email server is configured.
    """

    email = models.EmailField(_("email address"))
    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="sent_invitations",
        verbose_name=_("invited by"),
    )
    competition = models.ForeignKey(
        "competitions.Competition",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="invitations",
        verbose_name=_("competition"),
    )
    role = models.CharField(
        _("role"), max_length=20, blank=True, help_text=_("Role in the competition.")
    )
    tasks_limited = models.BooleanField(_("limited to tasks"), default=False)
    tasks = models.ManyToManyField(
        "competitions.Task",
        blank=True,
        related_name="invitations",
        verbose_name=_("tasks"),
        help_text=_("A judge invited for these tasks only."),
    )
    can_create_competitions = models.BooleanField(_("may create competitions"), default=False)
    created_at = models.DateTimeField(_("created"), auto_now_add=True)
    expires_at = models.DateTimeField(_("expires"))
    accepted_at = models.DateTimeField(_("accepted"), null=True, blank=True)
    accepted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    revoked_at = models.DateTimeField(_("revoked"), null=True, blank=True)

    objects = InvitationQuerySet.as_manager()

    class Meta:
        verbose_name = _("invitation")
        verbose_name_plural = _("invitations")
        ordering = ["-created_at"]

    def __str__(self):
        return self.email

    @classmethod
    def create(cls, *, email, invited_by, **kwargs):
        """Create an invitation. Returns ``(invitation, plain_token)``."""
        token = secrets.token_urlsafe(32)
        days = settings.INVITATION_MAX_AGE_DAYS
        invitation = cls.objects.create(
            email=email,
            invited_by=invited_by,
            token_hash=hash_token(token),
            expires_at=timezone.now() + timedelta(days=days),
            **kwargs,
        )
        return invitation, token

    @classmethod
    def find_pending(cls, token):
        return cls.objects.pending().filter(token_hash=hash_token(token)).first()

    @property
    def is_pending(self):
        return (
            self.accepted_at is None
            and self.revoked_at is None
            and self.expires_at > timezone.now()
        )
