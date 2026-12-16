"""Bounded current snapshots, read only through public application services."""

from collections.abc import Callable
from dataclasses import replace

from aiwebnovel.ai_writing.application.models import (
    ChapterWritingContext,
    ContextManifest,
    ContextSource,
    MethodSource,
    SceneTarget,
)
from aiwebnovel.ai_writing.errors import (
    AIContextChanged,
    AIRequiredMethodsOverflow,
    AISceneGoalChanged,
)
from aiwebnovel.character.application.queries import ListCharactersForProjectQuery
from aiwebnovel.character.application.services import CharacterQueryService
from aiwebnovel.novel_structure.application.queries import (
    GetChapterContentQuery,
    GetChapterQuery,
    GetOutlineForProjectQuery,
    GetVolumeQuery,
    ListChaptersQuery,
)
from aiwebnovel.novel_structure.application.services import NovelStructureQueryService
from aiwebnovel.novel_structure.errors import OutlineNotFound
from aiwebnovel.project.application.queries import GetProjectQuery
from aiwebnovel.project.application.services import ProjectQueryService
from aiwebnovel.story_bible.application.errors import StoryBibleForProjectNotFound
from aiwebnovel.story_bible.application.queries import GetStoryBibleForProjectQuery
from aiwebnovel.story_bible.application.services import StoryBibleQueryService

CONTEXT_CHARACTER_BUDGET = 60_000
CURRENT_CONTENT_LIMIT = 24_000
PREVIOUS_CONTENT_LIMIT = 8_000
CHARACTER_CONTEXT_LIMIT = 6_000


class _Assembly:
    def __init__(self) -> None:
        self.parts: list[str] = []
        self.included: list[str] = []
        self.omitted: list[str] = []
        self.count = 0
        self.truncated = False
        self.sources: list[ContextSource] = []

    def add(
        self,
        source: str,
        text: str | None,
        limit: int,
        *,
        tail: bool = False,
        references: tuple[tuple[str, str], ...] = (),
    ) -> None:
        if text is None:
            self.omitted.append(source)
            self.sources.append(
                ContextSource(source, references, "", "相关创作资料", "尚未创建或无匹配内容", False)
            )
            return
        label = f"\n[{source}]\n"
        available = max(0, min(limit, CONTEXT_CHARACTER_BUDGET - self.count - len(label)))
        if available == 0:
            self.omitted.append(source)
            self.truncated = True
            self.sources.append(
                ContextSource(source, references, "", "相关创作资料", "上下文预算已用完", True)
            )
            return
        truncated = len(text) > available
        if len(text) > available:
            self.truncated = True
            text = text[-available:] if tail else text[:available]
        self.parts.append(label + text)
        self.count += len(label) + len(text)
        self.sources.append(
            ContextSource(
                source,
                references,
                text,
                "最近正文尾部" if tail else "当前有效版本的相关创作资料",
                None,
                truncated,
            )
        )
        if source not in self.included:
            self.included.append(source)

    def finish(self, scene_target: SceneTarget | None = None) -> ChapterWritingContext:
        return ChapterWritingContext(
            "".join(self.parts),
            ContextManifest(
                tuple(self.included),
                tuple(self.omitted),
                self.truncated,
                self.count,
                tuple(self.sources),
            ),
            scene_target,
        )


class ChapterWritingContextBuilder:
    def __init__(
        self,
        structure: NovelStructureQueryService,
        projects: ProjectQueryService,
        story_bibles: StoryBibleQueryService,
        characters: CharacterQueryService,
        extra_source_reader: Callable[[str], tuple[ContextSource, ...]] | None = None,
        scene_goal_reader: (
            Callable[[str, str, str | None], tuple[ContextSource, SceneTarget]] | None
        ) = None,
    ) -> None:
        self._structure = structure
        self._projects = projects
        self._story_bibles = story_bibles
        self._characters = characters
        self._extra_source_reader = extra_source_reader
        self._scene_goal_reader = scene_goal_reader

    def build(
        self,
        chapter_id: str,
        scene_id: str | None = None,
        scene_version: str | None = None,
    ) -> ChapterWritingContext:
        chapter = self._structure.get_chapter(GetChapterQuery(chapter_id))
        content = self._structure.get_chapter_content(GetChapterContentQuery(chapter_id))
        if (
            content.current_revision_id != chapter.current_revision_id
            or content.project_id != chapter.project_id
            or content.volume_id != chapter.volume_id
        ):
            raise AIContextChanged
        result = _Assembly()
        result.add(
            "current_chapter",
            f"position={chapter.position}\ntitle={chapter.title}\nsummary={chapter.summary}",
            4_000,
            references=((chapter.chapter_id, chapter.current_revision_id),),
        )
        result.add(
            "current_chapter",
            content.content,
            CURRENT_CONTENT_LIMIT,
            tail=True,
            references=((chapter.chapter_id, content.current_revision_id),),
        )
        scene_target = None
        if scene_id is not None:
            # P1-03: the selected scene goal comes right after the manuscript, ahead of
            # broad background, so the writer sees this step's purpose and limits first.
            if self._scene_goal_reader is None:
                raise AISceneGoalChanged
            goal_source, scene_target = self._scene_goal_reader(chapter_id, scene_id, scene_version)
            result.add(
                goal_source.source,
                goal_source.text,
                12_000,
                references=goal_source.references,
            )
            assembled = result.sources[-1]
            if assembled.truncated or assembled.omitted_reason is not None:
                # A partial goal could drop a forbidden reveal: refuse instead.
                raise AISceneGoalChanged
            result.sources[-1] = replace(
                assembled, reason=goal_source.reason, truncated=goal_source.truncated
            )
            result.truncated |= goal_source.truncated
        if self._extra_source_reader is not None:
            # Author-selected plans and immutable rule versions take priority over
            # broad background. Preserve their provenance and omission diagnostics.
            for source in self._extra_source_reader(chapter_id):
                # Never slice a serialized method when the outer budget is tighter.
                # Normal plans reserve method space before the larger linked assets.
                if isinstance(source, MethodSource) and source.text:
                    available = (
                        CONTEXT_CHARACTER_BUDGET - result.count - len(f"\n[{source.source}]\n")
                    )
                    if len(source.text) > min(12_000, available):
                        if source.required:
                            raise AIRequiredMethodsOverflow
                        result.add(source.source, None, 0, references=source.references)
                        result.sources[-1] = replace(
                            result.sources[-1],
                            reason=source.reason,
                            omitted_reason="上下文预算不足，整组省略本版写作方法。",
                            truncated=True,
                        )
                        result.truncated = True
                        continue
                result.add(
                    source.source,
                    None if source.omitted_reason is not None else source.text,
                    12_000,
                    references=source.references,
                )
                assembled = result.sources[-1]
                result.sources[-1] = replace(
                    assembled,
                    reason=source.reason,
                    omitted_reason=source.omitted_reason or assembled.omitted_reason,
                    truncated=assembled.truncated or source.truncated,
                )
                result.truncated |= source.truncated
        try:
            outline = self._structure.get_outline_for_project(
                GetOutlineForProjectQuery(chapter.project_id)
            )
        except OutlineNotFound:
            result.add("outline", None, 3_000)
        else:
            result.add(
                "outline",
                f"{outline.title}\n{outline.summary}",
                3_000,
                references=((outline.outline_id, outline.current_revision_id),),
            )
        try:
            bible = self._story_bibles.get_story_bible_for_project(
                GetStoryBibleForProjectQuery(chapter.project_id)
            )
        except StoryBibleForProjectNotFound:
            result.add("story_bible", None, 16_000)
        else:
            result.add(
                "story_bible",
                f"{bible.title}\n{bible.content}",
                16_000,
                references=((bible.story_bible_id, bible.current_revision_id),),
            )
        volume = self._structure.get_volume(GetVolumeQuery(chapter.volume_id))
        if volume.project_id != chapter.project_id:
            raise AIContextChanged
        result.add(
            "volume",
            f"{volume.title}\n{volume.summary}",
            3_000,
            references=((volume.volume_id, volume.current_revision_id),),
        )
        earlier = tuple(
            item
            for item in self._structure.list_chapters(ListChaptersQuery(chapter.volume_id))
            if item.position < chapter.position
            and item.volume_id == chapter.volume_id
            and item.project_id == chapter.project_id
        )
        if earlier:
            previous = max(earlier, key=lambda item: item.position)
            previous_content = self._structure.get_chapter_content(
                GetChapterContentQuery(previous.chapter_id)
            )
            if previous_content.current_revision_id != previous.current_revision_id:
                raise AIContextChanged
            result.add(
                "previous_chapter",
                f"{previous.title}\n{previous.summary}",
                3_000,
                references=((previous.chapter_id, previous.current_revision_id),),
            )
            result.add(
                "previous_chapter",
                previous_content.content,
                PREVIOUS_CONTENT_LIMIT,
                tail=True,
                references=((previous.chapter_id, previous_content.current_revision_id),),
            )
        else:
            result.add("previous_chapter", None, PREVIOUS_CONTENT_LIMIT)
        page = self._characters.list_characters_for_project(
            ListCharactersForProjectQuery(chapter.project_id, limit=100)
        )
        # Existing list order is stable created_at/id descending; never fetch profiles/history.
        result.add(
            "characters",
            "\n".join(f"{item.name}: {item.role}" for item in page.items) if page.items else None,
            CHARACTER_CONTEXT_LIMIT,
            references=tuple((item.character_id, item.current_revision_id) for item in page.items),
        )
        result.truncated |= page.has_more
        project = self._projects.get_project(GetProjectQuery(chapter.project_id))
        result.add(
            "project",
            f"{project.title}\n{project.description}" if project else None,
            3_000,
            references=((project.project_id, project.current_revision_id),) if project else (),
        )
        return result.finish(scene_target)
