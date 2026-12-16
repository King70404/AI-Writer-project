"""P1-02 character inner traits and "where this character stands at a story event".

Inner traits (desire, bottom line, value trade-off, fear, habits, voice, growth points) are an
optional, versioned document per character; an empty field means "not filled in", never a
default. Situation items (one-way relations, status, promises, injuries, ability costs,
location, possessions and loans, resources, recent choices, stances) are the existing
author-owned character state intervals (``State``) extended with P1-02 kinds, so states
adopted from F03 extraction and author-entered situation items are one record type.

Nothing in this module causes a model request.
"""

from typing import Annotated, Literal, Self

from pydantic import Field, StringConstraints, model_validator

from aiwebnovel.domain.errors import DomainError
from aiwebnovel.story_control.knowledge_models import KnowledgeSnapshot
from aiwebnovel.story_control.models import (
    ControlModel,
    Identifier,
    Note,
    State,
    StateAttribute,
    StateEvidence,
    Stored,
)

MAX_GROWTH_NODES = 30

GrowthText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
TraitField = Literal["desire", "bottom_line", "values_tradeoff", "fear", "habits", "voice"]
TRAIT_FIELDS: tuple[TraitField, ...] = (
    "desire",
    "bottom_line",
    "values_tradeoff",
    "fear",
    "habits",
    "voice",
)
# The situation kinds a summary reports as "unknown" when nothing is recorded for them.
SITUATION_KINDS: tuple[StateAttribute, ...] = (
    "relation",
    "status",
    "promise",
    "injury",
    "ability_cost",
    "location",
    "possession",
    "resource",
    "choice",
    "stance",
)
# Kinds another character's record can point at this character with.
TARGETED_KINDS: frozenset[str] = frozenset({"relation", "promise", "possession", "stance"})


class CharacterTraitsVersionConflict(DomainError):
    message = "The character traits changed. Reload them before saving."


class GrowthNode(ControlModel):
    """One planned or reached turning point; ``event_id`` None means "when is unknown"."""

    event_id: Identifier | None = None
    description: GrowthText

    def _texts(self) -> list[str]:
        return [self.description]


class TraitsDocument(ControlModel):
    desire: Note = ""
    bottom_line: Note = ""
    values_tradeoff: Note = ""
    fear: Note = ""
    habits: Note = ""
    voice: Note = ""
    growth_nodes: list[GrowthNode] = Field(default_factory=list, max_length=MAX_GROWTH_NODES)
    note: Note = ""

    def _texts(self) -> list[str]:
        return [
            self.desire,
            self.bottom_line,
            self.values_tradeoff,
            self.fear,
            self.habits,
            self.voice,
            self.note,
        ]

    @model_validator(mode="after")
    def consistent(self) -> Self:
        keys = [(item.event_id, item.description) for item in self.growth_nodes]
        if len(set(keys)) != len(keys):
            raise ValueError("Growth points must not repeat.")
        return self


class SaveTraits(TraitsDocument):
    pass


class CharacterTraits(Stored, TraitsDocument):
    """``id`` is the character id: one traits document per character."""

    kind: Literal["traits"] = "traits"


class TraitsRevision(ControlModel):
    version: int
    revision_id: str
    created_at: str
    item: CharacterTraits


class TraitsHistory(ControlModel):
    project_id: str
    character_id: str
    revisions: list[TraitsRevision]


class TraitsView(ControlModel):
    project_id: str
    character_id: str
    # None: never saved; every field is "not filled in".
    traits: CharacterTraits | None
    unfilled: list[TraitField]


# ---------------------------------------------------------------------------
# The situation query.


class SituationQuery(ControlModel):
    character_id: Identifier
    at_event_id: Identifier
    branch_id: Identifier | None = None


class StateEvidenceView(ControlModel):
    evidence: StateEvidence
    chapter_title: str | None
    # The quoted chapter's saved text changed (or the chapter is gone): review it.
    stale: bool


Timing = Literal["in_effect", "unknown"]


class SituationEntry(ControlModel):
    state: State
    timing: Timing
    unknown_reason: str | None
    target_name: str | None
    evidence: list[StateEvidenceView]
    evidence_stale: bool
    # Linked story-memory facts that are no longer confirmed and current.
    invalid_fact_ids: list[str]
    # choice only: no other in-effect choice is known to come later in story time.
    latest: bool = False
    problems: list[str]


class GrowthNodeView(ControlModel):
    node: GrowthNode
    timing: Literal["reached", "not_yet", "unknown"]
    unknown_reason: str | None


class SituationExclusions(ControlModel):
    not_yet: int = 0
    ended: int = 0
    withdrawn: int = 0
    other_branch: int = 0


class CharacterSituation(ControlModel):
    """Where one character stands at one story event, cut by story time, never narration."""

    project_id: str
    character_id: str
    at_event_id: str
    branch_id: str | None
    traits: CharacterTraits | None
    unfilled_traits: list[TraitField]
    growth_nodes: list[GrowthNodeView]
    entries: list[SituationEntry]
    # Other characters' in-effect records that point at this character (their trust in
    # them, a promise to them, an item lent to them); relations need not be symmetric.
    about: list[SituationEntry]
    # Situation kinds with nothing in effect or of unknown timing: shown as "unknown".
    missing_kinds: list[StateAttribute]
    excluded: SituationExclusions
    # P1-01: what this character knows or believes at the same event (None if unavailable).
    knowledge: KnowledgeSnapshot | None
