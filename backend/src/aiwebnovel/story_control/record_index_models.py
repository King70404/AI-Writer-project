"""P1-08 large-book record index: paged point-in-time queries and source lookup.

The index is *derived*. Confirmed facts (``story_memory_revisions``) and goals, plot threads,
events and character states (``story_control_revisions``) stay the only authority; the index
holds one summary row per latest record plus the references each record makes, and can be
rebuilt at any time from those append-only revisions. Nothing in this module causes a model
request.
"""

from dataclasses import dataclass, field
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from aiwebnovel.domain.errors import DomainError
from aiwebnovel.story_control.models import Event, Goal, State, Thread
from aiwebnovel.story_memory.models import Fact

Identifier = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,60}$")]

RecordKind = Literal["fact", "event", "state", "thread", "goal"]
RECORD_KINDS: tuple[RecordKind, ...] = ("fact", "event", "state", "thread", "goal")
TargetType = Literal["chapter", "volume", "character", "event", "fact", "goal"]
TARGET_TYPES: tuple[TargetType, ...] = ("chapter", "volume", "character", "event", "fact", "goal")
ArchivedFilter = Literal["include", "exclude", "only"]
IndexStatus = Literal["missing", "building", "paused", "built", "ready", "failed", "stale"]
IndexAction = Literal["start", "reset", "pause", "step", "verify"]

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200
DEFAULT_BATCH_SIZE = 500
MAX_BATCH_SIZE = 2000


class RecordIndexConflict(DomainError):
    message = "The record index changed or cannot take this action now. Reload and retry."


class RecordQueryInvalid(DomainError):
    message = "The record query is invalid."


@dataclass(frozen=True, slots=True)
class SourceRef:
    """One reference a record makes: to a chapter (optionally a revision), event, fact, ..."""

    target_type: TargetType
    target_id: str
    revision_id: str | None
    role: str


@dataclass(frozen=True, slots=True)
class Entry:
    """Derived summary of the latest revision of one record."""

    kind: RecordKind
    entity_id: str
    version: int
    revision_id: str
    seq: int
    chapter_id: str | None = None
    volume_id: str | None = None
    status: str | None = None
    archived: bool = False
    title: str = ""
    character_id: str | None = None
    start_event_id: str | None = None
    end_event_id: str | None = None
    scene_key: str | None = None
    scene_step: int | None = None
    branch_id: str | None = None
    updated_at: str = ""
    sources: tuple[SourceRef, ...] = field(default=())


@dataclass(frozen=True, slots=True)
class IndexPageQuery:
    """One paged record query, resolved against the book order, for the index (P1-08).

    ``positions`` maps each chapter to its place in book order. ``low``/``high`` bound a
    chapter range, ``point`` is the narrative point, ``volume_id`` its volume, and
    ``relations`` maps every active event to its story-time relation with the cutoff
    event. The store filters, counts and pages in SQL, so only one page of summaries is
    read; the verdicts are the same as the recomputing path's.
    """

    kind: RecordKind
    positions: dict[str, int]
    limit: int
    after: int = -1
    status: str | None = None
    archived: str = "include"
    character_id: str | None = None
    low: int | None = None
    high: int | None = None
    point: int | None = None
    volume_id: str | None = None
    relations: dict[str, str] | None = None


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class RecordQuery(Model):
    kind: RecordKind
    limit: int = Field(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE)
    cursor: str | None = None
    status: str | None = None
    archived: ArchivedFilter = "include"
    character_id: Identifier | None = None
    chapter_from: Identifier | None = None
    chapter_to: Identifier | None = None
    # Narrative point: "after the reader has read this chapter".
    at_chapter_id: Identifier | None = None
    # Story-time point (P1-01 partial order): only events and character states.
    at_event_id: Identifier | None = None


class RecordItem(Model):
    entity_id: str
    version: int
    revision_id: str
    title: str
    chapter_id: str | None
    status: str | None
    archived: bool
    record: Fact | Goal | Thread | Event | State = Field(discriminator="kind")


class IndexInfo(Model):
    # "index": answered from a verified, caught-up index; "raw": recomputed from revisions.
    source: Literal["index", "raw"]
    status: IndexStatus


class RecordPage(Model):
    kind: RecordKind
    items: list[RecordItem]
    total: int
    # Records whose place relative to the requested point is unknown (not guessed).
    unknown_total: int
    limit: int
    next_cursor: str | None
    index: IndexInfo


class SourceQuery(Model):
    target_type: TargetType
    target_id: Identifier
    revision_id: Identifier | None = None
    limit: int = Field(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE)
    cursor: str | None = None


class SourceHit(Model):
    kind: RecordKind
    entity_id: str
    title: str
    role: str
    revision_id: str | None
    # Only for chapter targets with a cited revision: does it equal the current revision?
    current: bool | None


class SourcePage(Model):
    target_type: TargetType
    target_id: str
    items: list[SourceHit]
    total: int
    limit: int
    next_cursor: str | None
    index: IndexInfo


class IndexState(Model):
    project_id: str
    status: IndexStatus
    version: int
    memory_watermark: int
    control_watermark: int
    pending_rows: int
    processed_rows: int
    entries: int
    sources: int
    mismatches: int
    started_at: str | None
    updated_at: str | None
    verified_at: str | None
    last_error: str | None


class IndexActionInput(Model):
    expected_version: int = Field(ge=0)
    batch_size: int = Field(default=DEFAULT_BATCH_SIZE, ge=1, le=MAX_BATCH_SIZE)
