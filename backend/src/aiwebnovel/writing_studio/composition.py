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
    studio.method_service = MethodService(
        method_store, structure, planning, studio, provider, model_reader, budgets
    )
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
    return studio, planning
