"""Plain data the engine calculates from. Independent of Django and storage.

Lists are kept in the order the engine needs (legacy ordering): patrols by
number, tasks by order number, sub-tasks and inputs by name, everything else
by creation order (``legacy_id``) when there are ties.
"""

from dataclasses import dataclass, field

from .rules import LEGACY


@dataclass
class InputDef:
    id: int
    name: str
    type: str = "piste"  # "piste"/"kokonais" (number) or "aika"/"mmss" (seconds)
    label: str = ""


@dataclass
class SubTask:
    id: int
    name: str
    type: str = ""
    formula: str = ""
    parameters: list = field(default_factory=list)  # [(name, value)] in creation order
    inputs: list = field(default_factory=list)  # [InputDef] ordered by name


@dataclass
class Task:
    id: int
    name: str
    number: int  # order number (järjestysnumero)
    formula: str = "ss"
    short_name: str = ""
    max_points: str = ""
    verified: bool = False  # tarkistettu
    instructions_url: str = ""
    subtasks: list = field(default_factory=list)  # [SubTask] ordered by name

    @property
    def key(self):
        """The task's name in formulas."""
        return self.name.replace(" ", "").replace("!", "").lower()


@dataclass(eq=False)
class Patrol:
    id: int
    number: int
    name: str = ""
    group: str = ""  # lippukunta
    district: str = ""  # piiri
    dropped_out_from: int | None = None  # keskeyttänyt (task order number)
    outside_from: int | None = None  # ulkopuolella (task order number)

    # Deliberately not orderable: legacy ranking relies on comparing two
    # patrols raising TypeError (see calculate.rank).


@dataclass
class InputValue:
    id: int
    patrol_id: int | None
    input_id: int
    value: str | None  # raw stored text: "4.5", "3723", "h", "e", "kesk", ""…
    verification: str | None = None


@dataclass
class JuryResult:
    id: int
    patrol_id: int
    task_id: int
    points: str


@dataclass
class Series:
    id: int
    name: str
    tie_break: tuple = (None, None, None)  # legacy tasapiste_teht1..3 (positions)
    patrols: list = field(default_factory=list)
    tasks: list = field(default_factory=list)


@dataclass
class Competition:
    name: str = ""
    date_text: str = ""
    place: str = ""
    series: list = field(default_factory=list)
    inputs: list = field(default_factory=list)  # [InputValue] in creation order
    jury_results: list = field(default_factory=list)  # [JuryResult] in creation order
    expected_results: list = field(default_factory=list)  # legacy TestausTulos
    #: The scoring profile (``scoring.rules``) results are calculated with.
    #: Legacy XML backups are old Kipa's competitions: legacy rules.
    rules: object = LEGACY
    # Raw objects of models this reader doesn't know, e.g. Kipinä's own
    # additions ("kipina.testivartio"): {model: [(pk, {field: value})]}
    extras: dict = field(default_factory=dict)
