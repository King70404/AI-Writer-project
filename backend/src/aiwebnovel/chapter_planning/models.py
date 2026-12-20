"""Bounded chapter planning contracts; list order is the author's scene/beat order."""

import hashlib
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


Reveal = Annotated[str, StringConstraints(min_length=1, max_length=200, strip_whitespace=True)]


class SceneGoal(PlanningModel):
    """P1-03: what the writer must achieve in this scene, versioned with the plan revision.

    Every field is optional so an author can fill only the key items. Scenes saved before
    goals existed carry ``goal=None`` and are shown as "not recorded", never inferred.
    """

    pov_character_id: Identifier | None = None
    opening_situation: str = Field(default="", max_length=1000)
    action_purpose: str = Field(default="", max_length=1000)
    open_questions: str = Field(default="", max_length=1000)
    end_condition: str = Field(default="", max_length=1000)
    forbidden_reveals: list[Reveal] = Field(default_factory=list, max_length=10)


class PlannedScene(PlanningModel):
    id: Identifier
    title: str = Field(max_length=120)
    setting: str = Field(max_length=500)
    character_ids: list[Identifier] = Field(max_length=20)
    beats: list[PlannedBeat] = Field(max_length=12)
    goal: SceneGoal | None = None


def scene_version(scene: PlannedScene) -> str:
    """Content version of one scene and its beats; unrelated plan edits leave it unchanged."""
    return hashlib.sha256(scene.model_dump_json().encode()).hexdigest()


def raw_scene_version(scenes: object, scene_id: str) -> str | None:
    """Version of a scene inside a stored plan payload, or ``None`` if it is absent/invalid."""
    if not isinstance(scenes, list):
        return None
    for raw in scenes:
        if isinstance(raw, dict) and raw.get("id") == scene_id:
            try:
                return scene_version(PlannedScene.model_validate(raw))
            except ValueError:
                return None
    return None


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
        # Scene goals reach a request only for the selected scene (its own labelled
        # source), so other scenes' purposes and forbidden reveals never leak through.
        return self.model_dump_json(include=fields, exclude={"scenes": {"__all__": {"goal"}}})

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
            include=set(ChapterPlanDocument.model_fields) - {"writing_method_selections"},
            exclude={"scenes": {"__all__": {"goal"}}},
        )
        if len(serialized) > 12_000:
            raise ValueError("The chapter plan must fit within 12000 characters.")
        # Goals are sent one scene at a time; bound them separately.
        goals = [scene.goal for scene in self.scenes if scene.goal is not None]
        if sum(len(goal.model_dump_json()) for goal in goals) > 24_000:
            raise ValueError("Scene goals must fit within 24000 characters.")
        if any(len(g.forbidden_reveals) != len(set(g.forbidden_reveals)) for g in goals):
            raise ValueError("Forbidden reveals must not repeat.")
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
            *[
                value
                for s in self.scenes
                if s.goal is not None
                for value in (
                    s.goal.opening_situation,
                    s.goal.action_purpose,
                    s.goal.open_questions,
                    s.goal.end_condition,
                    *s.goal.forbidden_reveals,
                )
            ],
        ]


class SaveChapterPlan(ChapterPlanDocument):
    expected_version: int = Field(ge=0)


class ChapterPlan(ChapterPlanDocument):
    chapter_id: str
    project_id: str
    version: int = Field(ge=1)
    revision_id: str
    updated_at: str
    # P1-03: each scene's content version, which a "本步目标" request must name.
    scene_versions: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def computed_scene_versions(self) -> Self:
        object.__setattr__(
            self, "scene_versions", {scene.id: scene_version(scene) for scene in self.scenes}
        )
        return self
