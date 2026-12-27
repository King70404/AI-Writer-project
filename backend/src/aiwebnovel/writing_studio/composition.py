"""Wire reference analysis and chapter plans to the existing model gateway."""

from collections.abc import Callable

from sqlalchemy.orm import Session

from aiwebnovel.ai_writing.application.models import ContextSource
from aiwebnovel.ai_writing.application.workflow_models import ModelSnapshot, WorkflowProvider
from aiwebnovel.chapter_planning.models import SelectedMethod
from aiwebnovel.chapter_planning.service import ChapterPlanningService
from aiwebnovel.character.application.services import CharacterQueryService
from aiwebnovel.novel_structure.application.services import NovelStructureQueryService
from aiwebnovel.project.application.services import ProjectQueryService
from aiwebnovel.story_bible.application.services import StoryBibleQueryService
from aiwebnovel.usage.budget_service import UsageBudgetService
from aiwebnovel.writing_studio.application.method_service import MethodService
from aiwebnovel.writing_studio.application.rule_selection import rule_sources
from aiwebnovel.writing_studio.application.service import WritingStudioService


def compose_writing_studio(
    session_factory: Callable[[], Session],
    structure: NovelStructureQueryService,
    projects: ProjectQueryService,
    characters: CharacterQueryService,
    story_bibles: StoryBibleQueryService,
    provider: WorkflowProvider,
    model_reader: Callable[[str | None], ModelSnapshot],
    budgets: UsageBudgetService,
) -> tuple[WritingStudioService, ChapterPlanningService]:
    # Persistence models are registered only during explicit runtime composition,
    # never as a side effect of importing the application or its routers.
    from aiwebnovel.chapter_planning.persistence import ChapterPlanningRepository
    from aiwebnovel.writing_studio.persistence.method_repository import MethodRepository
    from aiwebnovel.writing_studio.persistence.repository import SqlAlchemyWritingRepository

    studio = WritingStudioService(
        SqlAlchemyWritingRepository(session_factory, projects), provider, model_reader
    )
    studio.recover_interrupted()

    def snapshot_rules(
        project_id: str, revision_ids: tuple[str, ...], selected: tuple[SelectedMethod, ...] = ()
    ) -> tuple[ContextSource, ...]:
        return rule_sources(studio.get_rules(project_id, revision_ids), selected)

    planning = ChapterPlanningService(
        ChapterPlanningRepository(session_factory),
        structure,
        characters,
        story_bibles,
        studio.get_rules,
        snapshot_rules,
    )
    method_store = MethodRepository(session_factory, projects)
    method_store.recover_interrupted()
    method_service = MethodService(
        method_store, structure, planning, studio, provider, model_reader, budgets
    )
    studio.method_service = method_service
    from aiwebnovel.writing_studio.application.library_service import ReferenceLibraryService
    from aiwebnovel.writing_studio.persistence.library_repository import (
        SqlAlchemyReferenceLibraryRepository,
    )

    library_store = SqlAlchemyReferenceLibraryRepository(session_factory, projects)
    library = ReferenceLibraryService(
        library_store,
        provider,
        model_reader,
        budgets,
    )
    library.recover_interrupted()
    studio.library_service = library
    from aiwebnovel.writing_studio.application.mechanism_service import (
        ReferenceMechanismService,
    )
    from aiwebnovel.writing_studio.persistence.mechanism_repository import (
        SqlAlchemyMechanismRepository,
    )

    mechanisms = ReferenceMechanismService(
        SqlAlchemyMechanismRepository(session_factory, projects),
        library_store,
        provider,
        model_reader,
        budgets,
    )
    mechanisms.recover_interrupted()
    studio.mechanism_service = mechanisms
    from aiwebnovel.novel_structure.application.queries import GetChapterQuery
    from aiwebnovel.writing_studio.application.transfer_service import (
        TransferableMethodService,
    )
    from aiwebnovel.writing_studio.persistence.transfer_repository import (
        SqlAlchemyTransferRepository,
    )

    transfer_store = SqlAlchemyTransferRepository(session_factory, projects)
    transfer = TransferableMethodService(
        transfer_store,
        library.guard,
        lambda chapter_id: structure.get_chapter(GetChapterQuery(chapter_id)).project_id,
    )
    studio.transfer_service = transfer
    # P3-04: validate confirmed transferable methods with the existing method trials.
    method_service.attach_transfer(transfer_store, library.guard)
    # Drafting requests built from the chapter plan carry the chapter's latest drafting
    # application (abstract fields only) as one more ``writing_rules`` source.
    planning.method_source = transfer.method_source
    from aiwebnovel.writing_studio.application.author_edit_service import AuthorEditService
    from aiwebnovel.writing_studio.persistence.author_edit_repository import (
        AuthorEditRepository,
    )

    author_edits = AuthorEditRepository(session_factory, projects)
    studio.author_edit_service = AuthorEditService(author_edits)
    studio.author_edit_recorder = author_edits.record_adoption
    from aiwebnovel.writing_studio.application.experience_service import (
        PersonalExperienceService,
    )
    from aiwebnovel.writing_studio.experience_sources import experience_readers
    from aiwebnovel.writing_studio.persistence.experience_repository import (
        ExperienceRepository,
    )

    readers = experience_readers(author_edits, transfer_store, structure, characters, planning)
    experiences = PersonalExperienceService(
        ExperienceRepository(session_factory, projects),
        readers.sources,
        library.guard,
        readers.chapter_characters,
        readers.chapter_project,
        readers.book_texts,
        readers.character_names,
    )
    studio.experience_service = experiences
    # P3-06: chapter-plan based requests carry the applicable scoped experience and
    # record which versions they used (after facts, plan and methods).
    planning.experience_source = experiences.experience_source
    return studio, planning
