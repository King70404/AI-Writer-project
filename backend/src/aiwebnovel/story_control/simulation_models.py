"""P1-05 "推演关键选择" contracts: a frozen per-character request and option candidates.

Two entries share one record. ``situation``: from an author-given situation, each chosen
character acts from their own goals, beliefs and constraints. ``outcome``: from an
author-specified result, work backwards to the missing motives, conditions and setups that
could still be written in. Each character's material is selected by the P1-04 selection
service with the ``character`` purpose, so a character is only given what that character
can reach; the author's situation is checked against every withheld secret.

Preparing freezes the exact request and makes no model request. One explicit, metered send
returns one to three options with costs, expectations, reactions, risks and infeasible
points. Options are candidates only: the author may edit, merge or discard them and name
anomalies that stay unexplained for now; nothing is written until the author adopts one
option into one planned scene's goal, and unchosen options never become story facts.
"""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from aiwebnovel.domain.errors import DomainError
from aiwebnovel.story_control.models import Identifier

MAX_OPTIONS = 3
MAX_MERGED = 3
MAX_CHARACTERS = 4
MAX_ACTIONS = 8
MAX_BASIS = 12
MAX_PREREQUISITES = 8
MAX_POINTS = 8
MAX_ANOMALIES = 10
MAX_SIMULATIONS_PER_PROJECT = 300
MAX_OUTPUT_CHARACTERS = 40_000
EVIDENCE_LIMIT = 20_000
SIMULATION_OUTPUT_LIMIT = 8_000

Text = Annotated[str, StringConstraints(max_length=1000)]
Short = Annotated[str, StringConstraints(max_length=300)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Point = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
MaterialKey = Annotated[str, StringConstraints(min_length=1, max_length=120)]
SimulationMode = Literal["situation", "outcome"]
SimulationStatus = Literal["ready", "running", "completed", "failed"]
PrerequisiteKind = Literal["ability", "knowledge", "resource", "motive", "opportunity"]
Reach = Literal["yes", "partial", "no", "not_applicable"]


class SimulationConflict(DomainError):
    message = "The simulation is not in a state that allows this action. Reload it."


class SimulationVersionConflict(DomainError):
    message = "The simulation changed. Reload it before saving."


class SimulationInvalid(DomainError):
    message = "The simulation request is invalid."


class SimulationNotFound(DomainError):
    message = "The simulation is unavailable."


class SimulationConsentRequired(DomainError):
    message = "Confirm sending the frozen simulation request to the cloud model."


class SimulationOptionInvalid(DomainError):
    message = "The option is invalid, cites unreachable material or skips a prerequisite."


class SimulationSceneChanged(DomainError):
    message = "The planned scene changed or is unavailable. Reload it and choose again."


class SimulationOutputInvalid(DomainError):
    message = "The model reply was not valid simulation JSON; it was kept as evidence."


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


def safe(texts: list[str]) -> None:
    for text in texts:
        if any((ord(c) < 32 and c not in "\n\r\t") or 0xD800 <= ord(c) <= 0xDFFF for c in text):
            raise ValueError("Text contains unsupported control characters.")


# ---------------------------------------------------------------------------- options


class Prerequisite(Strict):
    """What an action needs; an unmet one must say how it could be supplied."""

    kind: PrerequisiteKind
    need: Short
    met: Literal["yes", "no", "unknown"]
    supply: Short = ""

    @model_validator(mode="after")
    def checked(self) -> Self:
        safe([self.need, self.supply])
        return self


class CharacterAction(Strict):
    character_id: Identifier
    action: Text
    motive: Text = ""
    # Keys of this character's own frozen material the action rests on.
    basis: list[MaterialKey] = Field(default_factory=list, max_length=MAX_BASIS)
    prerequisites: list[Prerequisite] = Field(default_factory=list, max_length=MAX_PREREQUISITES)

    @model_validator(mode="after")
    def checked(self) -> Self:
        safe([self.action, self.motive, *self.basis])
        if not self.action.strip():
            raise ValueError("An action is required.")
        if len(set(self.basis)) != len(self.basis):
            raise ValueError("Basis keys must not repeat.")
        return self


class SimulationOption(Strict):
    title: Title
    actions: list[CharacterAction] = Field(min_length=1, max_length=MAX_ACTIONS)
    cost: Text = ""
    expected: Text = ""
    reactions: Text = ""
    risks: Text = ""
    infeasible: list[Point] = Field(default_factory=list, max_length=MAX_POINTS)
    # Outcome entry: does this path reach the author's result, and what is still missing.
    reaches_outcome: Reach = "not_applicable"
    missing: list[Point] = Field(default_factory=list, max_length=MAX_POINTS)
    setups: list[Point] = Field(default_factory=list, max_length=MAX_POINTS)

    @model_validator(mode="after")
    def checked(self) -> Self:
        safe([self.title, self.cost, self.expected, self.reactions, self.risks])
        safe([*self.infeasible, *self.missing, *self.setups])
        return self


class SimulationOutput(Strict):
    summary: Text = ""
    # True when the situation holds no real choice: the scene can simply be written.
    quiet: bool = False
    options: list[SimulationOption] = Field(min_length=1, max_length=MAX_OPTIONS)

    @model_validator(mode="after")
    def checked(self) -> Self:
        safe([self.summary])
        return self


class OptionIssue(Strict):
    """A server-side check on one option; adoption is refused while any issue remains."""

    code: Literal["unreachable_basis", "unknown_character", "unsupplied_prerequisite"]
    character_id: str
    detail: str


# ---------------------------------------------------------------------------- frozen request


class FrozenItem(Strict):
    key: str
    text: str


class FrozenCharacter(Strict):
    character_id: str
    name: str
    items: list[FrozenItem]
    # The P1-04 manifest (included and omitted items with reasons), verified before a send.
    manifest: dict[str, object]


class FrozenScene(Strict):
    scene_id: str
    title: str
    plan_version: int
    scene_version: str
    opening_situation: str = ""


class AuthorReview(Strict):
    """The author's working decisions over the model's options (no story data is written)."""

    edits: dict[str, SimulationOption] = Field(default_factory=dict)
    discarded: list[int] = Field(default_factory=list, max_length=MAX_OPTIONS)
    merged: list["MergedOption"] = Field(default_factory=list, max_length=MAX_MERGED)
    anomalies: list[Point] = Field(default_factory=list, max_length=MAX_ANOMALIES)

    @model_validator(mode="after")
    def checked(self) -> Self:
        if any(not key.isdecimal() or int(key) >= MAX_OPTIONS for key in self.edits):
            raise ValueError("Edited option indexes are out of range.")
        if len(set(self.discarded)) != len(self.discarded) or any(
            not 0 <= index < MAX_OPTIONS for index in self.discarded
        ):
            raise ValueError("Discarded indexes must be distinct and in range.")
        if len(set(self.anomalies)) != len(self.anomalies):
            raise ValueError("Anomalies must not repeat.")
        safe(list(self.anomalies))
        return self


class MergedOption(Strict):
    merged_from: list[int] = Field(min_length=2, max_length=MAX_OPTIONS)
    option: SimulationOption

    @model_validator(mode="after")
    def checked(self) -> Self:
        if len(set(self.merged_from)) != len(self.merged_from) or any(
            not 0 <= index < MAX_OPTIONS for index in self.merged_from
        ):
            raise ValueError("Merged indexes must be distinct and in range.")
        return self


AuthorReview.model_rebuild()


class SimulationAdoption(Strict):
    choice: str  # "option:<i>" or "merged:<i>"
    scene_id: str
    plan_version: int
    plan_revision_id: str
    scene_version: str
    adopted_at: str


class Simulation(Strict):
    agenda_versions: dict[Identifier, int] = Field(default_factory=dict, max_length=MAX_CHARACTERS)
    id: str
    project_id: str
    chapter_id: str
    mode: SimulationMode
    status: SimulationStatus
    attempts: int = Field(ge=0, le=1)
    model: dict[str, str | int]
    situation: str
    outcome: str
    author_request: str
    scene: FrozenScene | None
    at_event_id: str | None
    branch_id: str | None
    characters: list[FrozenCharacter]
    summary: str | None = None
    quiet: bool = False
    options: list[SimulationOption] = Field(default_factory=list, max_length=MAX_OPTIONS)
    error: str | None = None
    evidence: str | None = None
    evidence_truncated: bool = False
    review: AuthorReview = Field(default_factory=AuthorReview)
    adoption: SimulationAdoption | None = None
    created_at: str
    updated_at: str


class ChoiceView(Strict):
    """One option as the author currently sees it, with the server's checks."""

    choice: str
    title: str
    option: SimulationOption
    edited: bool
    discarded: bool
    merged_from: list[int] = Field(default_factory=list)
    issues: list[OptionIssue] = Field(default_factory=list)


class SimulationView(Simulation):
    version: int
    request_preview: str
    choices: list[ChoiceView]


class SimulationSummary(Strict):
    id: str
    chapter_id: str
    mode: SimulationMode
    status: SimulationStatus
    version: int
    scene_id: str | None
    character_names: list[str]
    adopted: bool
    created_at: str


class SimulationList(Strict):
    project_id: str
    items: list[SimulationSummary]


# ---------------------------------------------------------------------------- HTTP input


class PrepareSimulation(Strict):
    agenda_versions: dict[Identifier, int] = Field(default_factory=dict, max_length=MAX_CHARACTERS)
    chapter_id: Identifier
    profile_id: str = Field(min_length=1, max_length=100)
    mode: SimulationMode
    character_ids: list[Identifier] = Field(min_length=1, max_length=MAX_CHARACTERS)
    situation: Annotated[str, StringConstraints(max_length=2000)] = ""
    outcome: Annotated[str, StringConstraints(max_length=1000)] = ""
    author_request: Annotated[str, StringConstraints(max_length=500)] = ""
    scene_id: Identifier | None = None
    scene_version: Annotated[str, StringConstraints(min_length=1, max_length=128)] | None = None
    story_event_id: Identifier | None = None
    branch_id: Identifier | None = None

    @model_validator(mode="after")
    def checked(self) -> Self:
        safe([self.situation, self.outcome, self.author_request])
        if len(set(self.character_ids)) != len(self.character_ids):
            raise ValueError("Characters must not repeat.")
        if self.mode == "outcome" and not self.outcome.strip():
            raise ValueError("The outcome entry needs the result to reach.")
        if self.scene_version is not None and self.scene_id is None:
            raise ValueError("A scene version needs its scene.")
        return self


class SendSimulation(Strict):
    cloud_consent: bool = False


class AdoptChoice(Strict):
    choice: Annotated[str, StringConstraints(pattern=r"^(option|merged):[0-2]$")]
    scene_id: Identifier
    scene_version: Annotated[str, StringConstraints(min_length=1, max_length=128)]
