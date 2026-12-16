"""P1-01 who knows or believes what, when, and how they learned it; author-entered only.

A *proposition* is one claim that can be true, false or of unknown truth in the story
world (the objective layer, owned by the author). A *stance* is one holder's relation to a
proposition over an interval of story time: a character who witnessed, heard, was told,
read, believes, doubts, disbelieves, saw through or asserts it; the reader who has been
shown it; or the author's own plan for it. Stances on the same proposition may coexist and
contradict each other; nothing here resolves them or causes a model request.

Every save appends one immutable revision; a withdrawal is a revision with a reason and
stays in the history. Evidence quotes are checked verbatim against the chapter's current
saved revision when added and flagged for review once that chapter text changes.
"""

from typing import Annotated, Literal, Self

from pydantic import Field, StringConstraints, model_validator

from aiwebnovel.domain.errors import DomainError
from aiwebnovel.story_control.models import (
    ControlModel,
    Identifier,
    Note,
    Quote,
    Stored,
)

MAX_PROPOSITIONS = 2000
MAX_STANCES = 4000
MAX_EVIDENCE = 10

PropositionText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
]
Truth = Literal["true", "false", "unknown"]
HolderKind = Literal["character", "reader", "author"]
# aware: has the information but has not taken a position yet (read the letter, still
# deciding); asserts: says it to others; knows_false: has seen through it.
Attitude = Literal["aware", "asserts", "believes", "doubts", "disbelieves", "knows_false", "plans"]
Channel = Literal[
    "witnessed", "heard", "told", "read", "inferred", "narrated", "planned", "unknown"
]
RecordStatus = Literal["active", "withdrawn"]
KnowledgeKind = Literal["proposition", "stance"]

CHARACTER_ATTITUDES: frozenset[str] = frozenset(
    {"aware", "asserts", "believes", "doubts", "disbelieves", "knows_false"}
)
READER_ATTITUDES: frozenset[str] = frozenset(
    {"aware", "believes", "doubts", "disbelieves", "knows_false"}
)


class KnowledgeInvalid(DomainError):
    message = "The knowledge record or one of its references is invalid."


class KnowledgeNotFound(DomainError):
    message = "The knowledge record is unavailable."


class KnowledgeVersionConflict(DomainError):
    message = "The knowledge record changed. Reload it before saving."


def _unique(values: list[str]) -> bool:
    return len(values) == len(set(values))


class _Withdrawable(ControlModel):
    status: RecordStatus = "active"
    withdraw_reason: Note = ""

    @model_validator(mode="after")
    def withdrawal_reason(self) -> Self:
        if self.status == "withdrawn" and not self.withdraw_reason.strip():
            raise ValueError("Record why it was withdrawn.")
        if self.status == "active" and self.withdraw_reason:
            raise ValueError("Only a withdrawn record carries a withdrawal reason.")
        return self


class PropositionDocument(_Withdrawable):
    text: PropositionText
    # Optional link to a story-memory fact; the proposition text stays the author's words.
    fact_id: Identifier | None = None
    # The objective layer: what is actually so in the story world, as the author decides.
    truth: Truth = "unknown"
    # Propositions that cannot both be true (conflicting testimonies); kept side by side.
    contradicts_ids: list[Identifier] = Field(default_factory=list, max_length=20)
    note: Note = ""

    def _texts(self) -> list[str]:
        return [self.text, self.note, self.withdraw_reason]

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if not _unique(self.contradicts_ids):
            raise ValueError("Contradicting propositions must not repeat.")
        return self


class KnowledgeEvidence(ControlModel):
    chapter_id: Identifier
    chapter_revision_id: Identifier
    quote: Quote

    def _texts(self) -> list[str]:
        return [self.quote]


class StanceDocument(_Withdrawable):
    proposition_id: Identifier
    holder: HolderKind
    character_id: Identifier | None = None
    attitude: Attitude
    channel: Channel = "unknown"
    # Who told, wrote or showed it (told_by / read from); unknown when None.
    source_character_id: Identifier | None = None
    # Characters: story-time interval by events; None start means "when is unknown".
    start_event_id: Identifier | None = None
    end_event_id: Identifier | None = None
    # Reader: the narrating chapter where the reader is shown it (narrative order).
    start_chapter_id: Identifier | None = None
    end_chapter_id: Identifier | None = None
    branch_id: Identifier | None = None
    evidence: list[KnowledgeEvidence] = Field(default_factory=list, max_length=MAX_EVIDENCE)
    note: Note = ""

    def _texts(self) -> list[str]:
        return [self.note, self.withdraw_reason]

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if (self.holder == "character") != (self.character_id is not None):
            raise ValueError("Only a character stance names its character.")
        if self.holder == "character":
            if self.attitude not in CHARACTER_ATTITUDES:
                raise ValueError("A character cannot hold this attitude.")
            if self.start_chapter_id is not None or self.end_chapter_id is not None:
                raise ValueError("A character's knowledge is placed in story time by events.")
        elif self.holder == "reader":
            if self.attitude not in READER_ATTITUDES or self.source_character_id is not None:
                raise ValueError("The reader cannot hold this attitude or source.")
            if self.start_event_id is not None or self.end_event_id is not None:
                raise ValueError("The reader's knowledge is placed by narrating chapter.")
        else:
            if self.attitude != "plans" or self.channel not in ("planned", "unknown"):
                raise ValueError("An author record is a plan, never story knowledge.")
            if any(
                item is not None
                for item in (
                    self.source_character_id,
                    self.start_event_id,
                    self.end_event_id,
                    self.end_chapter_id,
                )
            ):
                raise ValueError("An author plan names at most its planned chapter.")
        if self.start_event_id is not None and self.start_event_id == self.end_event_id:
            raise ValueError("A knowledge interval needs distinct start and end events.")
        if self.source_character_id is not None and self.source_character_id == self.character_id:
            raise ValueError("The source must be someone else.")
        if len({(item.chapter_id, item.quote) for item in self.evidence}) != len(self.evidence):
            raise ValueError("Evidence must not repeat.")
        return self


class Proposition(Stored, PropositionDocument):
    kind: Literal["proposition"] = "proposition"


class Stance(Stored, StanceDocument):
    kind: Literal["stance"] = "stance"


KnowledgeItem = Proposition | Stance

# ---------------------------------------------------------------------------
# Read models.


class EvidenceView(ControlModel):
    evidence: KnowledgeEvidence
    chapter_title: str | None
    # The quoted chapter's saved text changed (or the chapter is gone): review it.
    stale: bool


class PropositionView(ControlModel):
    proposition: Proposition
    # The linked fact is no longer a confirmed, current fact.
    fact_invalid: bool
    stance_count: int


class StanceView(ControlModel):
    stance: Stance
    evidence: list[EvidenceView]
    evidence_stale: bool
    # Narrative position of the reader anchor / event anchors, when the event names a chapter.
    start_narrative_position: list[int] | None
    # Problems an author should review; never rewritten automatically.
    problems: list[str]


class KnowledgeBoard(ControlModel):
    project_id: str
    propositions: list[PropositionView]
    stances: list[StanceView]


class KnowledgeRevision(ControlModel):
    version: int
    revision_id: str
    created_at: str
    item: KnowledgeItem


class KnowledgeHistory(ControlModel):
    project_id: str
    kind: KnowledgeKind
    entity_id: str
    revisions: list[KnowledgeRevision]


Timing = Literal["in_effect", "unknown"]
# How the stance relates to the author's objective truth.
Alignment = Literal["matches_truth", "contradicts_truth", "truth_unknown", "not_applicable"]


class KnowledgeEntry(ControlModel):
    stance: Stance
    proposition: Proposition
    timing: Timing
    unknown_reason: str | None
    alignment: Alignment
    # Other propositions this holder also has at this point that contradict this one.
    contradicted_by: list[str]
    evidence_stale: bool


class KnowledgeExclusions(ControlModel):
    not_yet: int = 0
    ended: int = 0
    withdrawn: int = 0
    other_branch: int = 0


class KnowledgeSnapshot(ControlModel):
    """What one holder knows or believes at one point, cut by story time, not narration."""

    project_id: str
    holder: HolderKind
    character_id: str | None
    at_event_id: str | None
    at_chapter_id: str | None
    branch_id: str | None
    entries: list[KnowledgeEntry]
    excluded: KnowledgeExclusions


class KnowledgeAtQuery(ControlModel):
    holder: HolderKind
    character_id: Identifier | None = None
    at_event_id: Identifier | None = None
    at_chapter_id: Identifier | None = None
    branch_id: Identifier | None = None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if (self.holder == "character") != (self.character_id is not None):
            raise ValueError("Only a character query names its character.")
        if self.holder == "character" and (
            self.at_event_id is None or self.at_chapter_id is not None
        ):
            raise ValueError("A character is asked at a story event, never at a chapter.")
        if self.holder == "reader" and (self.at_event_id is None) == (self.at_chapter_id is None):
            raise ValueError("Ask the reader at one chapter or one narrated event.")
        if self.holder == "author" and (
            self.at_event_id is not None or self.at_chapter_id is not None
        ):
            raise ValueError("Author plans are not cut by time.")
        return self


class SaveProposition(PropositionDocument):
    pass


class SaveStance(StanceDocument):
    pass
