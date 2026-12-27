"""F05 extension "章节候选稿" (``chapter_draft``) contracts.

A chapter draft is an independent candidate type, separate from the per-run continue
workflow. Preparing freezes, for one chapter, the saved revision it continues, the same
labelled writing context the continue workflow uses, the model snapshot and the author's
quota (at most ``MAX_SEGMENTS`` requests and ``MAX_DRAFT_CHARACTERS`` generated characters);
preparing never calls a model. Each segment is one explicit, metered request under the
``chapter_draft`` usage operation and must hold 200 to 300 non-whitespace characters (the
existing segment contract is not relaxed). Earlier segments of the same draft are sent to the
next request only as "本次候选稿" context: they never become facts, are never recalled by
another task and never change chapter text until the author adopts them.

Adoption appends the selected segments (or the whole draft) to the chapter in one write
transaction with an idempotency receipt, and only while the chapter is still at the revision
the draft tracks. A hand edit since then refuses adoption (409) and keeps the draft for
comparison; nothing is ever overwritten.

Before adoption the author may edit a pending segment (the model's original text is kept beside
the edit, and the edit is what later "本次候选稿" context and adoption use), discard a pending
segment (it is never sent again or adopted, and stays visible as discarded) or restore a
discarded segment. These changes never call a model, never return quota already used and never
touch chapter text.
"""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from aiwebnovel.ai_writing.scene_goal import SceneTargetRecord
from aiwebnovel.domain.errors import DomainError

MAX_SEGMENTS = 10
MAX_DRAFT_CHARACTERS = 3000
SEGMENT_MIN_CHARACTERS = 200
SEGMENT_MAX_CHARACTERS = 300
MAX_DRAFTS_PER_CHAPTER = 50
EVIDENCE_LIMIT = 2000
MAX_INSTRUCTION_CHARACTERS = 4000
MAX_SEGMENT_EDIT_CHARACTERS = 3000
# Author splits leave enough unused ids for every outstanding generation.
MAX_DRAFT_PIECES = 100
MAX_EDITED_DRAFT_LENGTH = MAX_SEGMENT_EDIT_CHARACTERS * MAX_SEGMENTS

# P2-03 主笔按行动写作: one request writes a whole action unit or the rest of the chapter.
DraftMode = Literal["segment", "unit", "chapter"]
# Suggested (min, max) per request and the hard per-request cap of each action mode.
ACTION_DEFAULTS: dict[str, tuple[int, int, int]] = {
    "unit": (500, 1000, 2000),
    "chapter": (2000, 3000, 8000),
}
ACTION_CAPS = {"unit": 2000, "chapter": 8000}
CHAPTER_GOAL_DEFAULT = (2000, 3000)
MAX_CHAPTER_GOAL = 20000
MAX_ACTION_DRAFT_CHARACTERS = 24000
ACTION_EDIT_CHARACTERS = 9000
MAX_ACTION_EDITED_LENGTH = ACTION_EDIT_CHARACTERS * MAX_SEGMENTS

DraftStatus = Literal["ready", "running", "failed", "exhausted"]
SegmentStatus = Literal["pending", "adopted", "discarded", "merged"]
SegmentAction = Literal[
    "edit",
    "discard",
    "restore",
    "move_up",
    "move_down",
    "merge_next",
    "split",
    "reviewed",
    "rewrite",
    "cancel_rewrite",
    "use_suggestion",
    "dismiss_suggestion",
]


class ChapterDraftConflict(DomainError):
    message = "The chapter draft is not in a state that allows this action. Reload it."


class ChapterDraftStale(DomainError):
    message = (
        "The chapter text changed since the draft's baseline revision; "
        "the draft was kept for comparison and nothing was written."
    )


class ChapterDraftInvalid(DomainError):
    message = "The chapter draft request is invalid."


class ChapterDraftNotFound(DomainError):
    message = "The chapter draft is unavailable."


class ChapterDraftConsentRequired(DomainError):
    message = "Confirm sending the chapter context to the cloud model."


class ChapterDraftQuotaExhausted(DomainError):
    message = "The chapter draft has no request or character quota left."


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class DraftSegment(Strict):
    index: int = Field(ge=0)
    attempt: int = Field(ge=1)
    text: str
    characters: int
    model: str
    status: SegmentStatus = "pending"
    adopted_revision_id: str | None = None
    # The author's edit of a pending segment; ``text`` stays the model's original reply.
    edited_text: str | None = None
    edited_characters: int | None = None
    edited_at: str | None = None
    discarded_at: str | None = None
    needs_review: bool = False
    split_from: int | None = None
    merged_into: int | None = None
    suggestion: str | None = None
    suggestion_attempt: int | None = None
    # P2-03: the drafter's stop reason, scene state and self-check (action modes only).
    action: dict[str, Any] | None = None


def segment_text(segment: DraftSegment) -> str:
    """The text the author currently stands behind: the edit when there is one."""
    return segment.text if segment.edited_text is None else segment.edited_text


def segment_characters(segment: DraftSegment) -> int:
    return segment.characters if segment.edited_characters is None else segment.edited_characters


class DraftFailure(Strict):
    attempt: int = Field(ge=1)
    error: str
    # The rejected reply (wrong length) is kept as evidence; provider errors keep no text.
    evidence: str | None = None
    evidence_truncated: bool = False
    at: str


class AdoptChapterDraft(Strict):
    """The exact preview. 'All' is expanded on the client before leaving the browser."""

    idempotency_key: str = Field(min_length=8, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")
    project_id: str = Field(min_length=1, max_length=100)
    chapter_id: str = Field(min_length=1, max_length=100)
    draft_id: str = Field(min_length=1, max_length=100)
    expected_version: int = Field(ge=1)
    expected_revision_id: str = Field(min_length=1, max_length=100)
    segment_indexes: list[int] = Field(min_length=1, max_length=MAX_DRAFT_PIECES)
    segment_hashes: list[str] = Field(min_length=1, max_length=MAX_DRAFT_PIECES)


class DraftReceipt(Strict):
    idempotency_key: str
    segment_indexes: list[int]
    revision_id: str
    version: int
    adopted_at: str
    # Old receipts remain readable but never authorize a new operation.
    confirmation: AdoptChapterDraft | None = None


class DraftMessage(Strict):
    role: Literal["system", "user"]
    # None refers to the immutable original context shared by all requests.
    content: str | None


class DraftRequest(Strict):
    attempt: int
    revision_id: str
    rewrite_index: int | None
    messages: list[DraftMessage]
    reply: str | None = None


class FrozenContext(Strict):
    dependencies: list[list[str]] | None = None
    text: str
    sha256: str
    included_sources: list[str]
    omitted_sources: list[str]
    method_notes: list[str] = Field(default_factory=list)
    truncated: bool
    character_count: int
    # P1-04: the frozen material selection (plain JSON); None for older drafts.
    selection: dict[str, Any] | None = None


class ChapterDraft(Strict):
    source_warning: str | None = None
    id: str
    project_id: str
    chapter_id: str
    status: DraftStatus
    model: dict[str, str | int]
    instruction: str
    max_segments: int = Field(ge=1, le=MAX_SEGMENTS)
    max_output_characters: int = Field(ge=1, le=MAX_ACTION_DRAFT_CHARACTERS)
    attempts: int = Field(ge=0)
    generated_characters: int = Field(ge=0)
    # P2-03: drafts saved before P2-03 read back as the short-segment path.
    mode: DraftMode = "segment"
    # Suggested length of one request and its hard cap (action modes only).
    length_min: int | None = None
    length_max: int | None = None
    length_cap: int | None = None
    # The author's chapter goal used by the read-only chapter status (action modes only).
    chapter_min: int | None = None
    chapter_max: int | None = None
    # Non-whitespace characters of the saved chapter at preparation (None for older drafts).
    base_characters: int | None = None
    # P2-03: the frozen "行动简报" (from the P1-03 scene goal); None without a scene goal.
    action_brief: dict[str, Any] | None = None
    # P2-03: the team task that prepared this draft and the review target frozen from it.
    team_task_id: str | None = None
    review_target_id: str | None = None
    # The saved chapter revision the draft was prepared against.
    base_revision_id: str
    base_version: int
    # The revision the draft continues now: advances only through the draft's own adoption.
    current_revision_id: str
    current_version: int
    context: FrozenContext
    segments: list[DraftSegment] = []
    # Never renumber segments. Earlier receipts continue pointing at the same text.
    segment_order: list[int] = []
    requests: list[DraftRequest] = []
    rewrite_index: int | None = None
    rewrite_instruction: str = ""
    failures: list[DraftFailure] = []
    receipts: list[DraftReceipt] = []
    last_error: str | None = None
    writing_job_id: str | None = None
    # P1-03: the scene goal frozen at preparation; None for drafts without one.
    scene_target: SceneTargetRecord | None = None
    created_at: str
    updated_at: str


class ChapterDraftView(Strict):
    source_warning: str | None = None
    id: str
    project_id: str
    chapter_id: str
    version: int
    status: DraftStatus
    model: dict[str, str | int]
    instruction: str
    max_segments: int
    max_output_characters: int
    attempts: int
    generated_characters: int
    remaining_requests: int
    remaining_characters: int
    can_send: bool
    base_revision_id: str
    current_revision_id: str
    current_version: int
    included_sources: list[str]
    omitted_sources: list[str]
    method_notes: list[str] = Field(default_factory=list)
    context_truncated: bool
    segments: list[DraftSegment]
    segment_order: list[int]
    segment_hashes: list[str]
    rewrite_index: int | None
    rewrite_instruction: str
    requests: list[DraftRequest]
    failures: list[DraftFailure]
    receipts: list[DraftReceipt]
    last_error: str | None
    writing_job_id: str | None
    scene_target: SceneTargetRecord | None = None
    created_at: str
    updated_at: str
    # The exact messages the next segment request would transmit, for the author's preview.
    next_request_preview: str
    request_context: str
    # P1-04: the frozen material selection (included/omitted with reasons); None if older.
    selection: dict[str, Any] | None = None
    mode: DraftMode = "segment"
    length_min: int | None = None
    length_max: int | None = None
    length_cap: int | None = None
    chapter_min: int | None = None
    chapter_max: int | None = None
    base_characters: int | None = None
    action_brief: dict[str, Any] | None = None
    team_task_id: str | None = None
    review_target_id: str | None = None
    # P2-03: read-only chapter status; never marks the chapter finished.
    chapter_status: dict[str, Any] | None = None


class ChapterDraftSummary(Strict):
    id: str
    version: int
    status: DraftStatus
    segments: int
    adopted: int
    discarded: int
    edited: int
    generated_characters: int
    writing_job_id: str | None
    scene_target: SceneTargetRecord | None = None
    created_at: str
    mode: DraftMode = "segment"
    team_task_id: str | None = None


class ChapterDraftList(Strict):
    chapter_id: str
    items: list[ChapterDraftSummary]


class PrepareChapterDraft(Strict):
    profile_id: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")
    instruction: str = Field(default="", max_length=MAX_INSTRUCTION_CHARACTERS)
    max_segments: int = Field(default=MAX_SEGMENTS, ge=1, le=MAX_SEGMENTS)
    max_output_characters: int | None = Field(
        default=None, ge=SEGMENT_MIN_CHARACTERS, le=MAX_ACTION_DRAFT_CHARACTERS
    )
    # Optional D3 writing job whose current step is this chapter; its quota is then shared.
    writing_job_id: str | None = Field(default=None, min_length=36, max_length=36)
    # P1-03: optional "本步目标" scene and the version the author reviewed.
    scene_id: str | None = Field(
        default=None, min_length=1, max_length=60, pattern=r"^[A-Za-z0-9_-]+$"
    )
    scene_version: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    # P1-04: optional story time point (event) and branch for material selection.
    story_event_id: str | None = Field(
        default=None, min_length=1, max_length=60, pattern=r"^[A-Za-z0-9_-]+$"
    )
    branch_id: str | None = Field(
        default=None, min_length=1, max_length=60, pattern=r"^[A-Za-z0-9_-]+$"
    )
    # P2-03: "segment" keeps the 200-300 character path; "unit"/"chapter" write by action.
    mode: DraftMode = "segment"
    length_min: int | None = Field(default=None, ge=1, le=8000)
    length_max: int | None = Field(default=None, ge=1, le=8000)
    length_cap: int | None = Field(default=None, ge=1, le=8000)
    chapter_min: int | None = Field(default=None, ge=1, le=MAX_CHAPTER_GOAL)
    chapter_max: int | None = Field(default=None, ge=1, le=MAX_CHAPTER_GOAL)

    @model_validator(mode="after")
    def _mode_limits(self) -> "PrepareChapterDraft":
        if self.mode == "segment":
            lengths = (
                self.length_min,
                self.length_max,
                self.length_cap,
                self.chapter_min,
                self.chapter_max,
            )
            if any(item is not None for item in lengths) or (
                self.max_output_characters is not None
                and self.max_output_characters > MAX_DRAFT_CHARACTERS
            ):
                raise ValueError("segment drafts keep the 200-300 character contract")
        return self


class SendChapterDraft(Strict):
    expected_version: int = Field(ge=1)
    cloud_consent: bool = False
    # How many segments the author confirms for this send; stops earlier on any failure.
    segments: int = Field(default=1, ge=1, le=MAX_SEGMENTS)


class ChangeDraftSegment(Strict):
    """Edit, discard or restore one segment; never calls a model or writes chapter text."""

    expected_version: int = Field(ge=1)
    action: SegmentAction
    split_at: int | None = Field(default=None, ge=1, lt=ACTION_EDIT_CHARACTERS)
    # Edit text or optional rewrite directions. Splits use Unicode code point offsets.
    # Short segments stay limited to 3000 characters by the editor; action units to 9000.
    text: str | None = Field(default=None, min_length=1, max_length=ACTION_EDIT_CHARACTERS)


def remaining(draft: ChapterDraft) -> tuple[int, int]:
    """Requests and generated characters still allowed by the draft's own quota."""
    return (
        draft.max_segments - draft.attempts,
        draft.max_output_characters - draft.generated_characters,
    )


def edit_limit(draft: ChapterDraft) -> int:
    """Longest text one piece may hold after an author edit or a local rewrite."""
    return MAX_SEGMENT_EDIT_CHARACTERS if draft.mode == "segment" else ACTION_EDIT_CHARACTERS


def edited_draft_limit(draft: ChapterDraft) -> int:
    return MAX_EDITED_DRAFT_LENGTH if draft.mode == "segment" else MAX_ACTION_EDITED_LENGTH


def step_upper(draft: ChapterDraft) -> int:
    if draft.rewrite_index is not None:
        return min(edit_limit(draft), remaining(draft)[1])
    if draft.mode != "segment":
        cap = draft.length_cap or ACTION_CAPS[draft.mode]
        return min(cap, remaining(draft)[1])
    return min(SEGMENT_MAX_CHARACTERS, remaining(draft)[1])


def step_minimum(draft: ChapterDraft) -> int:
    """Shortest accepted reply: action units may be short (a short dialogue is not padded)."""
    if draft.rewrite_index is not None or draft.mode != "segment":
        return 1
    return SEGMENT_MIN_CHARACTERS


def has_quota(draft: ChapterDraft) -> bool:
    requests, _ = remaining(draft)
    return requests > 0 and step_upper(draft) >= step_minimum(draft)
