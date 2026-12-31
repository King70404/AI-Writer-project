"""Bounded persistent contracts; model suggestions never confirm story facts."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Annotated, Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from aiwebnovel.ai_writing.application.workflow_models import ModelSnapshot
from aiwebnovel.ai_writing.scene_goal import SceneTargetRecord
from aiwebnovel.domain.errors import DomainError
from aiwebnovel.team_review.target_models import ReviewTargetRef, TargetLocation

Identifier = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,60}$")]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
Quote = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class MemoryConflict(DomainError):
    message = "Memory or its source changed. Reload before continuing."


class MemoryNotFound(DomainError):
    message = "Story memory is unavailable."


class MemoryInvalid(DomainError):
    message = "Memory input or model output is invalid."


class MemoryConsentRequired(DomainError):
    message = "Explicit consent is required for this cloud request."


class RecallPinsInvalid(DomainError):
    message = (
        "A pinned fact is no longer valid or the pinned facts exceed the recall budget. "
        "Adjust the recall policy before preparing."
    )

    def __init__(self, details: Mapping[str, object] | None = None) -> None:
        super().__init__()
        # P4-02: the refusal carries a structured split plan (``split_plan``) and a
        # ``suggestion``; older callers that raise it bare keep the original contract.
        self.details: dict[str, object] = dict(details or {})


class RecallPinCost(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    title: str | None
    characters: int = Field(ge=0)


class RecallPinProblem(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    title: str | None
    reason: Literal["pin_missing", "pin_not_confirmed", "pin_stale", "pin_not_earlier"]


class RecallPinBatch(BaseModel):
    model_config = ConfigDict(frozen=True)

    fact_ids: list[str]
    titles: list[str | None]
    characters: int = Field(ge=0)


class RecallSplitPlan(BaseModel):
    """P4-02: how to send pinned facts that do not fit one request's fact recall budget.

    Nothing is sent and nothing is charged; the author chooses to split the scene into
    the listed batches (each one fits the limits), unpin the listed facts, or fix the
    invalid pins.
    """

    model_config = ConfigDict(frozen=True)

    character_limit: int
    item_limit: int
    pinned_items: int = Field(ge=0)
    pinned_characters: int = Field(ge=0)
    over_characters: int = Field(ge=0)
    over_items: int = Field(ge=0)
    over_budget: list[RecallPinCost]
    invalid: list[RecallPinProblem]
    batches: list[RecallPinBatch]
    unpin_suggestion: list[str]
    suggestion: str


@dataclass(frozen=True, slots=True)
class RecallSelectionPolicy:
    """Author-chosen pinned and excluded fact ids for one chapter's generation context."""

    version: int
    pinned: tuple[str, ...]
    excluded: tuple[str, ...]


RecallMode = Literal["deterministic", "semantic", "fallback"]


@dataclass(frozen=True, slots=True)
class RecallFocus:
    """P1-04: what the new chapter/scene asks about, for ranking facts before recency.

    ``fact_matches`` maps a fact id to (score, matched words): 2 when the fact is linked to a
    retrieval term found in the request, 1 when it spells such a word. ``query_text`` adds
    the chapter title, summary, plan and scene goal to the manuscript tail for the n-gram
    overlap, so an empty chapter still has something to match. Pins and exclusions still
    win; nothing here needs a semantic index.

    P4-02: ``other_things`` are facts linked only to a retrieval term that shares a name with
    the term the request points at (同名异物). They are left out of the ordinary ranking, so
    the other thing never comes back as background filler; an author pin still wins.
    """

    fact_matches: Mapping[str, tuple[int, tuple[str, ...]]]
    query_text: str = ""
    other_things: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class SemanticRanking:
    """C-4: similarity per recallable fact id, or why semantic ranking is unavailable.

    ``requested`` is the author's project setting; ``available`` is true only when the
    current chapter and every candidate fact have a valid stored vector. Producing a
    ranking reads stored vectors only and never calls a model.
    """

    requested: bool
    available: bool
    note: str | None
    similarity: Mapping[str, float]


@dataclass(frozen=True, slots=True)
class RecallOutcome:
    facts: tuple["Fact", ...]
    selected: tuple["FrozenFact", ...]
    reasons: Mapping[str, str]
    costs: Mapping[str, int]
    omitted: tuple[tuple[str, str | None, str], ...]
    omitted_total: int
    excluded_total: int
    used: int
    blocked: bool
    mode: RecallMode = "deterministic"
    semantic_note: str | None = None
    similarity: Mapping[str, float] | None = None
    # P1-04: matched words for facts chosen because the request names them.
    matched: Mapping[str, tuple[str, ...]] | None = None
    # P4-02: set when pins block the request (invalid or over the fact recall budget).
    split_plan: RecallSplitPlan | None = None


class Document(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class FactInput(Document):
    expected_version: int = Field(ge=0)
    source_revision: Identifier
    title: Text
    text: Text
    quote: Quote
    status: Literal["pending", "confirmed", "rejected"] = "pending"


class Fact(Document):
    id: Identifier
    revision_id: Identifier
    kind: Literal["fact"] = "fact"
    project_id: Identifier
    chapter_id: Identifier
    version: int = Field(ge=1)
    source_revision: Identifier
    title: Text
    text: Text
    quote: Quote
    status: Literal["pending", "confirmed", "rejected"]
    updated_at: str
    stale: bool = False


class SuggestedFact(Document):
    title: Text
    text: Text
    quote: Quote


class Finding(Document):
    quote: Quote
    explanation: Text
    instruction: Text
    fact_ids: list[Identifier] = Field(max_length=12)


class ReviewResult(Document):
    summary: Text
    facts: list[SuggestedFact] = Field(max_length=12)
    findings: list[Finding] = Field(max_length=12)


class PrepareReview(Document):
    source_revision: Identifier
    profile_id: Identifier
    # P1-03: optional "本步目标" scene and the version the author reviewed.
    scene_id: Identifier | None = None
    scene_version: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")] | None = None
    # P1-04: optional story time point (event) and branch for the reviewer's material.
    story_event_id: Identifier | None = None
    branch_id: Identifier | None = None
    # P2-01: optional frozen review target (candidate, draft, range); None = saved text tail.
    target_id: Identifier | None = None


class SendReview(Document):
    expected_version: int = Field(ge=1)
    cloud_consent: bool = False


class FrozenFact(Document):
    id: Identifier
    revision_id: Identifier
    chapter_id: Identifier
    source_revision: Identifier
    title: Text
    text: Text
    quote: Quote


RECALL_ITEM_LIMIT = 24
RECALL_CHARACTER_LIMIT = 10_000
RECALL_EXPLANATION_LIMIT = 100


class ReviewRecallChoice(Document):
    """One fact frozen into a review and why it was chosen."""

    id: Identifier
    revision_id: Identifier
    chapter_id: Identifier
    title: str = Field(max_length=1000)
    reason: Literal["pinned", "related"]
    characters: int = Field(ge=0)
    # C-4: cosine similarity when the review was ranked semantically.
    similarity: float | None = Field(default=None, ge=-1, le=1)
    # P1-04: the request's words (title, plan, scene goal, aliases) that point at this fact.
    matched_terms: list[str] = Field(default_factory=list, max_length=40)


class ReviewRecallOmission(Document):
    """A recallable fact left out of a prepared review (never an invalid pin: those refuse)."""

    id: Identifier
    title: str | None = Field(default=None, max_length=1000)
    reason: Literal["excluded", "budget", "same_name_other"]


class ReviewRecall(Document):
    """Frozen explanation of the per-chapter recall policy applied when the review was prepared."""

    policy_version: int = Field(ge=0)
    pinned_fact_ids: list[Identifier] = Field(max_length=RECALL_ITEM_LIMIT)
    excluded_fact_ids: list[Identifier] = Field(max_length=200)
    selected: list[ReviewRecallChoice] = Field(max_length=RECALL_ITEM_LIMIT)
    omitted: list[ReviewRecallOmission] = Field(max_length=RECALL_EXPLANATION_LIMIT)
    omitted_total: int = Field(ge=0)
    excluded_total: int = Field(ge=0)
    used_characters: int = Field(ge=0)
    character_limit: int = RECALL_CHARACTER_LIMIT
    item_limit: int = RECALL_ITEM_LIMIT
    # C-4: how related facts were ordered. Reviews prepared earlier are deterministic.
    mode: RecallMode = "deterministic"
    semantic_note: str | None = Field(default=None, max_length=200)


class ReviewMaterial(Document):
    """P1-04: the reviewer's selected material, frozen with the review.

    ``selection`` is the selection manifest (purpose, time point, viewpoint, every included
    and omitted item with its reason and source version), stored as plain JSON.
    """

    text: str = Field(max_length=20_000)
    selection: dict[str, Any]


class Review(Document):
    id: Identifier
    revision_id: Identifier
    kind: Literal["review"] = "review"
    project_id: Identifier
    chapter_id: Identifier
    version: int = Field(ge=1)
    source_revision: Identifier
    content: str = Field(min_length=1, max_length=24_000)
    content_truncated: bool
    model: dict[str, str | int]
    facts: list[FrozenFact] = Field(max_length=24)
    omitted_facts: int = Field(ge=0)
    # Reviews prepared before the recall policy applied to reviews carry no explanation.
    recall: ReviewRecall | None = None
    status: Literal["ready", "running", "completed", "failed"]
    attempts: int = Field(ge=0, le=3)
    result: ReviewResult | None
    last_error: str | None
    updated_at: str
    stale: bool = False
    # P1-03: the scene goal used as this review's basis; None when none was selected.
    scene_target: SceneTargetRecord | None = None
    # P1-04: selected material; None for reviews prepared before it existed.
    material: ReviewMaterial | None = None
    # P2-01: the frozen review target; None for reviews of the saved text tail (and all
    # reviews prepared before P2-01, whose target is the saved text by construction).
    target: ReviewTargetRef | None = None
    # P2-01: every occurrence of each finding's quote in the target, aligned with findings.
    locations: list[list[TargetLocation]] | None = None
    # P2-01: computed on read, why the target is no longer the current draft.
    target_note: str | None = None


class Impact(Document):
    chapter_id: str
    title: str
    reason: str


class Workspace(Document):
    project_id: str
    chapter_id: str
    source_revision: str
    facts: list[Fact]
    reviews: list[Review]
    recalled_facts: list[FrozenFact]
    omitted_facts: int
    impacts: list[Impact]


MemoryItem = Fact | Review


class MemoryRepository(Protocol):
    def list(self, project_id: str) -> tuple[MemoryItem, ...]: ...

    def save(
        self, item: MemoryItem, expected_version: int, validate: Callable[[], None]
    ) -> MemoryItem: ...


def snapshot_model(model: ModelSnapshot) -> dict[str, str | int]:
    return {
        "id": model.id,
        "name": model.name,
        "kind": model.kind,
        "base_url": model.base_url,
        "model": model.model,
        "max_output_tokens": model.max_output_tokens,
    }
