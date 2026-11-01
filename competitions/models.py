import secrets

from django.conf import settings
from django.db import models
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from accounts.models import hash_token


class Role(models.TextChoices):
    """Per-competition roles, from most to least powerful.

    What each role may do is defined in ``competitions.access``.
    """

    OWNER = "owner", _("Owner")
    ORGANISER = "organiser", _("Organiser")
    JUDGE = "judge", _("Judge")
    VIEWER = "viewer", _("Viewer")


class Competition(models.Model):
    """A competition (kisa).

    Only the fields needed by access control exist so far; the domain model
    (series, patrols, tasks, ...) is added in later phases.
    """

    name = models.CharField(_("name"), max_length=200)
    slug = models.SlugField(_("short name"), max_length=60, unique=True)
    results_public = models.BooleanField(
        _("results are public"),
        default=False,
        help_text=_("Anyone, also without logging in, may view the results."),
    )
    data_version = models.PositiveBigIntegerField(
        default=1,
        editable=False,
        help_text="Incremented when data affecting results changes; part of cache keys.",
    )
    created_at = models.DateTimeField(_("created"), auto_now_add=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="+",
        verbose_name=_("created by"),
    )
    members = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        through="Membership",
        related_name="competitions",
        verbose_name=_("members"),
    )

    class Meta:
        verbose_name = _("competition")
        verbose_name_plural = _("competitions")
        ordering = ["-created_at"]

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("competitions:detail", kwargs={"slug": self.slug})


class Membership(models.Model):
    """A user's role in one competition."""

    competition = models.ForeignKey(
        Competition, on_delete=models.CASCADE, related_name="memberships"
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="memberships"
    )
    role = models.CharField(_("role"), max_length=20, choices=Role.choices)
    created_at = models.DateTimeField(_("created"), auto_now_add=True)

    class Meta:
        verbose_name = _("membership")
        verbose_name_plural = _("memberships")
        constraints = [
            models.UniqueConstraint(
                fields=["competition", "user"], name="competitions_membership_unique"
            ),
        ]

    def __str__(self):
        return f"{self.user} @ {self.competition}: {self.get_role_display()}"


# Unambiguous characters only (no 0/O, 1/I/L), so codes can be read aloud and
# typed from paper.
ACCESS_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
ACCESS_CODE_LENGTH = 12  # ~59 bits


def generate_access_code():
    raw = "".join(secrets.choice(ACCESS_CODE_ALPHABET) for _ in range(ACCESS_CODE_LENGTH))
    return "-".join(raw[i : i + 4] for i in range(0, ACCESS_CODE_LENGTH, 4))


def normalise_access_code(code: str) -> str:
    return "".join(ch for ch in code.upper() if ch.isalnum())


class AccessCodeQuerySet(models.QuerySet):
    def usable(self):
        now = timezone.now()
        return self.filter(revoked_at__isnull=True).filter(
            models.Q(expires_at__isnull=True) | models.Q(expires_at__gt=now)
        )


class AccessCode(models.Model):
    """A shared code that gives limited access to one competition without an account.

    Meant for checkpoint judges: the organiser prints the code or its QR link,
    the judge opens it on their phone and may enter results. Only a hash of
    the code is stored. Codes can be revoked and can expire. Later they will
    also be scoped to specific tasks.
    """

    competition = models.ForeignKey(
        Competition, on_delete=models.CASCADE, related_name="access_codes"
    )
    label = models.CharField(
        _("label"), max_length=100, help_text=_("E.g. the checkpoint or the person using it.")
    )
    role = models.CharField(
        _("role"),
        max_length=20,
        choices=[(Role.JUDGE, Role.JUDGE.label), (Role.VIEWER, Role.VIEWER.label)],
        default=Role.JUDGE,
    )
    code_hash = models.CharField(max_length=64, unique=True, editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )
    created_at = models.DateTimeField(_("created"), auto_now_add=True)
    expires_at = models.DateTimeField(_("expires"), null=True, blank=True)
    revoked_at = models.DateTimeField(_("revoked"), null=True, blank=True)
    last_used_at = models.DateTimeField(_("last used"), null=True, blank=True)

    objects = AccessCodeQuerySet.as_manager()

    class Meta:
        verbose_name = _("access code")
        verbose_name_plural = _("access codes")
        ordering = ["label"]

    def __str__(self):
        return f"{self.label} ({self.competition})"

    @classmethod
    def create(cls, **kwargs):
        """Create a code. Returns ``(access_code, plain_code)``."""
        code = generate_access_code()
        obj = cls.objects.create(code_hash=hash_token(normalise_access_code(code)), **kwargs)
        return obj, code

    @classmethod
    def find_usable(cls, code):
        normalised = normalise_access_code(code)
        if len(normalised) != ACCESS_CODE_LENGTH:
            return None
        return cls.objects.usable().filter(code_hash=hash_token(normalised)).first()

    @property
    def is_usable(self):
        if self.revoked_at is not None:
            return False
        return self.expires_at is None or self.expires_at > timezone.now()
