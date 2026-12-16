"""Persisted form of a frozen P1-03 scene target inside pydantic documents.

The application layer keeps ``SceneTarget`` as a plain dataclass; chapter drafts and
consistency reviews are strict pydantic documents, so they store this mirror instead.
"""

from pydantic import BaseModel, ConfigDict

from aiwebnovel.ai_writing.application.models import SceneTarget


class SceneTargetRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    scene_id: str
    title: str
    plan_revision_id: str
    plan_version: int
    scene_version: str
    goal_recorded: bool
    pov_character_id: str | None = None
    pov_character_name: str | None = None
    opening_situation: str = ""
    action_purpose: str = ""
    open_questions: str = ""
    end_condition: str = ""
    forbidden_reveals: list[str] = []

    @classmethod
    def of(cls, target: SceneTarget | None) -> "SceneTargetRecord | None":
        if target is None:
            return None
        return cls.model_validate(
            {
                name: getattr(target, name)
                for name in cls.model_fields
                if name != "forbidden_reveals"
            }
            | {"forbidden_reveals": list(target.forbidden_reveals)}
        )

    def target(self) -> SceneTarget:
        return SceneTarget.from_payload(self.model_dump())
