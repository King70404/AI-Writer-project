"""P1-07 收场、纠错与后文复核: chapter closure extraction, layered summaries, impact review.

A *closure* is a candidate record. Preparing one freezes either a chosen range of one
chapter's saved text (``scope=chapter``) or the current child summaries of one volume or of
the whole book (``scope=volume``/``book``); it never calls a model. One explicit, metered
send (usage operation ``story_closure``) returns cards:

* chapter scope: changes with a verbatim quote (event, resource, cognition, relation,
  foreshadow), one summary per planned scene and one chapter summary;
* volume/book scope: one rolled-up summary of the frozen child summaries.

Cards are candidates. Every card is checked against the frozen text (quote location) and
the current records (duplicates and conflicts) without any model. Only the cards the
author adopts are written, each through the normal story control validation (events,
character state intervals, propositions and stances, plot thread evidence) or as a summary
revision that records its coverage and source. Nothing here writes manuscript text.

Impact review lists, for one changed source (a chapter's text, a fact, an event, a stance,
a proposition, a state, a thread or a retrieval term), what *definitely* cites an old
version (stale) apart from what *may* be affected (same characters or terms later in the
story). The author records keep / add setup (a planned plot thread) / local rewrite; no
decision rewrites later text.
"""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from aiwebnovel.domain.errors import DomainError
from aiwebnovel.story_control.models import Holding, Identifier

MAX_CLOSURES_PER_PROJECT = 500
MAX_CLOSURE_CHARACTERS = 30_000
MAX_OUTPUT_CHARACTERS = 40_000
CLOSURE_OUTPUT_LIMIT = 8_000
EVIDENCE_LIMIT = 20_000
MAX_CHANGES = 30
MAX_SCENES = 12
MAX_FROZEN_NAMES = 200
MAX_FROZEN_THREADS = 200
MAX_FROZEN_PROPOSITIONS = 200
MAX_CHILD_SUMMARIES = 400
MAX_SUMMARIES_PER_PROJECT = 5000
MAX_IMPACT_REVIEWS_PER_PROJECT = 20_000
MAX_IMPACT_ITEMS = 300
EXCERPT_RADIUS = 40

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Text = Annotated[str, StringConstraints(max_length=1000)]
Quote = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
SummaryText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
ClosureScope = Literal["chapter", "volume", "book"]
ClosureStatus = Literal["ready", "running", "completed", "failed"]
ChangeKind = Literal["event", "resource", "cognition", "relation", "foreshadow"]
CHANGE_KINDS: tuple[ChangeKind, ...] = ("event", "resource", "cognition", "relation", "foreshadow")
ThreadRole = Literal["setup", "advance", "partial_payoff", "payoff"]
CognitionAttitude = Literal["aware", "believes", "doubts", "disbelieves", "knows_false", "asserts"]
CognitionChannel = Literal["witnessed", "heard", "told", "read", "inferred", "narrated", "unknown"]
SummaryLevel = Literal["scene", "chapter", "volume", "book"]
CardProblem = Literal[
    "quote_not_found",
    "unknown_character",
    "unknown_thread",
    "unknown_proposition",
    "unknown_scene",
    "bad_event_ref",
    "thread_closed",
    "duplicate",
    "duplicate_card",
    "conflict",
]
# Issues that only warn: the author may still adopt (a conflict needs an acknowledgement).
SOFT_PROBLEMS: frozenset[str] = frozenset({"conflict"})
AdoptAction = Literal["created", "appended", "replaced"]
ImpactCertainty = Literal["stale", "possible"]
ImpactCategory = Literal[
    "text", "candidate", "handoff", "summary", "retrieval", "review", "record", "extraction"
]
ReviewDecision = Literal["keep", "setup", "rewrite"]
IMPACT_KEY_PATTERN = (
    r"^(chapter|fact|event|stance|proposition|state|thread|entity):[A-Za-z0-9_-]{1,60}$"
)
ImpactKey = Annotated[str, StringConstraints(pattern=IMPACT_KEY_PATTERN)]
ITEM_KEY_PATTERN = r"^[a-z_]{1,20}:[A-Za-z0-9_:/-]{1,130}$"
ItemKey = Annotated[str, StringConstraints(pattern=ITEM_KEY_PATTERN)]


class ClosureConflict(DomainError):
    message = "The closure is not in a state that allows this action. Reload it."


class ClosureVersionConflict(DomainError):
    message = "The closure changed. Reload it before saving."


class ClosureStale(DomainError):
    message = "The frozen text or summaries changed after preparation. Prepare again."


class ClosureInvalid(DomainError):
    message = "The closure request is invalid."


class ClosureNotFound(DomainError):
    message = "The closure is unavailable."


class ClosureConsentRequired(DomainError):
    message = "Confirm sending the frozen closure request to the cloud model."


class ClosureCardInvalid(DomainError):
    message = "A selected card is invalid, duplicated or conflicts without acknowledgement."


class ClosureOutputInvalid(DomainError):
    message = "The model reply was not valid closure JSON; it was kept as evidence."


class SummaryNotFound(DomainError):
    message = "The summary is unavailable."


class SummaryVersionConflict(DomainError):
    message = "The summary changed. Reload it before saving."


class SummaryInvalid(DomainError):
    message = "The summary input is invalid."


class ImpactChanged(DomainError):
    message = "The change or the affected item moved on. Reload the impact list."


class ImpactInvalid(DomainError):
    message = "The impact request is invalid."


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


def safe(texts: list[str]) -> None:
    for text in texts:
        if any((ord(c) < 32 and c not in "\n\r\t") or 0xD800 <= ord(c) <= 0xDFFF for c in text):
            raise ValueError("Text contains unsupported control characters.")


# ---------------------------------------------------------------------------- model output


EVENT_REF_PATTERN = r"^change:[0-9]{1,2}$"


class ChangeCard(Strict):
    """One change the selected text shows; kind-specific fields are checked below.

    * event: ``title`` (what happens), ``detail``, ``character_ids`` taking part.
    * resource: ``character_id`` holds/spends ``title`` with value ``detail``; optional
      ``measure``, ``holding`` and ``target_character_id`` (lent to / borrowed from).
    * relation: ``character_id`` towards ``target_character_id``: ``title`` (e.g. 信任)
      with value ``detail`` and optional ``measure``.
    * cognition: ``holder`` (a character or the reader) now ``attitude`` the claim
      ``detail`` (or the existing ``proposition_id``), learned via ``channel`` from
      ``source_character_id``.
    * foreshadow: ``thread_id`` (an existing open thread) gets ``role``; without a
      thread id it is a new thread titled ``title`` planted here (role ``setup``).

    ``event_ref`` points at another card (``change:N``) of kind event: the moment this
    change takes effect. Without it, when the change began stays unknown.
    """

    kind: ChangeKind
    quote: Quote
    title: Title
    detail: Text = ""
    scene_id: Identifier | None = None
    character_ids: list[Identifier] = Field(default_factory=list, max_length=12)
    character_id: Identifier | None = None
    target_character_id: Identifier | None = None
    measure: int | None = Field(default=None, ge=-1_000_000_000, le=1_000_000_000)
    holding: Holding | None = None
    holder: Literal["character", "reader"] | None = None
    attitude: CognitionAttitude | None = None
    channel: CognitionChannel = "unknown"
    source_character_id: Identifier | None = None
    proposition_id: Identifier | None = None
    thread_id: Identifier | None = None
    role: ThreadRole | None = None
    event_ref: Annotated[str, StringConstraints(pattern=EVENT_REF_PATTERN)] | None = None

    @model_validator(mode="after")
    def checked(self) -> Self:
        safe([self.quote, self.title, self.detail])
        if len(set(self.character_ids)) != len(self.character_ids):
            raise ValueError("Characters must not repeat.")
        kind = self.kind
        if kind == "event":
            if self.event_ref is not None:
                raise ValueError("An event is its own moment.")
        elif self.character_ids:
            raise ValueError("Only an event lists its participants.")
        if kind in ("resource", "relation") and (
            self.character_id is None or not self.detail.strip()
        ):
            raise ValueError("A resource or relation names its character and value.")
        if kind == "relation" and (
            self.target_character_id is None or self.target_character_id == self.character_id
        ):
            raise ValueError("A relation points at another character.")
        if self.holding is not None and kind != "resource":
            raise ValueError("Only a resource records how it is held.")
        if self.holding in ("lent_out", "borrowed") and self.target_character_id is None:
            raise ValueError("A loan names the other character.")
        if self.measure is not None and (
            kind not in ("resource", "relation") or self.holding is not None
        ):
            raise ValueError("Only resources (not held objects) and relations carry a measure.")
        if kind == "cognition":
            if self.holder is None or self.attitude is None:
                raise ValueError("A cognition names its holder and attitude.")
            if (self.holder == "character") != (self.character_id is not None):
                raise ValueError("Only a character's cognition names the character.")
            if self.holder == "reader" and (
                self.attitude == "asserts" or self.source_character_id is not None
            ):
                raise ValueError("The reader cannot assert or be told by a character.")
            if self.proposition_id is None and not self.detail.strip():
                raise ValueError("A new claim needs its text.")
            if self.source_character_id is not None and self.source_character_id == (
                self.character_id
            ):
                raise ValueError("The source must be someone else.")
        elif any(
            item is not None
            for item in (self.holder, self.attitude, self.source_character_id, self.proposition_id)
        ):
            raise ValueError("Only a cognition carries a holder, attitude or claim.")
        if kind == "foreshadow":
            if self.role is None:
                raise ValueError("A foreshadow change names its role.")
            if self.thread_id is None and self.role != "setup":
                raise ValueError("A new thread is planted (setup).")
        elif self.thread_id is not None or self.role is not None:
            raise ValueError("Only a foreshadow change names a thread or role.")
        if kind in ("event", "foreshadow") and self.character_id is not None:
            raise ValueError("Events list participants; threads name no holder.")
        if kind not in ("resource", "relation") and self.target_character_id is not None:
            raise ValueError("Only resources and relations name a counterpart.")
        return self


class SceneSummaryCard(Strict):
    scene_id: Identifier
    text: SummaryText
    quote: Quote | None = None

    @model_validator(mode="after")
    def checked(self) -> Self:
        safe([self.text, self.quote or ""])
        return self


class ClosureOutput(Strict):
    changes: list[ChangeCard] = Field(default_factory=list, max_length=MAX_CHANGES)
    scene_summaries: list[SceneSummaryCard] = Field(default_factory=list, max_length=MAX_SCENES)
    chapter_summary: SummaryText | None = None
    # volume/book scope: the rolled-up summary of the frozen child summaries.
    summary: SummaryText | None = None
    notes: list[Annotated[str, StringConstraints(max_length=300)]] = Field(
        default_factory=list, max_length=8
    )

    @model_validator(mode="after")
    def checked(self) -> Self:
        safe(list(self.notes))
        if len({item.scene_id for item in self.scene_summaries}) != len(self.scene_summaries):
            raise ValueError("One summary per scene.")
        return self


# ---------------------------------------------------------------------------- frozen record


class FrozenScene(Strict):
    scene_id: str
    title: str
    version: str


class FrozenName(Strict):
    id: str
    name: str


class FrozenThread(Strict):
    id: str
    title: str
    status: str


class FrozenChild(Strict):
    """A child summary frozen for a volume/book roll-up (summary id at one revision)."""

    summary_id: str
    revision_id: str
    level: SummaryLevel
    target_id: str
    title: str
    text: str


class Gap(Strict):
    target_id: str
    title: str
    reason: str


class CardIssue(Strict):
    code: CardProblem
    detail: str


class Location(Strict):
    """Where a quote sits in the frozen text: offset into the chapter, paragraph number."""

    chapter_id: str
    offset: int
    paragraph: int
    occurrences: int
    excerpt: str


class AdoptReceipt(Strict):
    action: AdoptAction
    target_kind: Literal["event", "state", "stance", "thread", "summary"]
    target_id: str
    version: int
    edited: bool
    adopted_at: str
    # cognition: the proposition the stance holds (created here or reused).
    proposition_id: str | None = None


class CardView(Strict):
    key: str
    kind: str
    card: dict[str, object]
    original: dict[str, object]
    edited: bool
    location: Location | None
    issues: list[CardIssue]
    receipt: AdoptReceipt | None


class Closure(Strict):
    id: str
    project_id: str
    scope: ClosureScope
    status: ClosureStatus
    attempts: int = Field(ge=0, le=1)
    model: dict[str, str | int]
    author_request: str
    # chapter scope
    chapter_id: str | None = None
    chapter_title: str = ""
    revision_id: str | None = None
    range_start: int = 0
    range_end: int = 0
    content: str = ""
    scenes: list[FrozenScene] = Field(default_factory=list)
    characters: list[FrozenName] = Field(default_factory=list)
    threads: list[FrozenThread] = Field(default_factory=list)
    propositions: list[FrozenName] = Field(default_factory=list)
    # volume/book scope
    volume_id: str | None = None
    target_title: str = ""
    children: list[FrozenChild] = Field(default_factory=list)
    gaps: list[Gap] = Field(default_factory=list)
    output: ClosureOutput | None = None
    error: str | None = None
    evidence: str | None = None
    evidence_truncated: bool = False
    edits: dict[str, dict[str, object]] = Field(default_factory=dict)
    receipts: dict[str, AdoptReceipt] = Field(default_factory=dict)
    created_at: str
    updated_at: str


class ClosureView(Strict):
    id: str
    project_id: str
    version: int
    scope: ClosureScope
    status: ClosureStatus
    attempts: int
    model_name: str
    model_kind: str
    author_request: str
    chapter_id: str | None
    chapter_title: str
    revision_id: str | None
    range_start: int
    range_end: int
    characters_count: int
    scenes: list[FrozenScene]
    volume_id: str | None
    target_title: str
    children: list[dict[str, object]]
    gaps: list[Gap]
    # The frozen chapter text or a child summary changed since preparation.
    stale: bool
    notes: list[str]
    cards: list[CardView]
    error: str | None
    evidence: str | None
    evidence_truncated: bool
    request_preview: str
    created_at: str
    updated_at: str


class ClosureSummary(Strict):
    id: str
    version: int
    scope: ClosureScope
    status: ClosureStatus
    chapter_id: str | None
    volume_id: str | None
    title: str
    adopted: int
    created_at: str


class ClosureList(Strict):
    project_id: str
    items: list[ClosureSummary]


# ---------------------------------------------------------------------------- summaries


class Coverage(Strict):
    """One source a summary covers, at the exact version it was written from."""

    kind: Literal["chapter", "scene", "summary"]
    id: str
    version: str
    title: str
    chapter_id: str | None = None
    range_start: int | None = None
    range_end: int | None = None


class SummarySource(Strict):
    kind: Literal["closure", "author"]
    closure_id: str | None = None
    card_key: str | None = None
    model_name: str | None = None
    edited: bool = False


class SummaryDocument(Strict):
    level: SummaryLevel
    chapter_id: str | None = None
    scene_id: str | None = None
    volume_id: str | None = None
    title: str
    text: SummaryText
    coverage: list[Coverage] = Field(max_length=MAX_CHILD_SUMMARIES + 1)
    gaps: list[Gap] = Field(default_factory=list)
    # The chapter summary covers only part of the chapter text.
    partial: bool = False
    source: SummarySource
    status: Literal["active", "withdrawn"] = "active"
    withdraw_reason: str = ""

    @model_validator(mode="after")
    def checked(self) -> Self:
        safe([self.text, self.withdraw_reason])
        if (self.status == "withdrawn") != bool(self.withdraw_reason.strip()):
            raise ValueError("Only a withdrawn summary has a reason, and it needs one.")
        return self


class StorySummary(SummaryDocument):
    id: str
    revision_id: str
    project_id: str
    version: int = Field(ge=1)
    created_at: str
    updated_at: str


class StaleSource(Strict):
    kind: str
    id: str
    title: str
    reason: str


class SummaryView(Strict):
    summary: StorySummary
    # Coverage that no longer matches the current text, scene or child summary.
    stale: bool
    stale_sources: list[StaleSource]


class SummaryBoard(Strict):
    project_id: str
    summaries: list[SummaryView]


class SummaryRevisionView(Strict):
    version: int
    revision_id: str
    created_at: str
    item: StorySummary


class SummaryHistory(Strict):
    project_id: str
    summary_id: str
    revisions: list[SummaryRevisionView]


class EditSummary(Strict):
    """Author edit (text) or withdrawal (with reason); coverage is kept as it was."""

    text: SummaryText | None = None
    withdraw_reason: Reason | None = None

    @model_validator(mode="after")
    def checked(self) -> Self:
        safe([self.text or "", self.withdraw_reason or ""])
        if (self.text is None) == (self.withdraw_reason is None):
            raise ValueError("Edit the text or withdraw with a reason.")
        return self


# ---------------------------------------------------------------------------- impact


class ImpactLocation(Strict):
    chapter_id: str
    offset: int
    paragraph: int
    excerpt: str


class ImpactDecisionView(Strict):
    decision: ReviewDecision
    note: str
    thread_id: str | None
    at: str


class ImpactItem(Strict):
    item_key: str
    category: ImpactCategory
    certainty: ImpactCertainty
    title: str
    reason: str
    chapter_id: str | None
    chapter_title: str | None
    # Binds a decision to what the author saw (a revision id, a version, a text hash).
    item_version: str
    cited_version: str | None
    matched_terms: list[str]
    locations: list[ImpactLocation]
    decision: ImpactDecisionView | None


class ImpactReport(Strict):
    project_id: str
    key: str
    label: str
    exists: bool
    current_version: str | None
    # key@current_version; a decision only holds for the version it was made for.
    fingerprint: str
    change: str
    window: str
    terms: list[str]
    stale: list[ImpactItem]
    possible: list[ImpactItem]
    unaffected_chapters: int
    truncated: bool


class SetupPlan(Strict):
    title: Title
    content: Text = ""
    chapter_id: Identifier | None = None

    @model_validator(mode="after")
    def checked(self) -> Self:
        safe([self.title, self.content])
        return self


class RecordReview(Strict):
    key: ImpactKey
    fingerprint: Annotated[str, StringConstraints(min_length=3, max_length=200)]
    item_key: ItemKey
    item_version: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    decision: ReviewDecision
    note: Annotated[str, StringConstraints(max_length=1000)] = ""
    setup: SetupPlan | None = None

    @model_validator(mode="after")
    def checked(self) -> Self:
        safe([self.note])
        if (self.decision == "setup") != (self.setup is not None):
            raise ValueError("Only adding a setup plans its thread.")
        if self.decision == "rewrite" and not self.note.strip():
            raise ValueError("Say what to rewrite locally.")
        return self


class ImpactReviewRecord(Strict):
    id: str
    project_id: str
    key: str
    fingerprint: str
    item_key: str
    item_version: str
    decision: ReviewDecision
    note: str
    thread_id: str | None
    created_at: str


# ---------------------------------------------------------------------------- HTTP input


class PrepareClosure(Strict):
    profile_id: str = Field(min_length=1, max_length=100)
    scope: ClosureScope
    chapter_id: Identifier | None = None
    volume_id: Identifier | None = None
    # chapter scope: optional character offsets of the selected range (end exclusive).
    range_start: int | None = Field(default=None, ge=0, le=10_000_000)
    range_end: int | None = Field(default=None, ge=1, le=10_000_000)
    author_request: Annotated[str, StringConstraints(max_length=500)] = ""

    @model_validator(mode="after")
    def checked(self) -> Self:
        safe([self.author_request])
        if (self.scope == "chapter") != (self.chapter_id is not None):
            raise ValueError("Only a chapter closure names its chapter.")
        if (self.scope == "volume") != (self.volume_id is not None):
            raise ValueError("Only a volume summary names its volume.")
        if self.scope != "chapter" and (self.range_start is not None or self.range_end is not None):
            raise ValueError("Only a chapter closure selects a range.")
        if (self.range_start is None) != (self.range_end is None):
            raise ValueError("A range has a start and an end.")
        if (
            self.range_start is not None
            and self.range_end is not None
            and self.range_end <= self.range_start
        ):
            raise ValueError("A range ends after it starts.")
        return self


class SendClosure(Strict):
    cloud_consent: bool = False


CardKey = Annotated[
    str,
    StringConstraints(
        pattern=r"^(change:[0-9]{1,2}|scene_summary:[0-9]{1,2}|chapter_summary|rollup_summary)$"
    ),
]


class AdoptClosure(Strict):
    cards: list[CardKey] = Field(min_length=1, max_length=50)
    edits: dict[CardKey, dict[str, object]] = Field(default_factory=dict)
    # Cards whose conflict with a current record the author has seen and accepts.
    acknowledge_conflicts: list[CardKey] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def checked(self) -> Self:
        if (
            len(set(self.cards)) != len(self.cards)
            or any(key not in self.cards for key in self.edits)
            or any(key not in self.cards for key in self.acknowledge_conflicts)
        ):
            raise ValueError("Cards must not repeat; edits and acknowledgements are selected.")
        return self
