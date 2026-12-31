"""Author-owned long-form story control contracts (plans, plot threads, timeline, recall).

Everything here is entered or changed by the author. Plans and plot threads are writing
guidance, never confirmed story facts; recall policies only choose among facts the author
already confirmed. No contract in this module causes a model request.
"""

import hashlib
import json
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from aiwebnovel.domain.errors import DomainError
from aiwebnovel.story_memory.models import RecallPinsInvalid as RecallPinsInvalid
from aiwebnovel.story_memory.models import RecallSplitPlan

Identifier = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,60}$")]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Note = Annotated[str, StringConstraints(max_length=2000)]
Quote = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
SceneKey = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]

MAX_PINNED = 24
MAX_EXCLUDED = 200
RECALL_ITEM_LIMIT = 24
RECALL_CHARACTER_LIMIT = 10_000

GoalScope = Literal["book", "volume"]
GoalStatus = Literal["active", "archived"]
LinkStatus = Literal["planned", "reflected", "deferred", "abandoned"]
ThreadStatus = Literal["planned", "planted", "advancing", "paid_off", "abandoned"]
ThreadPriority = Literal["high", "normal", "low"]
# P1-06 adds "partial_payoff": a quoted partial payoff (部分兑现) that keeps the thread open.
AnchorRole = Literal["setup", "advance", "payoff", "partial_payoff"]
# F03 batch extraction proposes only these original attributes; the model prompt is unchanged.
ExtractedStateAttribute = Literal["identity", "injury", "possession", "knowledge", "other"]
# P1-02 adds situation kinds to the same author-owned character state intervals, so adopted
# F03 states and author-entered situation items stay one authority (one record type).
StateAttribute = Literal[
    "identity",
    "injury",
    "possession",
    "knowledge",
    "other",
    "relation",
    "status",
    "promise",
    "ability_cost",
    "location",
    "resource",
    "choice",
    "stance",
]
# possession only: owns, merely holds, lent out to / borrowed from the counterpart character.
Holding = Literal["owns", "holds", "lent_out", "borrowed"]
MEASURED_ATTRIBUTES: frozenset[str] = frozenset({"relation", "resource"})
MAX_STATE_EVIDENCE = 10
ControlKind = Literal["goal", "thread", "event", "state", "recall_policy"]
# P1-06: one node of the whole-book plan that a stage or a supporting character's agenda can
# depend on. A stage is addressed inside its goal (``stage:<goal>/<stage>``).
NODE_KEY_PATTERN = (
    r"^(goal|thread|event|state):[A-Za-z0-9_-]{1,60}$"
    r"|^stage:[A-Za-z0-9_-]{1,60}/[A-Za-z0-9_-]{1,60}$"
)
NodeKey = Annotated[str, StringConstraints(pattern=NODE_KEY_PATTERN)]
GoalLine = Literal["main", "sub", "unspecified"]
StageStatus = Literal["planned", "in_progress", "reached", "deferred", "abandoned"]
DispositionKind = Literal["delayed", "transformed", "partial_payoff", "paid_off", "abandoned"]
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
MAX_STAGES = 30
MAX_STAGE_DEPENDENCIES = 20
MAX_ENDING_OPTIONS = 5
MAX_DISPOSITIONS = 50
# P1-04: material keys an author can pin or exclude for one chapter beside fact pins.
SELECTION_KEY_PATTERN = (
    r"^(event|stance|state|thread|goal|entity|proposition):[A-Za-z0-9_-]{1,60}$"
    r"|^source:(story_bible|outline|volume|project|characters|previous_chapter)$"
)
SelectionKey = Annotated[str, StringConstraints(pattern=SELECTION_KEY_PATTERN)]
EXCLUDABLE_SOURCES = frozenset(
    {"story_bible", "outline", "volume", "project", "characters", "previous_chapter"}
)
MAX_SELECTION_KEYS = 200


class StoryControlConflict(DomainError):
    message = "The story plan changed. Reload it before saving."


class StoryControlInvalid(DomainError):
    message = "The story plan input or one of its references is invalid."


class StoryControlNotFound(DomainError):
    message = "The story plan item is unavailable."


class PlotThreadVersionConflict(DomainError):
    message = "The plot thread changed. Reload it before recording its turn."


class StoryControlCycle(DomainError):
    message = "The goal or event relations would form a cycle."


class ControlModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    def _texts(self) -> list[str]:
        return []

    @model_validator(mode="after")
    def safe_text(self) -> Self:
        # Reject controls and unpaired surrogates that cannot safely cross a model boundary.
        for text in self._texts():
            if any((ord(c) < 32 and c not in "\n\r\t") or 0xD800 <= ord(c) <= 0xDFFF for c in text):
                raise ValueError("Text contains unsupported control characters.")
        return self


def _unique(values: list[str]) -> bool:
    return len(values) == len(set(values))


class GoalLink(ControlModel):
    chapter_id: Identifier
    status: LinkStatus = "planned"
    chapter_revision_id: Identifier | None = None
    quote: Quote | None = None
    note: Note = ""

    def _texts(self) -> list[str]:
        return [self.note, self.quote or ""]

    @model_validator(mode="after")
    def evidence_pair(self) -> Self:
        if (self.quote is None) != (self.chapter_revision_id is None):
            raise ValueError("Evidence needs both a quote and its chapter revision.")
        return self


class NodeVersion(ControlModel):
    """The version of one depended-on node when the author last confirmed the dependent.

    ``version`` is the stored version number of a goal, thread, event or state, or the
    content hash of a stage; ``None`` records that the node did not exist then.
    """

    key: NodeKey
    version: str | None


class RequiredScene(ControlModel):
    title: Title
    chapter_id: Identifier | None = None
    # A chapter-plan scene id inside ``chapter_id``; unchecked labels are allowed.
    scene_id: Identifier | None = None
    note: Note = ""

    def _texts(self) -> list[str]:
        return [self.title, self.note]

    @model_validator(mode="after")
    def placed(self) -> Self:
        if self.scene_id is not None and self.chapter_id is None:
            raise ValueError("A planned scene belongs to one chapter.")
        return self


class GoalStage(ControlModel):
    """P1-06: one stage change of a main or sub line, its payoff conditions and scenes.

    ``basis`` is server-managed: the versions of ``depends_on`` when the stage was last
    written or explicitly reconfirmed. A client-sent basis is ignored.
    """

    id: Identifier
    title: Title
    change: Note = ""
    payoff_conditions: list[Short] = Field(default_factory=list, max_length=10)
    required_scenes: list[RequiredScene] = Field(default_factory=list, max_length=10)
    depends_on: list[NodeKey] = Field(default_factory=list, max_length=MAX_STAGE_DEPENDENCIES)
    status: StageStatus = "planned"
    reason: Note = ""
    basis: list[NodeVersion] = Field(default_factory=list, max_length=MAX_STAGE_DEPENDENCIES)

    def _texts(self) -> list[str]:
        return [self.title, self.change, self.reason, *self.payoff_conditions]

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if not _unique(self.depends_on) or not _unique(self.payoff_conditions):
            raise ValueError("Dependencies and payoff conditions must not repeat.")
        if self.status in ("deferred", "abandoned") and not self.reason.strip():
            raise ValueError("A deferred or abandoned stage records why.")
        return self

    def content(self) -> dict[str, object]:
        return self.model_dump(mode="json", exclude={"basis"})


def stage_version(stage: GoalStage) -> str:
    """Content version of one stage; its basis and other stages never change it."""
    return hashlib.sha256(
        json.dumps(stage.content(), ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


class EndingOption(ControlModel):
    """A candidate ending the author keeps open; never the decided outcome."""

    id: Identifier
    title: Title
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    source: Literal["author", "blueprint"] = "author"

    def _texts(self) -> list[str]:
        return [self.title, self.text]


class GoalDocument(ControlModel):
    scope: GoalScope
    volume_id: Identifier | None = None
    parent_goal_ids: list[Identifier] = Field(default_factory=list, max_length=20)
    title: Title
    conflict: Note = ""
    desire: Note = ""
    obstacle: Note = ""
    turn: Note = ""
    outcome: Note = ""
    opening_state: Note = ""
    target_characters: int | None = Field(default=None, ge=1, le=10_000_000)
    status: GoalStatus = "active"
    links: list[GoalLink] = Field(default_factory=list, max_length=100)
    # P1-06. Goals saved before P1-06 read back as an unspecified line without stages or
    # ending options. ``outcome`` stays the author's decided ending; options never fill it.
    line: GoalLine = "unspecified"
    stages: list[GoalStage] = Field(default_factory=list, max_length=MAX_STAGES)
    ending_options: list[EndingOption] = Field(default_factory=list, max_length=MAX_ENDING_OPTIONS)

    def _texts(self) -> list[str]:
        return [
            self.title,
            self.conflict,
            self.desire,
            self.obstacle,
            self.turn,
            self.outcome,
            self.opening_state,
        ]

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if (self.scope == "volume") != (self.volume_id is not None):
            raise ValueError("Only a volume goal names a volume.")
        if not _unique(self.parent_goal_ids) or not _unique([i.chapter_id for i in self.links]):
            raise ValueError("Parent goals and linked chapters must not repeat.")
        if not _unique([item.id for item in self.stages or []]) or not _unique(
            [item.id for item in self.ending_options or []]
        ):
            raise ValueError("Stages and ending options must not repeat.")
        if self.ending_options and self.scope != "book":
            raise ValueError("Only a book goal keeps ending options.")
        return self


class SaveGoal(GoalDocument):
    expected_version: int = Field(ge=0)
    # P1-06: omitted (None) keeps the saved line, stages and ending options, so clients that
    # only edit the original goal fields never drop them.
    line: GoalLine | None = None  # type: ignore[assignment]
    stages: list[GoalStage] | None = Field(  # type: ignore[assignment]
        default=None, max_length=MAX_STAGES
    )
    ending_options: list[EndingOption] | None = Field(  # type: ignore[assignment]
        default=None, max_length=MAX_ENDING_OPTIONS
    )
    # Stages whose dependencies the author confirmed still hold; their basis is restamped.
    reconfirm_stage_ids: list[Identifier] = Field(default_factory=list, max_length=MAX_STAGES)


class EvidenceAnchor(ControlModel):
    role: AnchorRole
    chapter_id: Identifier
    chapter_revision_id: Identifier
    quote: Quote

    def _texts(self) -> list[str]:
        return [self.quote]


class ThreadDisposition(ControlModel):
    """P1-06: one recorded turn of a plot thread (延迟、变形、部分兑现、回收、放弃), with why.

    Appended by the disposition action only; ``previous`` keeps what it replaced.
    """

    kind: DispositionKind
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    at: str
    previous_title: str
    previous_content: str
    previous_status: ThreadStatus
    previous_payoff_chapter_id: Identifier | None = None
    previous_payoff_volume_id: Identifier | None = None
    evidence: EvidenceAnchor | None = None

    def _texts(self) -> list[str]:
        return [self.reason]


class ThreadDocument(ControlModel):
    title: Title
    content: Note = ""
    character_ids: list[Identifier] = Field(default_factory=list, max_length=20)
    planned_setup_chapter_id: Identifier | None = None
    planned_payoff_chapter_id: Identifier | None = None
    planned_payoff_volume_id: Identifier | None = None
    priority: ThreadPriority = "normal"
    status: ThreadStatus = "planned"
    note: Note = ""
    anchors: list[EvidenceAnchor] = Field(default_factory=list, max_length=30)
    # P1-06: earlier threads read back with no recorded dispositions.
    dispositions: list[ThreadDisposition] = Field(default_factory=list, max_length=MAX_DISPOSITIONS)

    def _texts(self) -> list[str]:
        return [self.title, self.content, self.note]

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if not _unique(self.character_ids):
            raise ValueError("Characters must not repeat.")
        if self.planned_payoff_chapter_id is not None and self.planned_payoff_volume_id is not None:
            raise ValueError("Plan the payoff in one chapter or one volume.")
        roles = {anchor.role for anchor in self.anchors}
        if self.status in ("planted", "advancing") and "setup" not in roles:
            raise ValueError("A planted thread needs setup evidence.")
        if self.status == "paid_off" and "payoff" not in roles:
            raise ValueError("A paid-off thread needs payoff evidence.")
        if self.status == "abandoned" and not self.note.strip():
            raise ValueError("Record why the thread was abandoned.")
        return self


class SaveThread(ThreadDocument):
    expected_version: int = Field(ge=0)
    # P1-06: dispositions are appended only by the disposition action. Omitted (None) keeps
    # them; a different list is refused so the history cannot be rewritten through a save.
    dispositions: list[ThreadDisposition] | None = Field(  # type: ignore[assignment]
        default=None, max_length=MAX_DISPOSITIONS
    )


class ThreadEvidence(ControlModel):
    chapter_id: Identifier
    chapter_revision_id: Identifier
    quote: Quote

    def _texts(self) -> list[str]:
        return [self.quote]


class DisposeThread(ControlModel):
    """P1-06 request: delay, transform, partially pay off, pay off or abandon a thread."""

    kind: DispositionKind
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    # delayed: the new planned payoff (exactly one of chapter or volume).
    payoff_chapter_id: Identifier | None = None
    payoff_volume_id: Identifier | None = None
    # transformed: the changed title and/or content.
    title: Title | None = None
    content: Note | None = None
    # partial_payoff / paid_off: verbatim evidence from the chapter's current saved text.
    evidence: ThreadEvidence | None = None

    def _texts(self) -> list[str]:
        return [self.reason, self.title or "", self.content or ""]

    @model_validator(mode="after")
    def consistent(self) -> Self:
        delay = self.payoff_chapter_id is not None or self.payoff_volume_id is not None
        change = self.title is not None or self.content is not None
        if (self.kind == "delayed") != delay or (
            delay and self.payoff_chapter_id is not None and self.payoff_volume_id is not None
        ):
            raise ValueError("Only a delay names exactly one new payoff chapter or volume.")
        if (self.kind == "transformed") != change:
            raise ValueError("Only a transformation changes the title or content.")
        if (self.kind in ("partial_payoff", "paid_off")) != (self.evidence is not None):
            raise ValueError("Only a (partial) payoff quotes its evidence.")
        return self


class EventDocument(ControlModel):
    title: Title
    description: Note = ""
    story_time: Annotated[str, StringConstraints(max_length=120)] = ""
    chapter_id: Identifier | None = None
    character_ids: list[Identifier] = Field(default_factory=list, max_length=20)
    after_event_ids: list[Identifier] = Field(default_factory=list, max_length=20)
    before_event_ids: list[Identifier] = Field(default_factory=list, max_length=20)
    archived: bool = False
    # P1-01. Every field below is optional; events saved before P1-01 have none of them and
    # read back as "unknown" (no simultaneity, no scene step, no viewpoint, main line).
    simultaneous_event_ids: list[Identifier] = Field(default_factory=list, max_length=20)
    # The scene inside the narrating chapter (a chapter-plan scene id or the author's label)
    # and the action step inside that scene; equal steps in one scene are simultaneous.
    scene_key: SceneKey | None = None
    scene_step: int | None = Field(default=None, ge=1, le=10_000)
    viewpoint_character_id: Identifier | None = None
    # Minimal branch marker: None is the shared main line; a label is an alternative line
    # that sees the main line plus itself and never another branch.
    branch_id: Identifier | None = None

    def _texts(self) -> list[str]:
        return [self.title, self.description, self.story_time, self.scene_key or ""]

    @model_validator(mode="after")
    def consistent(self) -> Self:
        relations = (self.after_event_ids, self.before_event_ids, self.simultaneous_event_ids)
        if not (_unique(self.character_ids) and all(_unique(item) for item in relations)) or (
            set(self.after_event_ids) & set(self.before_event_ids)
            or set(self.simultaneous_event_ids)
            & (set(self.after_event_ids) | set(self.before_event_ids))
        ):
            raise ValueError("Relations must not repeat or contradict each other.")
        if self.scene_key is not None and self.chapter_id is None:
            raise ValueError("A scene belongs to the chapter that narrates the event.")
        if self.scene_step is not None and self.scene_key is None:
            raise ValueError("An action step is counted inside one scene.")
        return self


class SaveEvent(EventDocument):
    expected_version: int = Field(ge=0)


class StateEvidence(ControlModel):
    chapter_id: Identifier
    chapter_revision_id: Identifier
    quote: Quote

    def _texts(self) -> list[str]:
        return [self.quote]


class StateDocument(ControlModel):
    character_id: Identifier
    attribute: StateAttribute
    label: Title
    value: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
    # P1-02: None means "when it began is unknown"; states saved before P1-02 always have one.
    start_event_id: Identifier | None = None
    end_event_id: Identifier | None = None
    fact_ids: list[Identifier] = Field(default_factory=list, max_length=12)
    # Withdrawn (no longer taking effect); a P1-02 withdrawal records why.
    archived: bool = False
    # P1-02. Every field below is optional; states saved before P1-02 read back without them
    # ("unknown": no counterpart, no measure, main line, no quoted evidence).
    # The other character a one-way relation, promise, loan or stance points at.
    target_character_id: Identifier | None = None
    # The author's own scale (trust -100..100, coins, charges left); never inferred.
    measure: int | None = Field(default=None, ge=-1_000_000_000, le=1_000_000_000)
    holding: Holding | None = None
    branch_id: Identifier | None = None
    evidence: list[StateEvidence] = Field(default_factory=list, max_length=MAX_STATE_EVIDENCE)
    note: Note = ""
    withdraw_reason: Note = ""

    def _texts(self) -> list[str]:
        return [self.label, self.value, self.note, self.withdraw_reason]

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if (
            self.start_event_id is not None and self.end_event_id == self.start_event_id
        ) or not _unique(self.fact_ids):
            raise ValueError("A state interval needs distinct start and end events.")
        if self.withdraw_reason and not self.archived:
            raise ValueError("Only a withdrawn state carries a withdrawal reason.")
        if self.target_character_id is not None and self.target_character_id == self.character_id:
            raise ValueError("The counterpart must be someone else.")
        if self.attribute == "relation" and self.target_character_id is None:
            raise ValueError("A one-way relation names the other character.")
        if self.holding is not None and self.attribute != "possession":
            raise ValueError("Only a possession records how it is held.")
        if self.holding in ("lent_out", "borrowed") and self.target_character_id is None:
            raise ValueError("A loan names the other character.")
        if self.measure is not None and self.attribute not in MEASURED_ATTRIBUTES:
            raise ValueError("Only relations and resources carry a measure.")
        if len({(item.chapter_id, item.quote) for item in self.evidence}) != len(self.evidence):
            raise ValueError("Evidence must not repeat.")
        return self


class SaveState(StateDocument):
    expected_version: int = Field(ge=0)


class UpdateState(StateDocument):
    """PUT body: the version may come from ``If-Match`` instead of the legacy body field."""

    expected_version: int | None = Field(default=None, ge=0)


class RecallPolicyDocument(ControlModel):
    pinned_fact_ids: list[Identifier] = Field(default_factory=list, max_length=MAX_PINNED)
    excluded_fact_ids: list[Identifier] = Field(default_factory=list, max_length=MAX_EXCLUDED)
    # P1-04: other selected material (events, stances, states, threads, goals, terms) and
    # broad sources. Policies saved before P1-04 read back with both lists empty.
    pinned_items: list[SelectionKey] = Field(default_factory=list, max_length=MAX_PINNED)
    excluded_items: list[SelectionKey] = Field(default_factory=list, max_length=MAX_SELECTION_KEYS)

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if (
            not _unique(self.pinned_fact_ids)
            or not _unique(self.excluded_fact_ids)
            or set(self.pinned_fact_ids) & set(self.excluded_fact_ids)
        ):
            raise ValueError("A fact is either pinned or excluded, once.")
        pinned, excluded = self.pinned_items or [], self.excluded_items or []
        if (
            not _unique(pinned)
            or not _unique(excluded)
            or set(pinned) & set(excluded)
            or any(item.startswith("source:") for item in pinned)
        ):
            raise ValueError("A material is either pinned or excluded, once.")
        return self


class SaveRecallPolicy(RecallPolicyDocument):
    expected_version: int = Field(ge=0)
    # Omitted (None) keeps the saved P1-04 material choices, so a client that only edits
    # fact pins never silently drops them.
    pinned_items: list[SelectionKey] | None = Field(  # type: ignore[assignment]
        default=None, max_length=MAX_PINNED
    )
    excluded_items: list[SelectionKey] | None = Field(  # type: ignore[assignment]
        default=None, max_length=MAX_SELECTION_KEYS
    )


class Stored(ControlModel):
    id: Identifier
    revision_id: Identifier
    project_id: Identifier
    version: int = Field(ge=1)
    created_at: str
    updated_at: str


class Goal(Stored, GoalDocument):
    kind: Literal["goal"] = "goal"


class Thread(Stored, ThreadDocument):
    kind: Literal["thread"] = "thread"


class Event(Stored, EventDocument):
    kind: Literal["event"] = "event"


class State(Stored, StateDocument):
    kind: Literal["state"] = "state"


class RecallPolicy(Stored, RecallPolicyDocument):
    kind: Literal["recall_policy"] = "recall_policy"
    chapter_id: Identifier


ControlItem = Goal | Thread | Event | State | RecallPolicy

# ---------------------------------------------------------------------------
# Read models.


class LinkView(ControlModel):
    chapter_id: str
    chapter_title: str | None
    status: LinkStatus
    note: str
    quote: str | None
    chapter_revision_id: str | None
    # missing: the chapter left this project; evidence_stale: the quoted text changed.
    problem: Literal["missing", "evidence_stale"] | None


class GoalView(ControlModel):
    goal: Goal
    links: list[LinkView]
    child_goal_ids: list[str]
    reflected: int
    open_links: int


class VolumeOption(ControlModel):
    volume_id: str
    title: str
    position: int


class ChapterOption(ControlModel):
    chapter_id: str
    volume_id: str
    title: str
    volume_position: int
    position: int
    revision_id: str


class CharacterOption(ControlModel):
    character_id: str
    name: str


class ArcPlan(ControlModel):
    project_id: str
    goals: list[GoalView]
    # Choices for the author's forms; titles only, never manuscript text.
    volumes: list[VolumeOption]
    chapters: list[ChapterOption]
    characters: list[CharacterOption]


class AnchorView(ControlModel):
    anchor: EvidenceAnchor
    chapter_title: str | None
    stale: bool


class ThreadView(ControlModel):
    thread: Thread
    anchors: list[AnchorView]
    evidence_stale: bool
    due: bool
    due_reason: str | None


class EventView(ControlModel):
    event: Event
    story_order: int
    narrative_position: list[int] | None
    chapter_title: str | None
    # P1-01: other active events at the same story moment (explicit or same scene step).
    simultaneous_with: list[str] = Field(default_factory=list)
    # False when no relation orders this event against any other: its place is a tie-break.
    order_known: bool = True


class StateView(ControlModel):
    state: State
    invalid_fact_ids: list[str]


class TimelineWarning(ControlModel):
    kind: Literal["state_overlap", "state_order_unknown"]
    state_ids: list[str]
    message: str


class Timeline(ControlModel):
    project_id: str
    threads: list[ThreadView]
    events: list[EventView]
    states: list[StateView]
    warnings: list[TimelineWarning]


class ChapterGuide(ControlModel):
    chapter_id: str
    project_id: str
    goals: list[GoalView]
    setup_threads: list[ThreadView]
    payoff_threads: list[ThreadView]
    due_threads: list[ThreadView]


class FactHit(ControlModel):
    id: str
    revision_id: str
    chapter_id: str
    chapter_title: str | None
    title: str
    text: str
    quote: str
    status: Literal["pending", "confirmed", "rejected"]
    stale: bool
    recallable_here: bool | None


class FactSearchPage(ControlModel):
    items: list[FactHit]
    total: int
    offset: int
    limit: int


RecallReason = Literal["pinned", "related"]
OmitReason = Literal[
    "excluded",
    "budget",
    "pin_not_confirmed",
    "pin_stale",
    "pin_not_earlier",
    "pin_missing",
    "pin_over_budget",
    # P4-02: linked only to a same-name term the request attributes to another thing.
    "same_name_other",
]


class RecallChoice(ControlModel):
    id: str
    revision_id: str
    chapter_id: str
    title: str
    reason: RecallReason
    characters: int
    # C-4: cosine similarity when related facts were ranked semantically.
    similarity: float | None = None


class RecallOmission(ControlModel):
    id: str
    title: str | None
    reason: OmitReason


class RecallPreview(ControlModel):
    chapter_id: str
    policy_version: int
    selected: list[RecallChoice]
    omitted: list[RecallOmission]
    omitted_total: int
    excluded_total: int
    used_characters: int
    character_limit: int
    item_limit: int
    # True when a pinned fact is invalid or over budget: preparing a task is refused.
    blocked: bool
    # C-4: deterministic, semantic (valid author-built index) or fallback (index missing
    # or out of date; ``semantic_note`` says why). Pins and exclusions apply in every mode.
    mode: Literal["deterministic", "semantic", "fallback"] = "deterministic"
    semantic_note: str | None = None
    # P4-02: when the pins block preparation, how to split the request or which to unpin.
    split_plan: RecallSplitPlan | None = None


class RecallPreviewInput(RecallPolicyDocument):
    pass


class RecallPolicyState(ControlModel):
    chapter_id: str
    version: int
    pinned_fact_ids: list[str]
    excluded_fact_ids: list[str]
    updated_at: str | None
    pinned_items: list[str] = Field(default_factory=list)
    excluded_items: list[str] = Field(default_factory=list)
