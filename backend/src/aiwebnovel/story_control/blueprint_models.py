"""P1-06 whole-book blueprint candidates (全书构想候选) from one idea or an old manuscript.

Preparing freezes either one sentence of inspiration or up to ``MAX_CHAPTERS`` saved chapters
(at most ``MAX_TOTAL_CHARACTERS``), with the character list and existing goal titles; it
never calls a model. One explicit, metered send returns cards: core conflicts, reader
expectations, character growth, ending options, main/sub lines split into stages with payoff
conditions and required scenes, and open questions for the author.

Cards are candidates. The author may edit a card while adopting it; only adoption writes,
each card through the normal story control validation: a conflict or a line becomes a goal,
an expectation becomes a planned plot thread, growth becomes a growth point of an existing
character, and an ending becomes an *option* on a book goal. No card ever writes a goal's
decided outcome or any off-screen fact; the ending stays undecided until the author decides.
"""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from aiwebnovel.domain.errors import DomainError
from aiwebnovel.story_control.models import Identifier

MAX_CHAPTERS = 10
MAX_TOTAL_CHARACTERS = 30_000
MAX_FROZEN_CHARACTERS = 200
MAX_FROZEN_GOALS = 100
MAX_BLUEPRINTS_PER_PROJECT = 200
MAX_OUTPUT_CHARACTERS = 40_000
EVIDENCE_LIMIT = 20_000
BLUEPRINT_OUTPUT_LIMIT = 8_000

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Text = Annotated[str, StringConstraints(max_length=1000)]
Point = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
Quote = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
BlueprintSource = Literal["inspiration", "manuscript"]
BlueprintStatus = Literal["ready", "running", "completed", "failed"]
CardKind = Literal["conflict", "expectation", "growth", "ending", "line"]
CARD_KINDS: tuple[CardKind, ...] = ("conflict", "expectation", "growth", "ending", "line")
CardProblem = Literal["quote_not_found", "unknown_chapter", "unknown_character", "needs_character"]
AdoptAction = Literal["created", "appended", "already"]


class BlueprintConflict(DomainError):
    message = "The blueprint is not in a state that allows this action. Reload it."


class BlueprintVersionConflict(DomainError):
    message = "The blueprint changed. Reload it before saving."


class BlueprintStale(DomainError):
    message = "The quoted manuscript changed after preparation. Prepare the blueprint again."


class BlueprintInvalid(DomainError):
    message = "The blueprint request is invalid."


class BlueprintNotFound(DomainError):
    message = "The blueprint is unavailable."


class BlueprintConsentRequired(DomainError):
    message = "Confirm sending the frozen blueprint request to the cloud model."


class BlueprintCardInvalid(DomainError):
    message = "The selected card is invalid, refers outside the snapshot or needs a character."


class BlueprintOutputInvalid(DomainError):
    message = "The model reply was not valid blueprint JSON; it was kept as evidence."


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


def safe(texts: list[str]) -> None:
    for text in texts:
        if any((ord(c) < 32 and c not in "\n\r\t") or 0xD800 <= ord(c) <= 0xDFFF for c in text):
            raise ValueError("Text contains unsupported control characters.")


# ---------------------------------------------------------------------------- model output


class CardEvidence(Strict):
    chapter_id: Identifier
    quote: Quote

    @model_validator(mode="after")
    def checked(self) -> Self:
        safe([self.quote])
        return self


class ConflictCard(Strict):
    title: Title
    conflict: Text = ""
    desire: Text = ""
    obstacle: Text = ""
    evidence: CardEvidence | None = None

    @model_validator(mode="after")
    def checked(self) -> Self:
        safe([self.title, self.conflict, self.desire, self.obstacle])
        return self


class ExpectationCard(Strict):
    """A reader expectation (阅读期待) the book promises; adopted as a planned thread."""

    title: Title
    content: Text = ""
    evidence: CardEvidence | None = None

    @model_validator(mode="after")
    def checked(self) -> Self:
        safe([self.title, self.content])
        return self


class GrowthCard(Strict):
    character_id: Identifier | None = None
    name: Title
    start: Text = ""
    end: Text = ""
    turning_points: list[Point] = Field(default_factory=list, max_length=5)
    evidence: CardEvidence | None = None

    @model_validator(mode="after")
    def checked(self) -> Self:
        safe([self.name, self.start, self.end, *self.turning_points])
        return self


class EndingCard(Strict):
    title: Title
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]

    @model_validator(mode="after")
    def checked(self) -> Self:
        safe([self.title, self.text])
        return self


class StageCard(Strict):
    title: Title
    change: Text = ""
    payoff_conditions: list[Point] = Field(default_factory=list, max_length=8)
    required_scenes: list[
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    ] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def checked(self) -> Self:
        safe([self.title, self.change, *self.payoff_conditions, *self.required_scenes])
        if len(set(self.payoff_conditions)) != len(self.payoff_conditions):
            raise ValueError("Payoff conditions must not repeat.")
        return self


class LineCard(Strict):
    line: Literal["main", "sub"]
    title: Title
    conflict: Text = ""
    stages: list[StageCard] = Field(default_factory=list, max_length=8)
    evidence: CardEvidence | None = None

    @model_validator(mode="after")
    def checked(self) -> Self:
        safe([self.title, self.conflict])
        return self


class BlueprintOutput(Strict):
    summary: Text = ""
    conflicts: list[ConflictCard] = Field(default_factory=list, max_length=3)
    expectations: list[ExpectationCard] = Field(default_factory=list, max_length=8)
    growth: list[GrowthCard] = Field(default_factory=list, max_length=8)
    endings: list[EndingCard] = Field(default_factory=list, max_length=3)
    lines: list[LineCard] = Field(default_factory=list, max_length=6)
    questions: list[Point] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def checked(self) -> Self:
        safe([self.summary])
        return self


AnyCard = ConflictCard | ExpectationCard | GrowthCard | EndingCard | LineCard
CARD_TYPES: dict[CardKind, type[AnyCard]] = {
    "conflict": ConflictCard,
    "expectation": ExpectationCard,
    "growth": GrowthCard,
    "ending": EndingCard,
    "line": LineCard,
}
CARD_FIELDS: dict[CardKind, str] = {
    "conflict": "conflicts",
    "expectation": "expectations",
    "growth": "growth",
    "ending": "endings",
    "line": "lines",
}


# ---------------------------------------------------------------------------- frozen record


class FrozenChapter(Strict):
    chapter_id: str
    title: str
    revision_id: str
    characters: int
    content: str


class FrozenName(Strict):
    id: str
    name: str


class CardIssue(Strict):
    code: CardProblem
    detail: str


class CardView(Strict):
    key: str
    kind: CardKind
    card: dict[str, object]
    original: dict[str, object]
    edited: bool
    issues: list[CardIssue]
    receipt: "AdoptReceipt | None"


class AdoptReceipt(Strict):
    action: AdoptAction
    target_kind: Literal["goal", "thread", "traits", "ending_option"]
    target_id: str
    version: int
    edited: bool
    adopted_at: str


CardView.model_rebuild()


class Blueprint(Strict):
    id: str
    project_id: str
    source: BlueprintSource
    status: BlueprintStatus
    attempts: int = Field(ge=0, le=1)
    model: dict[str, str | int]
    inspiration: str
    author_request: str
    chapters: list[FrozenChapter]
    total_characters: int
    characters: list[FrozenName]
    goals: list[FrozenName]
    summary: str | None = None
    output: BlueprintOutput | None = None
    error: str | None = None
    evidence: str | None = None
    evidence_truncated: bool = False
    edits: dict[str, dict[str, object]] = Field(default_factory=dict)
    receipts: dict[str, AdoptReceipt] = Field(default_factory=dict)
    created_at: str
    updated_at: str


class BlueprintView(Strict):
    id: str
    project_id: str
    version: int
    source: BlueprintSource
    status: BlueprintStatus
    attempts: int
    model_name: str
    model_kind: str
    inspiration: str
    author_request: str
    chapters: list[dict[str, object]]
    total_characters: int
    characters: list[FrozenName]
    summary: str | None
    questions: list[str]
    cards: list[CardView]
    error: str | None
    evidence: str | None
    evidence_truncated: bool
    request_preview: str
    created_at: str
    updated_at: str


class BlueprintSummary(Strict):
    id: str
    version: int
    source: BlueprintSource
    status: BlueprintStatus
    adopted: int
    created_at: str


class BlueprintList(Strict):
    project_id: str
    items: list[BlueprintSummary]


# ---------------------------------------------------------------------------- HTTP input


class PrepareBlueprint(Strict):
    profile_id: str = Field(min_length=1, max_length=100)
    source: BlueprintSource
    inspiration: Annotated[str, StringConstraints(max_length=2000)] = ""
    chapter_ids: list[Identifier] = Field(default_factory=list, max_length=MAX_CHAPTERS)
    author_request: Annotated[str, StringConstraints(max_length=500)] = ""

    @model_validator(mode="after")
    def checked(self) -> Self:
        safe([self.inspiration, self.author_request])
        if self.source == "inspiration" and (not self.inspiration.strip() or self.chapter_ids):
            raise ValueError("An inspiration entry gives the idea and no chapters.")
        if self.source == "manuscript" and (not self.chapter_ids or self.inspiration.strip()):
            raise ValueError("A manuscript entry names chapters.")
        if len(set(self.chapter_ids)) != len(self.chapter_ids):
            raise ValueError("Chapters must not repeat.")
        return self


class SendBlueprint(Strict):
    cloud_consent: bool = False


CardKey = Annotated[
    str, StringConstraints(pattern=r"^(conflict|expectation|growth|ending|line):[0-7]$")
]


class AdoptBlueprint(Strict):
    cards: list[CardKey] = Field(min_length=1, max_length=40)
    # The author's edited version of any selected card (same shape as the model's card).
    edits: dict[CardKey, dict[str, object]] = Field(default_factory=dict)
    # The book goal that receives adopted ending options; defaults to the one conflict goal
    # adopted from this blueprint when there is exactly one.
    ending_goal_id: Identifier | None = None

    @model_validator(mode="after")
    def checked(self) -> Self:
        if len(set(self.cards)) != len(self.cards) or any(
            key not in self.cards for key in self.edits
        ):
            raise ValueError("Cards must not repeat and edits belong to selected cards.")
        return self
