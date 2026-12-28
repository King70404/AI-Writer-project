"""P3-06 readers for personal experience, wired at composition (no model, read-only)."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from aiwebnovel.chapter_planning.service import ChapterPlanningService
from aiwebnovel.character.application.queries import ListCharactersForProjectQuery
from aiwebnovel.character.application.services import CharacterQueryService
from aiwebnovel.domain.errors import DomainError
from aiwebnovel.novel_structure.application.queries import (
    GetChapterContentQuery,
    GetChapterQuery,
    ListProjectChaptersQuery,
)
from aiwebnovel.novel_structure.application.services import NovelStructureQueryService
from aiwebnovel.writing_studio.application.homogeneity import ChapterText
from aiwebnovel.writing_studio.application.models import WritingNotFound

Payload = dict[str, Any]


class AuthorEditReader(Protocol):
    def list_decisions(self, project_id: str) -> list[Payload]: ...

    def list_records(self, project_id: str) -> list[Payload]: ...


class MethodReader(Protocol):
    def get(self, project_id: str, method_id: str) -> Payload: ...


class _Sources:
    def __init__(self, author_edits: AuthorEditReader, methods: MethodReader) -> None:
        self._author_edits = author_edits
        self._methods = methods

    def author_preference(self, project_id: str, decision_id: str) -> Payload:
        for item in self._author_edits.list_decisions(project_id):
            if item["id"] == decision_id:
                return item
        raise WritingNotFound

    def evidence_texts(self, project_id: str, record_ids: Sequence[str]) -> list[str]:
        wanted = set(record_ids)
        texts: list[str] = []
        for row in self._author_edits.list_records(project_id):
            if row["id"] not in wanted:
                continue
            for hunk in row["evidence"].get("hunks") or ():
                texts.extend(
                    str(hunk.get(key) or "")
                    for key in ("before", "after", "context_before", "context_after")
                )
        return [text for text in texts if text]

    def method(self, project_id: str, method_id: str) -> Payload:
        try:
            return self._methods.get(project_id, method_id)
        except DomainError:
            raise WritingNotFound from None


@dataclass(frozen=True, slots=True)
class ExperienceReaders:
    sources: _Sources
    structure: NovelStructureQueryService
    characters: CharacterQueryService
    planning: ChapterPlanningService

    def chapter_project(self, chapter_id: str) -> str:
        try:
            return self.structure.get_chapter(GetChapterQuery(chapter_id)).project_id
        except DomainError:
            raise WritingNotFound from None

    def character_names(self, project_id: str) -> list[str]:
        names: list[str] = []
        after = None
        while True:
            page = self.characters.list_characters_for_project(
                ListCharactersForProjectQuery(project_id, limit=100, after=after)
            )
            names.extend(item.name for item in page.items)
            if not page.has_more or page.next_position is None:
                return names
            after = page.next_position

    def chapter_characters(self, project_id: str, chapter_id: str) -> frozenset[str]:
        """Characters named in the chapter plan or the chapter's current text."""
        text = self.structure.get_chapter_content(GetChapterContentQuery(chapter_id)).content
        plan = self.planning.get(chapter_id)
        if plan is not None:
            text += "\n" + plan.model_dump_json()
        return frozenset(name for name in self.character_names(project_id) if name in text)

    def book_texts(self, project_id: str) -> list[ChapterText]:
        chapters = self.structure.list_project_chapters(ListProjectChaptersQuery(project_id))
        return [
            ChapterText(
                chapter.chapter_id,
                chapter.title,
                index,
                self.structure.get_chapter_content(
                    GetChapterContentQuery(chapter.chapter_id)
                ).content,
            )
            for index, chapter in enumerate(chapters)
        ]


def experience_readers(
    author_edits: AuthorEditReader,
    methods: MethodReader,
    structure: NovelStructureQueryService,
    characters: CharacterQueryService,
    planning: ChapterPlanningService,
) -> ExperienceReaders:
    return ExperienceReaders(_Sources(author_edits, methods), structure, characters, planning)
