"""P1-06 "全书、分卷与配角行动": supporting characters' off-screen agendas and the plan board.

A supporting character's agenda (配角场外行动) records what that character pursues off the
page: a plan, the goal behind it, alliances, misjudgments and how the character reacts to the
plan nodes it depends on (usually the protagonist's choices). Agendas are author-owned,
versioned and append-only. ``decided`` separates what the author has settled as off-screen
fact from a tentative idea; nothing (no model, no adoption) ever settles it for the author.

When a node an agenda depends on changes, the agenda's recorded reaction is marked for
review with the changed nodes; only the author records a new reaction (comply, refuse,
negotiate, leave), and only then is its basis restamped. The board, the impact preview and
the long-dormant list are read-only and make no model request.
"""

from typing import Annotated, Literal, Self

from pydantic import Field, StringConstraints, model_validator

from aiwebnovel.domain.errors import DomainError
from aiwebnovel.story_control.models import (
    ControlModel,
    EndingOption,
    GoalLine,
    GoalStage,
    Identifier,
    NodeKey,
    NodeVersion,
    Note,
    Stored,
    ThreadDisposition,
    ThreadStatus,
    Title,
    _unique,
)

MAX_AGENDAS = 1000
MAX_ALLIANCES = 20
MAX_MISJUDGMENTS = 10
MAX_AGENDA_DEPENDENCIES = 20
DEFAULT_DORMANT_AFTER = 10
MAX_DORMANT_ITEMS = 300

Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
AllianceKind = Literal["ally", "rival", "uncertain", "uses"]
ReactionKind = Literal["undecided", "comply", "refuse", "negotiate", "leave"]
AgendaStatus = Literal["active", "departed"]


class AgendaInvalid(DomainError):
    message = "The supporting character agenda or one of its references is invalid."


class AgendaNotFound(DomainError):
    message = "The supporting character agenda was not found."


class AgendaVersionConflict(DomainError):
    message = "The supporting character agenda changed. Reload it before saving."


class Alliance(ControlModel):
    character_id: Identifier
    kind: AllianceKind = "ally"
    note: Note = ""

    def _texts(self) -> list[str]:
        return [self.note]


class Misjudgment(ControlModel):
    """What the character wrongly believes; may point at a P1-01 proposition."""

    about: Short
    belief: Short
    proposition_id: Identifier | None = None

    def _texts(self) -> list[str]:
        return [self.about, self.belief]


class Reaction(ControlModel):
    kind: ReactionKind = "undecided"
    text: Note = ""
    reason: Note = ""

    def _texts(self) -> list[str]:
        return [self.text, self.reason]

    @model_validator(mode="after")
    def explained(self) -> Self:
        if self.kind != "undecided" and not self.reason.strip():
            raise ValueError("A reaction records why the character reacts so.")
        return self


class AgendaDocument(ControlModel):
    character_id: Identifier
    title: Title
    plan: Note = ""
    goal: Note = ""
    alliances: list[Alliance] = Field(default_factory=list, max_length=MAX_ALLIANCES)
    misjudgments: list[Misjudgment] = Field(default_factory=list, max_length=MAX_MISJUDGMENTS)
    # Plan nodes (usually the protagonist's choices) this agenda reacts to.
    depends_on: list[NodeKey] = Field(default_factory=list, max_length=MAX_AGENDA_DEPENDENCIES)
    consequences: list[NodeKey] = Field(default_factory=list, max_length=MAX_AGENDA_DEPENDENCIES)
    reaction: Reaction = Field(default_factory=Reaction)
    # Settled off-screen fact (True) or a tentative idea (False); never set by a model.
    decided: bool = False
    status: AgendaStatus = "active"
    note: Note = ""
    archived: bool = False
    withdraw_reason: Note = ""

    def _texts(self) -> list[str]:
        return [self.title, self.plan, self.goal, self.note, self.withdraw_reason]

    @model_validator(mode="after")
    def consistent(self) -> Self:
        allies = [item.character_id for item in self.alliances]
        if not _unique(self.consequences):
            raise ValueError("Duplicate consequence")
        if not _unique(allies) or self.character_id in allies or not _unique(self.depends_on):
            raise ValueError("Alliances and dependencies must not repeat or name oneself.")
        if self.archived != bool(self.withdraw_reason.strip()):
            raise ValueError("Only a withdrawn agenda records why, and it must.")
        if self.status == "departed" and self.reaction.kind != "leave":
            raise ValueError("A departed character's reaction is to leave.")
        return self


class SaveAgenda(AgendaDocument):
    # The author confirms the reaction still holds after its dependencies changed.
    reconfirm: bool = False


class StoryAgenda(Stored, AgendaDocument):
    kind: Literal["agenda"] = "agenda"
    # Server-managed: versions of ``depends_on`` when the reaction was last decided.
    basis: list[NodeVersion] = Field(default_factory=list)


class AgendaRevision(ControlModel):
    version: int
    revision_id: str
    created_at: str
    item: StoryAgenda


class AgendaHistory(ControlModel):
    project_id: str
    agenda_id: str
    revisions: list[AgendaRevision]


# ---------------------------------------------------------------------------- read models


class ChangedNode(ControlModel):
    key: str
    title: str
    # changed: the node has a different version now; removed: it is gone or withdrawn.
    change: Literal["changed", "removed"]


class SceneRef(ControlModel):
    title: str
    chapter_id: str | None
    chapter_title: str | None
    scene_id: str | None
    problem: Literal["missing_chapter"] | None


class StageView(ControlModel):
    key: str
    stage: GoalStage
    version: str
    needs_review: bool
    changed: list[ChangedNode]
    scenes: list[SceneRef]


class LineView(ControlModel):
    goal_id: str
    goal_version: int
    title: str
    scope: Literal["book", "volume"]
    volume_id: str | None
    line: GoalLine
    status: Literal["active", "archived"]
    conflict: str
    # Book goals only: decided when the author wrote an outcome; undecided otherwise.
    ending: Literal["decided", "undecided", "not_applicable"]
    outcome: str
    ending_options: list[EndingOption]
    stages: list[StageView]


class AgendaView(ControlModel):
    agenda: StoryAgenda
    character_name: str | None
    ally_names: dict[str, str]
    needs_review: bool
    changed: list[ChangedNode]


class DormantItem(ControlModel):
    kind: Literal["thread", "promise", "character", "agenda"]
    key: str
    title: str
    last_chapter_id: str | None
    last_chapter_title: str | None
    # Written chapters since the last touch; None when no record says where it was last.
    gap: int | None
    reason: str


class ThreadTurns(ControlModel):
    thread_id: str
    title: str
    status: ThreadStatus
    version: int
    dispositions: list[ThreadDisposition]


class BookPlanBoard(ControlModel):
    project_id: str
    lines: list[LineView]
    agendas: list[AgendaView]
    threads: list[ThreadTurns]
    dormant_after: int
    last_written_chapter_id: str | None
    dormant: list[DormantItem]
    dormant_unknown: list[DormantItem]
    # Decisions still waiting for the author (ending, undecided reactions, tentative agendas).
    open_decisions: list[str]


class ImpactItem(ControlModel):
    key: str
    kind: Literal["stage", "agenda", "scene", "result"]
    title: str
    via: str
    depth: int


class ImpactPreview(ControlModel):
    project_id: str
    key: str
    title: str
    affected: list[ImpactItem]
    # Plan stages and agendas outside the change; they keep their order and basis.
    unaffected_stages: int
    unaffected_agendas: int
