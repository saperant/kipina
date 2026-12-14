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


class EntryMode(models.TextChoices):
    """How results are entered and checked (``Competition.entry_mode``)."""

    SINGLE = "single", _("Results are entered once; a task is marked checked by hand")
    DOUBLE = "double", _("Results are entered twice (second entry checks them)")


class Competition(models.Model):
    """A competition (kisa).

    Only the fields needed by access control exist so far; the domain model
    (series, patrols, tasks, ...) is added in later phases.
    """

    name = models.CharField(_("name"), max_length=200)
    slug = models.SlugField(_("short name"), max_length=60, unique=True)
    date_text = models.CharField(_("date"), max_length=100, blank=True)
    place = models.CharField(_("place"), max_length=200, blank=True)
    results_public = models.BooleanField(
        _("results are public"),
        default=False,
        help_text=_("Anyone, also without logging in, may view the results."),
    )

    class ScoringRules(models.TextChoices):
        NEW = "new", _("New rules")
        LEGACY = "legacy", _("Old Kipa's rules")

    scoring_rules = models.CharField(
        _("scoring rules"),
        max_length=10,
        choices=ScoringRules,
        default=ScoringRules.NEW,
        help_text=_(
            "New rules fix old Kipa's quirks (shared placements, over-max points, "
            "exact rounding, …). Old Kipa's rules give exactly the results of old Kipa; "
            "competitions imported from old Kipa use them."
        ),
    )

    entry_mode = models.CharField(
        _("data entry"),
        max_length=10,
        choices=EntryMode.choices,
        default=EntryMode.SINGLE,
        help_text=_(
            "With double entry a task is checked, and its results shown, automatically "
            "when every result has a second entry that agrees with the first."
        ),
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

    @property
    def rules(self):
        """The scoring profile (``scoring.rules``) of ``scoring_rules``."""
        from scoring.rules import LEGACY, NEW

        return NEW if self.scoring_rules == self.ScoringRules.NEW else LEGACY


def limit_tasks(owner):
    """All tasks of a judge's or code's task limit, hidden ones included.

    ``owner.tasks`` leaves out hidden tasks (``TaskManager``). Saving a limit
    with ``tasks.set`` deliberately keeps links to hidden tasks (the forms
    don't offer them, so they are untouched and come back with the task)."""
    through = owner.tasks.through
    links = through.objects.filter(**{owner.tasks.source_field_name: owner})
    return Task.all_objects.filter(pk__in=links.values("task")).select_related("series")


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
    # A judge may be limited to some tasks (like an access code). The flag,
    # not an empty task list, says whether the limit is on: when limited tasks
    # are deleted the judge loses entry for them instead of gaining every task.
    tasks_limited = models.BooleanField(_("limited to tasks"), default=False)
    tasks = models.ManyToManyField(
        "Task",
        blank=True,
        related_name="memberships",
        verbose_name=_("tasks"),
        help_text=_("Judges only: limit result entry to these tasks. None selected = all tasks."),
    )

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

    def set_tasks(self, tasks):
        """Limit a judge to ``tasks``; an empty list removes the limit.

        Only judges are ever limited: for other roles the limit is removed.
        """
        tasks = list(tasks) if self.role == Role.JUDGE else []
        limited = bool(tasks)
        if self.tasks_limited != limited:
            self.tasks_limited = limited
            self.save(update_fields=["tasks_limited"])
        self.tasks.set(tasks)  # links to hidden tasks stay (see limit_tasks)

    def task_limit(self):
        """Ids of the tasks a limited judge may enter, or None for no limit."""
        if self.role != Role.JUDGE or not self.tasks_limited:
            return None
        return frozenset(self.tasks.values_list("pk", flat=True))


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
    the code is stored. Codes can be revoked and can expire, and judge codes
    can be limited to specific tasks (e.g. one checkpoint's task).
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
    # As for memberships, the flag says whether the code is limited, so that
    # deleting its tasks never turns it into a code for every task.
    tasks_limited = models.BooleanField(_("limited to tasks"), default=False)
    tasks = models.ManyToManyField(
        "Task",
        blank=True,
        related_name="access_codes",
        verbose_name=_("tasks"),
        help_text=_("Limit result entry to these tasks. None selected = all tasks."),
    )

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

    def set_tasks(self, tasks):
        """Limit the code to ``tasks``; an empty list removes the limit."""
        tasks = list(tasks)
        if self.tasks_limited != bool(tasks):
            self.tasks_limited = bool(tasks)
            self.save(update_fields=["tasks_limited"])
        self.tasks.set(tasks)  # links to hidden tasks stay (see limit_tasks)

    @property
    def is_usable(self):
        if self.revoked_at is not None:
            return False
        return self.expires_at is None or self.expires_at > timezone.now()


# --- Competition data ---------------------------------------------------------
#
# The structure follows legacy Kipa (legacy/kipa-spec/01) so that old
# competitions can be imported and scored identically. Formulas and their
# parameters are stored as text, exactly as the scoring engine expects them
# (docs/scoring.md). ``legacy_id`` keeps the primary key from an imported
# backup, for tracing results back to the old system.


class Series(models.Model):
    """A series (sarja). All results are calculated within one series."""

    competition = models.ForeignKey(Competition, on_delete=models.CASCADE, related_name="series")
    name = models.CharField(_("name"), max_length=200)
    position = models.PositiveIntegerField(_("position"), default=0)
    # Legacy tie-break settings: 1-based *positions* in the task list.
    tie_break_1 = models.PositiveSmallIntegerField(_("tie-break 1"), null=True, blank=True)
    tie_break_2 = models.PositiveSmallIntegerField(_("tie-break 2"), null=True, blank=True)
    tie_break_3 = models.PositiveSmallIntegerField(_("tie-break 3"), null=True, blank=True)
    legacy_id = models.IntegerField(null=True, blank=True, editable=False)

    class Meta:
        verbose_name = _("series")
        verbose_name_plural = _("series")
        ordering = ["position", "pk"]

    def __str__(self):
        return self.name


class PatrolManager(models.Manager):
    """Patrols that came to the competition (not marked "did not arrive")."""

    def get_queryset(self):
        return super().get_queryset().filter(absent=False)


class Patrol(models.Model):
    """A patrol (vartio): the competing team.

    A patrol marked ``absent`` (did not arrive) is kept, but left out of
    entry, results and checks as if it didn't exist; the default manager
    (``objects``, also ``series.patrols``, rankings and selections) leaves
    it out, so use ``all_objects`` to see it.
    """

    series = models.ForeignKey(Series, on_delete=models.CASCADE, related_name="patrols")
    number = models.IntegerField(_("number"))
    name = models.CharField(_("name"), max_length=200)
    group = models.CharField(_("scout group"), max_length=200, blank=True)
    district = models.CharField(_("district"), max_length=200, blank=True)
    dropped_out_from = models.IntegerField(
        _("dropped out from task"),
        null=True,
        blank=True,
        help_text=_("Number of the first task the patrol did not do."),
    )
    outside_from = models.IntegerField(
        _("outside the competition from task"),
        null=True,
        blank=True,
        help_text=_("Number of the first task done outside the competition (1 = all)."),
    )
    absent = models.BooleanField(
        _("did not arrive"),
        default=False,
        help_text=_("Left out of result entry and results, but kept and can be brought back."),
    )
    legacy_id = models.IntegerField(null=True, blank=True, editable=False)

    objects = PatrolManager()
    all_objects = models.Manager()  # noqa: DJ012 - a manager, not a field

    class Meta:
        verbose_name = _("patrol")
        verbose_name_plural = _("patrols")
        ordering = ["number", "pk"]
        base_manager_name = "all_objects"
        constraints = [
            models.UniqueConstraint(fields=["series", "number"], name="patrol_number_unique"),
        ]

    def __str__(self):
        return f"{self.number} {self.name}"


class Ranking(models.Model):
    """A separate ranking (laskenta) of some of the competition's patrols,
    e.g. a district championship. Scored as if the other patrols didn't
    exist. The competition's own results (all patrols) are not a row here."""

    competition = models.ForeignKey(Competition, on_delete=models.CASCADE, related_name="rankings")
    name = models.CharField(_("name"), max_length=200)
    patrols = models.ManyToManyField(Patrol, related_name="rankings", blank=True)

    class Meta:
        verbose_name = _("ranking")
        verbose_name_plural = _("rankings")
        ordering = ["pk"]
        constraints = [
            models.UniqueConstraint(fields=["competition", "name"], name="ranking_name_unique"),
        ]

    def __str__(self):
        return self.name


class Selection(models.Model):
    """A selection (poiminta) of patrols picked from a ranking's results as
    they are, e.g. rovers. ``ranking`` None = from the competition's results.
    A patrol can be in a selection only when it is in the ranking."""

    competition = models.ForeignKey(
        Competition, on_delete=models.CASCADE, related_name="selections"
    )
    ranking = models.ForeignKey(
        Ranking, on_delete=models.CASCADE, related_name="selections", null=True, blank=True
    )
    name = models.CharField(_("name"), max_length=200)
    patrols = models.ManyToManyField(Patrol, related_name="selections", blank=True)

    class Meta:
        verbose_name = _("selection")
        verbose_name_plural = _("selections")
        ordering = ["pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["ranking", "name"],
                condition=models.Q(ranking__isnull=False),
                name="selection_name_unique",
            ),
            models.UniqueConstraint(
                fields=["competition", "name"],
                condition=models.Q(ranking__isnull=True),
                name="selection_name_unique_in_competition",
            ),
        ]

    def __str__(self):
        return self.label

    @property
    def label(self):
        """The name shown: with the ranking's name, e.g. "LSP championship, Rovers"."""
        return f"{self.ranking.name}, {self.name}" if self.ranking_id else self.name


class Checkpoint(models.Model):
    """A task template (tehtäväpohja): a task defined once for the competition.

    The UI calls this a task template; "rasti" (checkpoint) there means only
    the place, the optional ``number``. The definition (name, formula,
    sub-tasks, inputs) is a *template* task without a series. Series tasks
    linked to it are kept as copies of it (checkpoints.sync), so results,
    entry and backups work on series tasks as before. Each series has its
    own order of tasks.
    """

    competition = models.ForeignKey(
        Competition,
        on_delete=models.CASCADE,
        related_name="checkpoints",
        verbose_name=_("competition"),
    )
    # The place (rasti) where the task is done, if the competition numbers
    # them; several tasks can be done at the same checkpoint.
    number = models.PositiveIntegerField(_("checkpoint number"), null=True, blank=True)

    class Meta:
        verbose_name = _("task template")
        verbose_name_plural = _("task templates")
        ordering = [models.F("number").asc(nulls_last=True), "pk"]

    def __str__(self):
        template = self.template
        return template.name if template else ""

    @property
    def template(self):
        if not hasattr(self, "_template"):
            self._template = Task.all_objects.filter(checkpoint=self, series=None).first()
        return self._template


class TaskManager(models.Manager):
    """Series tasks in use: no checkpoint templates, no hidden tasks."""

    def get_queryset(self):
        return super().get_queryset().filter(series__isnull=False, hidden=False)


# A task's short name is the results column heading: the task form recommends
# (does not require) at most this many characters, to keep the table narrow.
SHORT_NAME_RECOMMENDED = 10


class Task(models.Model):
    """A task (tehtävä) done by every patrol of the series.

    A task without a series is a checkpoint's template. Hidden tasks keep
    their entered values but are left out of results and entry; the default
    manager (``objects``, also ``series.tasks``) leaves both out, so use
    ``all_objects`` to see them.
    """

    series = models.ForeignKey(
        Series, on_delete=models.CASCADE, related_name="tasks", null=True, blank=True
    )
    checkpoint = models.ForeignKey(
        Checkpoint,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="tasks",
        verbose_name=_("task template"),
    )
    own_scoring = models.BooleanField(
        _("own scoring in this series"),
        default=False,
        help_text=_("The task template's scoring is not used in this series."),
    )
    hidden = models.BooleanField(
        _("hidden"), default=False, help_text=_("Kept with its results but not used.")
    )
    # None for hidden tasks and checkpoint templates: they have no place in the order
    number = models.IntegerField(
        _("number"), null=True, blank=True, help_text=_("Order on the course.")
    )
    name = models.CharField(_("name"), max_length=200)
    # The results column heading. Longer ones are allowed, but the task form
    # recommends at most SHORT_NAME_RECOMMENDED characters.
    short_name = models.CharField(_("short name"), max_length=50, blank=True)
    formula = models.CharField(
        _("formula"), max_length=255, default="ss", help_text=_("ss = sum of the sub-tasks")
    )
    max_points = models.CharField(_("max points"), max_length=32, blank=True)
    verified = models.BooleanField(
        _("checked"), default=False, help_text=_("Results are shown only for checked tasks.")
    )
    instructions_url = models.CharField(_("instructions link"), max_length=500, blank=True)
    # In a series task linked to a checkpoint, an empty link (and no
    # InstructionFile) means the checkpoint's instructions.
    legacy_id = models.IntegerField(null=True, blank=True, editable=False)

    objects = TaskManager()
    all_objects = models.Manager()  # noqa: DJ012 - a manager, not a field

    class Meta:
        verbose_name = _("task")
        verbose_name_plural = _("tasks")
        ordering = ["number", "pk"]
        base_manager_name = "all_objects"
        constraints = [
            models.UniqueConstraint(
                fields=["checkpoint"],
                condition=models.Q(series__isnull=True),
                name="one_template_per_checkpoint",
            ),
        ]

    def __str__(self):
        return self.name if self.number is None else f"{self.number}. {self.name}"

    @property
    def label(self):
        return self.short_name or self.name


class SubTask(models.Model):
    """A part of a task (osatehtävä), named a, b, c…"""

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="subtasks")
    name = models.CharField(_("name"), max_length=20)
    kind = models.CharField(_("type"), max_length=10, blank=True)
    formula = models.TextField(_("formula"), blank=True)
    #: Count check (Kipinä only): the sub-task's count columns (inputs with
    #: ``counted``) must add up to this for every patrol, e.g. the 12 items
    #: of a scoring sheet with a column per point value. Empty = no check.
    #: Never affects points (see competitions.count_check).
    expected_count = models.PositiveIntegerField(_("expected total count"), null=True, blank=True)
    # In a task linked to a checkpoint: the template's sub-task this copies.
    source = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="copies"
    )
    legacy_id = models.IntegerField(null=True, blank=True, editable=False)

    class Meta:
        verbose_name = _("sub-task")
        verbose_name_plural = _("sub-tasks")
        ordering = ["name", "pk"]

    def __str__(self):
        return f"{self.task}: {self.name}"


class Parameter(models.Model):
    """A named text value substituted into a sub-task's formula."""

    subtask = models.ForeignKey(SubTask, on_delete=models.CASCADE, related_name="parameters")
    name = models.CharField(_("name"), max_length=100)
    value = models.TextField(_("value"), blank=True)

    class Meta:
        verbose_name = _("parameter")
        verbose_name_plural = _("parameters")
        ordering = ["pk"]

    def __str__(self):
        return f"{self.name}={self.value}"


class InputDefinition(models.Model):
    """One input field of a sub-task (syötemääritte)."""

    KINDS = [
        ("piste", _("number")),
        ("kokonais", _("whole number")),
        ("aika", _("time")),
        ("mmss", _("time mm:ss")),
    ]
    #: Kinds entered as numbers ("kokonais" only accepts whole numbers);
    #: scoring treats them alike.
    NUMBER_KINDS = ("piste", "kokonais")

    subtask = models.ForeignKey(SubTask, on_delete=models.CASCADE, related_name="inputs")
    name = models.CharField(_("name"), max_length=20)
    kind = models.CharField(_("type"), max_length=10, choices=KINDS, default="piste")
    label = models.CharField(_("description"), max_length=255, blank=True)
    #: A count column: added up for the sub-task's ``expected_count`` check.
    counted = models.BooleanField(_("count column"), default=False)
    # In a task linked to a checkpoint: the template's input this copies.
    source = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="copies"
    )
    legacy_id = models.IntegerField(null=True, blank=True, editable=False)

    class Meta:
        verbose_name = _("input")
        verbose_name_plural = _("inputs")
        ordering = ["name", "pk"]

    def __str__(self):
        return f"{self.subtask}.{self.name}"


class InstructionFile(models.Model):
    """A task's instructions (tehtäväkäsky) as an uploaded PDF.

    Kept in the database, so that backups (``manage.py backup`` and the XML
    backup) include it and the server needs no file storage. Its own table
    keeps the bytes out of every task query. A series task's file or link
    overrides its checkpoint's (see ``competitions.instructions``).
    """

    task = models.OneToOneField(Task, on_delete=models.CASCADE, related_name="instruction_file")
    name = models.CharField(_("file name"), max_length=200)
    data = models.BinaryField()
    size = models.PositiveIntegerField()
    uploaded_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("instructions file")

    def __str__(self):
        return self.name


class InputValue(models.Model):
    """A patrol's value for one input (syöte), with an optional second entry.

    Values are stored as text in the legacy format: a decimal number (times
    in seconds), ``h`` (disqualified), ``e`` (not done), ``kesk`` or empty.
    """

    patrol = models.ForeignKey(Patrol, on_delete=models.CASCADE, related_name="input_values")
    definition = models.ForeignKey(InputDefinition, on_delete=models.CASCADE, related_name="values")
    # NULL and "" differ for the engine (legacy: no value vs. an empty text).
    value = models.CharField(_("value"), max_length=255, null=True, blank=True)  # noqa: DJ001
    verification = models.CharField(  # noqa: DJ001
        _("second entry"), max_length=255, null=True, blank=True
    )
    updated_at = models.DateTimeField(auto_now=True)
    # Who saved each entry last: a user, or an access code (judges without
    # an account). The audit trail has every change.
    entered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    entered_with_code = models.ForeignKey(
        AccessCode, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    verified_with_code = models.ForeignKey(
        AccessCode, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        verbose_name = _("input value")
        verbose_name_plural = _("input values")
        ordering = ["pk"]
        constraints = [
            models.UniqueConstraint(fields=["patrol", "definition"], name="input_value_unique"),
        ]

    def __str__(self):
        return f"{self.patrol}: {self.definition} = {self.value}"

    def author(self, mode="value"):
        """Who saved the first (``value``) or second (``verification``) entry, as text."""
        if mode == "value":
            user, code = self.entered_by, self.entered_with_code
        else:
            user, code = self.verified_by, self.verified_with_code
        if user is not None:
            return user.get_full_name() or user.get_username()
        if code is not None:
            return _("code: %(label)s") % {"label": code.label}
        return ""


class JuryOverride(models.Model):
    """The jury's (tuomarineuvosto) points that replace a computed task score."""

    patrol = models.ForeignKey(Patrol, on_delete=models.CASCADE, related_name="jury_overrides")
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="jury_overrides")
    points = models.CharField(_("points"), max_length=64)

    class Meta:
        verbose_name = _("jury decision")
        verbose_name_plural = _("jury decisions")
        ordering = ["pk"]
        constraints = [
            models.UniqueConstraint(fields=["patrol", "task"], name="jury_override_unique"),
        ]

    def __str__(self):
        return f"{self.patrol}: {self.task} = {self.points}"


class TrialPatrol(models.Model):
    """A made-up patrol for trying out task formulas (testivartio).

    Trial patrols are calculated on their own, with only each other as the
    other patrols of the series. They never appear in results.
    """

    series = models.ForeignKey(Series, on_delete=models.CASCADE, related_name="trial_patrols")
    number = models.PositiveIntegerField(_("number"))
    name = models.CharField(_("name"), max_length=100)

    class Meta:
        verbose_name = _("test patrol")
        verbose_name_plural = _("test patrols")
        ordering = ["number", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["series", "number"], name="trial_patrol_number_unique"),
        ]

    def __str__(self):
        return self.name


class TrialValue(models.Model):
    """A test patrol's value for one input, stored like InputValue.value."""

    patrol = models.ForeignKey(TrialPatrol, on_delete=models.CASCADE, related_name="values")
    definition = models.ForeignKey(
        InputDefinition, on_delete=models.CASCADE, related_name="trial_values"
    )
    value = models.CharField(_("value"), max_length=255)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["patrol", "definition"], name="trial_value_unique"),
        ]

    def __str__(self):
        return f"{self.patrol}: {self.definition} = {self.value}"


class TrialExpectation(models.Model):
    """The points a test patrol should get from a task (number or marker)."""

    patrol = models.ForeignKey(TrialPatrol, on_delete=models.CASCADE, related_name="expectations")
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="trial_expectations")
    points = models.CharField(_("expected points"), max_length=32)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["patrol", "task"], name="trial_expectation_unique"),
        ]

    def __str__(self):
        return f"{self.patrol}: {self.task} = {self.points}"


class AuditEntry(models.Model):
    """One change to scores: an entered value, a jury decision, marking a task
    checked or replacing the competition from a backup.

    Append-only and shown only in the admin. What was changed is also stored
    as text, so the entry stays readable after the patrol or task is deleted.
    """

    class Kind(models.TextChoices):
        VALUE = "value", _("first entry")
        VERIFICATION = "verification", _("second entry")
        JURY = "jury", _("jury decision")
        CHECKED = "checked", _("task checked")
        REPLACE = "replace", _("replaced from backup")
        MOVE = "move", _("patrol moved to another series")
        RULES = "rules", _("scoring rules changed")

    competition = models.ForeignKey(
        Competition,
        on_delete=models.CASCADE,
        related_name="audit_entries",
        verbose_name=_("competition"),
    )
    at = models.DateTimeField(_("time"), auto_now_add=True, db_index=True)
    kind = models.CharField(_("kind"), max_length=20, choices=Kind.choices)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("user"),
    )
    access_code = models.ForeignKey(
        AccessCode,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("access code"),
    )
    who = models.CharField(_("by"), max_length=200, blank=True)
    patrol = models.ForeignKey(
        Patrol,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("patrol"),
    )
    task = models.ForeignKey(
        Task,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("task"),
    )
    target = models.CharField(_("what"), max_length=300, blank=True)
    old = models.CharField(_("old value"), max_length=255, null=True, blank=True)  # noqa: DJ001
    new = models.CharField(_("new value"), max_length=255, null=True, blank=True)  # noqa: DJ001

    class Meta:
        ordering = ["-at", "-pk"]
        verbose_name = _("audit entry")
        verbose_name_plural = _("audit trail")

    def __str__(self):
        return f"{self.at:%Y-%m-%d %H:%M:%S} {self.who}: {self.target} {self.old} → {self.new}"
