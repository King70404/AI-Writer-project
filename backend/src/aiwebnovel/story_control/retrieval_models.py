"""P1-04 "开新章与跨卷选材": retrieval terms and the material selection read model.

A retrieval term (检索词条) names one thing in the story world (a character, an object, a
place, an organization) with the aliases the manuscript uses for it, and optionally the
confirmed facts and the character it stands for. Terms are versioned, author-owned and
append-only; they only steer which already-confirmed material is selected, they are never
story facts themselves and never cause a model request.

Two terms may share a name or alias (同名异物). Selection then decides by the other words of
each term found in the request; when nothing tells them apart both are reported as
ambiguous instead of guessed.
"""

from typing import Annotated, Literal, Self

from pydantic import Field, StringConstraints, model_validator

from aiwebnovel.domain.errors import DomainError
from aiwebnovel.story_control.models import (
    EXCLUDABLE_SOURCES as EXCLUDABLE_SOURCES,
)
from aiwebnovel.story_control.models import (
    ControlModel,
    Identifier,
    Note,
    Stored,
    _unique,
)
from aiwebnovel.story_memory.models import RecallSplitPlan

MAX_ENTITIES = 2000
MAX_ALIASES = 20
MAX_ENTITY_FACTS = 50

TermText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
EntityType = Literal["character", "object", "place", "organization", "other"]


class StoryEntityInvalid(DomainError):
    message = "The retrieval term or one of its references is invalid."


class StoryEntityNotFound(DomainError):
    message = "The retrieval term was not found."


class StoryEntityVersionConflict(DomainError):
    message = "The retrieval term changed. Reload it before saving."


class EntityDocument(ControlModel):
    name: TermText
    aliases: list[TermText] = Field(default_factory=list, max_length=MAX_ALIASES)
    entity_type: EntityType = "other"
    # A character term stands for one character of this project; its name always counts.
    character_id: Identifier | None = None
    # Confirmed facts that are about this thing even when they do not spell its name.
    fact_ids: list[Identifier] = Field(default_factory=list, max_length=MAX_ENTITY_FACTS)
    note: Note = ""
    archived: bool = False
    withdraw_reason: Note = ""

    def _texts(self) -> list[str]:
        return [self.name, *self.aliases, self.note, self.withdraw_reason]

    @model_validator(mode="after")
    def consistent(self) -> Self:
        folded = [item.casefold() for item in (self.name, *self.aliases)]
        if not _unique(folded) or not _unique(self.fact_ids):
            raise ValueError("Names and aliases must not repeat.")
        if (self.entity_type == "character") != (self.character_id is not None):
            raise ValueError("Only a character term names its character.")
        if self.archived and not self.withdraw_reason.strip():
            raise ValueError("Withdrawing a term needs a reason.")
        if not self.archived and self.withdraw_reason:
            raise ValueError("Only a withdrawn term has a reason.")
        return self

    def terms(self) -> tuple[str, ...]:
        return (self.name, *self.aliases)


class SaveEntity(EntityDocument):
    pass


class StoryEntity(Stored, EntityDocument):
    kind: Literal["entity"] = "entity"


class EntityRevision(ControlModel):
    version: int
    revision_id: str
    created_at: str
    item: StoryEntity


class EntityHistory(ControlModel):
    project_id: str
    entity_id: str
    revisions: list[EntityRevision]


class EntityView(ControlModel):
    entity: StoryEntity
    character_name: str | None
    # Linked facts that are no longer confirmed and current.
    invalid_fact_ids: list[str]
    # Other active terms sharing a name or alias with this one (同名异物).
    shared_terms: list[str]


class EntityList(ControlModel):
    project_id: str
    entities: list[EntityView]


# ---------------------------------------------------------------------------
# Material selection preview (the same selection a preparation would freeze).


SelectionPurpose = Literal["writer", "reviewer"]


class SelectionPreviewInput(ControlModel):
    purpose: SelectionPurpose = "writer"
    scene_id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,60}$")] | None = None
    scene_version: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")] | None = None
    story_event_id: Identifier | None = None
    branch_id: Identifier | None = None

    @model_validator(mode="after")
    def paired(self) -> Self:
        if (self.scene_id is None) != (self.scene_version is None):
            raise ValueError("A scene is named together with the version the author saw.")
        return self


class SelectionPreviewItem(ControlModel):
    key: str
    kind: str
    title: str
    decision: Literal["included", "omitted"]
    reason: str
    source: str
    required: bool
    pinned: bool
    characters: int
    visibility: str
    references: list[list[str]]
    matched_terms: list[str]


class SelectionPreview(ControlModel):
    chapter_id: str
    purpose: SelectionPurpose
    branch_id: str | None
    at_event_id: str | None
    at_event_title: str | None
    time_note: str
    viewpoint_character_id: str | None
    viewpoint_name: str | None
    policy_version: int
    retrieval_mode: str
    retrieval_note: str | None
    items: list[SelectionPreviewItem]
    notes: list[str]
    # Set when preparing this request would be refused; ``problem`` names why.
    blocked: bool
    problem: str | None
    used_characters: int
    character_limit: int
    # P4-02: when pinned facts exceed the fact recall budget, how to split the request.
    split_plan: RecallSplitPlan | None = None
