"""Bounded chapter planning contracts; list order is the author's scene/beat order."""

from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from aiwebnovel.domain.errors import DomainError


class PlanningConflict(DomainError):
    message = "The chapter plan changed. Reload it before saving."


class PlanningReferenceInvalid(DomainError):
    message = "A selected story asset or writing rule is unavailable in this project."


Identifier = Annotated[
    str,
    StringConstraints(min_length=1, max_length=60, pattern=r"^[A-Za-z0-9_-]+$"),
]
Focus = Annotated[str, StringConstraints(min_length=1, max_length=200, strip_whitespace=True)]


class PlanningModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class PlannedBeat(PlanningModel):
    id: Identifier
    action: str = Field(max_length=1000)
    change: str = Field(max_length=1000)


class PlannedScene(PlanningModel):
    id: Identifier
    title: str = Field(max_length=120)
    setting: str = Field(max_length=500)
    character_ids: list[Identifier] = Field(max_length=20)
    beats: list[PlannedBeat] = Field(max_length=12)


class SelectedMethod(PlanningModel):
    """An immutable revision identifies the method's values even after later edits."""

    rule_version_id: Identifier
    method_id: Identifier
    required: bool = False


class ChapterPlanDocument(PlanningModel):
    memory_focuses: list[Focus] = Field(min_length=1, max_length=3)
    target_characters: int = Field(ge=200, le=20_000)
    chapter_goal: str = Field(max_length=2000)
    conflict: str = Field(max_length=2000)
    continuity_notes: str = Field(max_length=4000)
    scenes: list[PlannedScene] = Field(max_length=12)
    include_story_bible: bool
    writing_rule_revision_ids: list[Identifier] = Field(max_length=8)
    # Revisions without individual choices retain the historical "whole set" behavior.
    writing_method_selections: list[SelectedMethod] = Field(default_factory=list, max_length=64)

    def prompt_document(self) -> str:
        """Selection metadata stays local and never leaks into either side of a trial."""
        fields = set(ChapterPlanDocument.model_fields) - {
            "writing_rule_revision_ids",
            "writing_method_selections",
        }
        return self.model_dump_json(include=fields)

    @model_validator(mode="after")
    def consistent_document(self) -> Self:
        sequences = [
            self.memory_focuses,
            [scene.id for scene in self.scenes],
            self.writing_rule_revision_ids,
            *[scene.character_ids for scene in self.scenes],
            *[[beat.id for beat in scene.beats] for scene in self.scenes],
        ]
        if any(len(sequence) != len(set(sequence)) for sequence in sequences):
            raise ValueError("Planning identifiers and memory focuses must not repeat.")
        # Reject unpaired surrogates and controls that cannot safely cross the model boundary.
        for text in self._texts():
            if any((ord(c) < 32 and c not in "\n\r\t") or 0xD800 <= ord(c) <= 0xDFFF for c in text):
                raise ValueError("Planning text contains unsupported control characters.")
        selected = set()
        for method in self.writing_method_selections:
            key = (method.rule_version_id, method.method_id)
            if method.rule_version_id not in self.writing_rule_revision_ids or key in selected:
                raise ValueError("Method choices must be unique and belong to selected versions.")
            selected.add(key)
        # Preserve the original 12k limit, including for old plans at the exact boundary.
        serialized = self.model_dump_json(
            include=set(ChapterPlanDocument.model_fields) - {"writing_method_selections"}
        )
        if len(serialized) > 12_000:
            raise ValueError("The chapter plan must fit within 12000 characters.")
        return self

    def _texts(self) -> list[str]:
        return [
            *self.memory_focuses,
            self.chapter_goal,
            self.conflict,
            self.continuity_notes,
            *self.writing_rule_revision_ids,
            *[value for s in self.scenes for value in (s.id, s.title, s.setting, *s.character_ids)],
            *[value for s in self.scenes for b in s.beats for value in (b.id, b.action, b.change)],
        ]


class SaveChapterPlan(ChapterPlanDocument):
    expected_version: int = Field(ge=0)


class ChapterPlan(ChapterPlanDocument):
    chapter_id: str
    project_id: str
    version: int = Field(ge=1)
    revision_id: str
    updated_at: str
