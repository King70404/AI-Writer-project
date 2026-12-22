"""P2-01 unified review target (审稿对象) contracts.

A review target freezes exactly what a reviewer is asked to look at before anything is
adopted: the saved manuscript (whole tail or a chosen range), pending stepwise candidates
(逐段候选), pending segments of a chapter draft (整章稿), a selection rewrite candidate
(选区新稿) or an imported external candidate (外部交回候选). It records the manuscript
baseline (chapter revision and version), the effective text of every piece in order with
its own version, the surrounding saved text, the current scene goal, the sources/rules the
candidate was generated from and the protected range, plus a fingerprint over all of it.

Targets are append-only snapshots: they never change, are never adopted and never write
manuscript text, facts or rules. Whether a target is still "the current draft" is computed
on every read by rebuilding it from its source; a changed candidate leaves every earlier
target (and every review made on it) readable but marked as no longer current.

All character offsets reported here are Unicode code points, except the request's
``start``/``end`` for a manuscript range, which are UTF-16 offsets like the rewrite
selection the editor already sends.
"""

import hashlib
import json
from collections.abc import Sequence
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from aiwebnovel.ai_writing.scene_goal import SceneTargetRecord
from aiwebnovel.domain.errors import DomainError

TargetKind = Literal[
    "manuscript",
    "segment_candidate",
    "chapter_draft",
    "selection_rewrite",
    "external_candidate",
    "revision",
]
KIND_LABELS: dict[str, str] = {
    "manuscript": "已保存正文",
    "segment_candidate": "逐段候选",
    "chapter_draft": "整章候选稿",
    "selection_rewrite": "选区新稿",
    "external_candidate": "外部交回候选",
    # P2-06: a revision round's patched version of another target (never adopted here).
    "revision": "返修版本",
}
TargetStatus = Literal["current", "changed"]

MAX_TARGET_CHARACTERS = 24_000
CONTEXT_BEFORE = 1_500
CONTEXT_AFTER = 800
MAX_TARGETS_PER_CHAPTER = 500
MAX_LOCATIONS = 50
PIECE_SEPARATOR = "\n\n"

Identifier = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,60}$")]
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class ReviewTargetInvalid(DomainError):
    message = "The review target request is invalid."


class ReviewTargetNotFound(DomainError):
    message = "The review target or its source is unavailable."


class ReviewTargetChanged(DomainError):
    """The source no longer matches what the author saw (or cannot be reviewed now)."""

    message = "The candidate or its baseline changed. Reload before preparing a review."

    def __init__(self, reasons: Sequence[str] = ()) -> None:
        super().__init__()
        self.reasons = tuple(reasons)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class TargetPiece(Strict):
    """One reviewed piece, in the order the author would adopt it."""

    key: str = Field(max_length=120)
    label: str = Field(max_length=200)
    origin: Literal["manuscript", "model", "author_edit", "external", "revision"]
    # The piece's own version: chapter revision, candidate edit id, segment hash, text hash.
    version: str = Field(max_length=120)
    sha256: Digest
    # Code point offsets of the piece inside the target text.
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    # Manuscript pieces only: code point offset in the saved chapter text, and how many
    # non-empty paragraphs precede the piece's first line there.
    source_offset: int | None = Field(default=None, ge=0)
    paragraph_base: int = Field(default=0, ge=0)


class TargetContext(Strict):
    """Saved text around the target, sent only to locate it (never reviewed or quoted)."""

    before: str = Field(max_length=CONTEXT_BEFORE)
    before_truncated: bool
    after: str = Field(max_length=CONTEXT_AFTER)
    after_truncated: bool
    # The saved text a selection rewrite would replace.
    original: str | None = Field(default=None, max_length=MAX_TARGET_CHARACTERS)


class TargetSelection(Strict):
    start_utf16: int = Field(ge=0)
    end_utf16: int = Field(ge=0)
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    mode: str | None = None
    instruction: str = Field(default="", max_length=4000)


class TargetSource(Strict):
    """A source or rule the candidate was generated from, with the versions it cited."""

    name: str = Field(max_length=100)
    included: bool
    references: list[list[str]] = Field(default_factory=list, max_length=200)
    note: str = Field(default="", max_length=500)


class FreezeTarget(Strict):
    kind: TargetKind
    source_id: Identifier | None = None
    item_ids: list[Identifier] = Field(default_factory=list, max_length=100)
    # Manuscript range in UTF-16 offsets (end exclusive); omitted = the saved text's tail.
    start: int | None = Field(default=None, ge=0)
    end: int | None = Field(default=None, ge=0)
    # The chapter revision the author is looking at.
    expected_revision_id: Identifier
    # The option fingerprint the author saw; a different current build refuses.
    expected_fingerprint: Digest | None = None


class ReviewTarget(Strict):
    id: str
    project_id: str
    chapter_id: str
    kind: TargetKind
    label: str = Field(max_length=300)
    source_id: str | None
    item_ids: list[str] = Field(max_length=100)
    range_start_utf16: int | None = None
    range_end_utf16: int | None = None
    baseline_revision_id: str
    baseline_version: int = Field(ge=0)
    text: str = Field(min_length=1, max_length=MAX_TARGET_CHARACTERS)
    truncated: bool
    characters: int = Field(ge=0)
    pieces: list[TargetPiece] = Field(min_length=1, max_length=100)
    context: TargetContext
    selection: TargetSelection | None = None
    protected: list[str] = Field(default_factory=list, max_length=20)
    protection_note: str = Field(default="", max_length=500)
    scene_target: SceneTargetRecord | None = None
    sources: list[TargetSource] = Field(default_factory=list, max_length=100)
    method_notes: list[str] = Field(default_factory=list, max_length=100)
    selection_manifest: dict[str, Any] | None = None
    generated_by: list[str] = Field(default_factory=list, max_length=20)
    fingerprint: Digest
    created_at: str


class ReviewTargetView(ReviewTarget):
    status: TargetStatus
    reasons: list[str] = Field(default_factory=list)
    # The candidate's own sources (P0-03 dependency list) changed since it was generated.
    dependency_note: str | None = None


class ReviewTargetList(Strict):
    chapter_id: str
    items: list[ReviewTargetView]


class TargetOption(Strict):
    kind: TargetKind
    label: str
    source_id: str | None
    item_ids: list[str]
    baseline_revision_id: str
    fingerprint: str
    characters: int
    pieces: int
    preview: str
    problems: list[str]
    dependency_note: str | None = None


class TargetOptions(Strict):
    chapter_id: str
    revision_id: str
    items: list[TargetOption]


class TargetLocation(Strict):
    """Where one occurrence of a quoted sentence sits in the reviewed target."""

    piece: int | None
    piece_label: str
    paragraph: int | None
    # Code points inside the piece (inside the target text when it spans pieces).
    start: int
    end: int
    # Code points in the saved chapter text (manuscript targets only).
    chapter_start: int | None = None
    chapter_end: int | None = None
    occurrence: int
    occurrences: int


class ReviewTargetRef(Strict):
    """What a review froze about its target: enough to send, locate and re-check it."""

    id: str
    kind: TargetKind
    label: str
    fingerprint: Digest
    baseline_revision_id: str
    pieces: list[TargetPiece] = Field(min_length=1, max_length=100)
    context: TargetContext
    selection: TargetSelection | None = None
    protected: list[str] = Field(default_factory=list, max_length=20)
    protection_note: str = ""
    truncated: bool = False

    @classmethod
    def of(cls, target: ReviewTarget) -> "ReviewTargetRef":
        return cls(
            id=target.id,
            kind=target.kind,
            label=target.label,
            fingerprint=target.fingerprint,
            baseline_revision_id=target.baseline_revision_id,
            pieces=target.pieces,
            context=target.context,
            selection=target.selection,
            protected=target.protected,
            protection_note=target.protection_note,
            truncated=target.truncated,
        )


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def non_whitespace(text: str) -> int:
    return sum(not character.isspace() for character in text)


def fingerprint(data: dict[str, Any]) -> str:
    return sha256(json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def paragraph_of(text: str, offset: int) -> int:
    """1-based number of the non-empty paragraph (line) holding ``offset`` in ``text``."""
    lines = text[:offset].split("\n")
    complete = sum(1 for line in lines[:-1] if line.strip())
    rest = text[offset:].split("\n", 1)[0]
    return complete + (1 if (lines[-1] + rest).strip() else 0) or 1


def locate(
    text: str, pieces: Sequence[TargetPiece], quote: str, limit: int = MAX_LOCATIONS
) -> list[TargetLocation]:
    """Every occurrence of ``quote`` in the target, mapped to its piece and paragraph."""
    if not quote:
        return []
    starts: list[int] = []
    index = text.find(quote)
    while index >= 0:
        starts.append(index)
        index = text.find(quote, index + 1)
    result: list[TargetLocation] = []
    for number, begin in enumerate(starts[:limit], start=1):
        finish = begin + len(quote)
        owner = next(
            (
                (position, piece)
                for position, piece in enumerate(pieces)
                if piece.start <= begin and finish <= piece.end
            ),
            None,
        )
        if owner is None:
            result.append(
                TargetLocation(
                    piece=None,
                    piece_label="跨越多个候选段",
                    paragraph=None,
                    start=begin,
                    end=finish,
                    occurrence=number,
                    occurrences=len(starts),
                )
            )
            continue
        position, piece = owner
        inner = text[piece.start : piece.end]
        offset = begin - piece.start
        paragraph = paragraph_of(inner, offset)
        chapter_start = chapter_end = None
        if piece.source_offset is not None:
            paragraph += piece.paragraph_base
            chapter_start = piece.source_offset + offset
            chapter_end = chapter_start + len(quote)
        result.append(
            TargetLocation(
                piece=position,
                piece_label=piece.label,
                paragraph=paragraph,
                start=offset,
                end=offset + len(quote),
                chapter_start=chapter_start,
                chapter_end=chapter_end,
                occurrence=number,
                occurrences=len(starts),
            )
        )
    return result
