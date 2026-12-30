"""Resolve only author-selected assets; keep source identities in the model preview."""

from collections.abc import Callable
from dataclasses import replace
from typing import Protocol

from aiwebnovel.ai_writing.application.models import ContextSource, SceneTarget
from aiwebnovel.ai_writing.errors import (
    AIContextChanged,
    AIRequiredMethodsOverflow,
    AISceneGoalChanged,
)
from aiwebnovel.chapter_planning.models import (
    ChapterPlan,
    ChapterPlanDocument,
    PlanningReferenceInvalid,
    SaveChapterPlan,
    SelectedMethod,
    scene_version,
)
from aiwebnovel.character.application.queries import GetCharacterQuery
from aiwebnovel.character.application.services import CharacterQueryService
from aiwebnovel.domain.errors import DomainError
from aiwebnovel.novel_structure.application.queries import GetChapterQuery
from aiwebnovel.novel_structure.application.services import NovelStructureQueryService
from aiwebnovel.story_bible.application.queries import GetStoryBibleForProjectQuery
from aiwebnovel.story_bible.application.services import StoryBibleQueryService

RuleValidator = Callable[[str, tuple[str, ...]], object]


class RuleSources(Protocol):
    def __call__(
        self,
        project_id: str,
        revision_ids: tuple[str, ...],
        selected: tuple[SelectedMethod, ...] = (),
    ) -> tuple[ContextSource, ...]: ...


class PlanningRepository(Protocol):
    def get(self, chapter_id: str) -> ChapterPlan | None: ...

    def save(self, chapter_id: str, document: SaveChapterPlan) -> ChapterPlan: ...


class ChapterPlanningService:
    def __init__(
        self,
        repository: PlanningRepository,
        structure: NovelStructureQueryService,
        characters: CharacterQueryService,
        story_bibles: StoryBibleQueryService,
        validate_rule_revisions: RuleValidator,
        snapshot_rules: RuleSources,
    ) -> None:
        self._repository = repository
        self._structure = structure
        self._characters = characters
        self._story_bibles = story_bibles
        self._validate_rule_revisions = validate_rule_revisions
        self._snapshot_rules = snapshot_rules
        # P3-03: the chapter's latest drafting application of transferable methods,
        # attached at composition (abstract fields only); ``None`` keeps old behavior.
        self.method_source: Callable[[str, str], ContextSource | None] | None = None
        # P3-06: the author's scoped personal experience for this chapter (records use).
        self.experience_source: Callable[[str, str], ContextSource | None] | None = None

    def get(self, chapter_id: str) -> ChapterPlan | None:
        return self._repository.get(chapter_id)

    def save(self, chapter_id: str, document: SaveChapterPlan) -> ChapterPlan:
        # The planning repository also checks soft-deleted project ownership. The
        # structure snapshot supplies chapter metadata, not that visibility check.
        self.get(chapter_id)
        chapter = self._structure.get_chapter(GetChapterQuery(chapter_id))
        try:
            self._asset_sources(chapter.project_id, document)
            revision_ids = tuple(document.writing_rule_revision_ids)
            if document.writing_method_selections:
                self._snapshot_rules(
                    chapter.project_id, revision_ids, tuple(document.writing_method_selections)
                )
            else:
                self._validate_rule_revisions(chapter.project_id, revision_ids)
        except AIRequiredMethodsOverflow:
            # The plan is editable even if its required set exceeds the generation budget.
            # Context construction will refuse to send it until the author has made a choice.
            pass
        except DomainError:
            raise PlanningReferenceInvalid from None
        return self._repository.save(chapter_id, document)

    def _asset_sources(
        self, project_id: str, document: ChapterPlanDocument
    ) -> tuple[ContextSource, ...]:
        sources: list[ContextSource] = []
        character_ids = dict.fromkeys(
            identifier for scene in document.scenes for identifier in scene.character_ids
        )
        # A viewpoint character must belong to this project, even when not listed in the
        # scene's cast; it is validated here but only its name enters the scene goal.
        for scene in document.scenes:
            pov = scene.goal.pov_character_id if scene.goal is not None else None
            if pov is not None and pov not in character_ids:
                character = self._characters.get_character(GetCharacterQuery(pov))
                if character.project_id != project_id:
                    raise PlanningReferenceInvalid
        for identifier in character_ids:
            character = self._characters.get_character(GetCharacterQuery(identifier))
            if character.project_id != project_id:
                raise PlanningReferenceInvalid
            sources.append(
                ContextSource(
                    "planning_assets",
                    ((character.character_id, character.current_revision_id),),
                    f"人物: {character.name}\n角色: {character.role}\n{character.profile}",
                    "章节场景明确关联的人物当前版本",
                    None,
                    False,
                )
            )
        if document.include_story_bible:
            bible = self._story_bibles.get_story_bible_for_project(
                GetStoryBibleForProjectQuery(project_id)
            )
            sources.append(
                ContextSource(
                    "planning_assets",
                    ((bible.story_bible_id, bible.current_revision_id),),
                    f"设定: {bible.title}\n{bible.content}",
                    "作者选择关联的小说设定当前版本",
                    None,
                    False,
                )
            )
        remaining = 12_000
        bounded = []
        for source in sources:
            text = source.text[:remaining]
            bounded.append(
                replace(
                    source,
                    text=text,
                    truncated=len(text) != len(source.text),
                    omitted_reason="章节关联资料预算已用完" if not text else None,
                )
            )
            remaining -= len(text)
        return tuple(bounded)

    def context_sources(self, chapter_id: str) -> tuple[ContextSource, ...]:
        plan = self.get(chapter_id)
        if plan is None:
            if self.method_source is None and self.experience_source is None:
                return ()
            chapter = self._structure.get_chapter(GetChapterQuery(chapter_id))
            return self._transferable(chapter.project_id, chapter_id) + self._experience(
                chapter.project_id, chapter_id
            )
        document = ChapterPlanDocument.model_validate(
            plan.model_dump(
                exclude={
                    "chapter_id",
                    "project_id",
                    "version",
                    "revision_id",
                    "updated_at",
                    "scene_versions",
                }
            )
        )
        source = ContextSource(
            "chapter_plan",
            ((chapter_id, plan.revision_id),),
            document.prompt_document(),
            "作者已保存的章节重点、目标字数、冲突、场景与情节推进顺序",
            None,
            False,
        )
        try:
            revision_ids = tuple(plan.writing_rule_revision_ids)
            methods = (
                self._snapshot_rules(
                    plan.project_id, revision_ids, tuple(plan.writing_method_selections)
                )
                if plan.writing_method_selections
                else self._snapshot_rules(plan.project_id, revision_ids)
            )
            sources = (
                source,
                *methods,
                *self._transferable(plan.project_id, chapter_id),
                *self._asset_sources(plan.project_id, document),
            )
        except AIRequiredMethodsOverflow:
            raise
        except DomainError:
            raise AIContextChanged from None
        current = self.get(chapter_id)
        if current is None or current.revision_id != plan.revision_id:
            raise AIContextChanged
        return sources + self._experience(plan.project_id, chapter_id)

    def _experience(self, project_id: str, chapter_id: str) -> tuple[ContextSource, ...]:
        if self.experience_source is None:
            return ()
        found = self.experience_source(project_id, chapter_id)
        return () if found is None else (found,)

    def _transferable(self, project_id: str, chapter_id: str) -> tuple[ContextSource, ...]:
        if self.method_source is None:
            return ()
        found = self.method_source(project_id, chapter_id)
        return () if found is None else (found,)

    def scene_goal(
        self, chapter_id: str, scene_id: str, expected_scene_version: str | None = None
    ) -> tuple[ContextSource, SceneTarget]:
        """Freeze one planned scene's goal as the request's "本步目标"; never calls a model.

        ``expected_scene_version`` is what the author saw; a mismatch or missing scene
        refuses instead of preparing against a goal the author has not reviewed.
        """
        plan = self.get(chapter_id)
        scene = (
            None
            if plan is None
            else next((item for item in plan.scenes if item.id == scene_id), None)
        )
        if plan is None or scene is None:
            raise AISceneGoalChanged
        version = scene_version(scene)
        if expected_scene_version is not None and expected_scene_version != version:
            raise AISceneGoalChanged
        goal = scene.goal
        pov_name = None
        if goal is not None and goal.pov_character_id is not None:
            try:
                character = self._characters.get_character(GetCharacterQuery(goal.pov_character_id))
            except DomainError:
                raise AISceneGoalChanged from None
            if character.project_id != plan.project_id:
                raise AISceneGoalChanged
            pov_name = character.name
        target = SceneTarget(
            scene_id=scene.id,
            title=scene.title,
            plan_revision_id=plan.revision_id,
            plan_version=plan.version,
            scene_version=version,
            goal_recorded=goal is not None,
            pov_character_id=goal.pov_character_id if goal else None,
            pov_character_name=pov_name,
            opening_situation=goal.opening_situation if goal else "",
            action_purpose=goal.action_purpose if goal else "",
            open_questions=goal.open_questions if goal else "",
            end_condition=goal.end_condition if goal else "",
            forbidden_reveals=tuple(goal.forbidden_reveals) if goal else (),
        )
        beats = "\n".join(
            f"- {beat.action}" + (f" → {beat.change}" if beat.change else "")
            for beat in scene.beats
        )
        # The goal itself is never cut; only an unusually long beat list is bounded.
        bounded = beats[:4_000]
        source = ContextSource(
            "scene_goal",
            ((scene.id, version),),
            target.prompt_text() + (f"\n推进点:\n{bounded}" if bounded else ""),
            "作者选择的本步目标场景及其推进点(该场景版本)",
            None,
            len(bounded) != len(beats),
        )
        current = self.get(chapter_id)
        if current is None or current.revision_id != plan.revision_id:
            raise AISceneGoalChanged
        return source, target
