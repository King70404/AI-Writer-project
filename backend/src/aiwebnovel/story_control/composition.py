"""Own the story control storage adapter; importing this factory never registers ORM models."""

from collections.abc import Callable

from sqlalchemy.orm import Session

from aiwebnovel.ai_writing.application.models import ContextSource, SceneTarget
from aiwebnovel.ai_writing.application.selection import PlanReader
from aiwebnovel.ai_writing.application.workflow_models import ModelSnapshot, WorkflowProvider
from aiwebnovel.character.application.services import CharacterQueryService
from aiwebnovel.novel_structure.application.services import NovelStructureQueryService
from aiwebnovel.project.application.services import ProjectQueryService
from aiwebnovel.story_control.service import StoryControlService
from aiwebnovel.story_memory.service import StoryMemoryService
from aiwebnovel.usage.budget_service import UsageBudgetService


def compose_story_control(
    sessions: Callable[[], Session],
    projects: ProjectQueryService,
    structure: NovelStructureQueryService,
    characters: CharacterQueryService,
    memory: StoryMemoryService,
    *,
    provider: WorkflowProvider | None = None,
    model_reader: Callable[[str | None], ModelSnapshot] | None = None,
    budgets: UsageBudgetService | None = None,
    plan_reader: PlanReader | None = None,
    scene_goal_reader: (
        Callable[[str, str, str | None], tuple[ContextSource, SceneTarget]] | None
    ) = None,
) -> StoryControlService:
    from aiwebnovel.story_control.persistence import SqlAlchemyStoryControlRepository
    from aiwebnovel.story_control.record_index import RecordIndexService
    from aiwebnovel.story_control.record_index_persistence import SqlAlchemyRecordIndexStore

    repository = SqlAlchemyStoryControlRepository(sessions, projects)
    service = StoryControlService(repository, structure, characters, memory)
    # P1-08: the derived record index follows every fact and plan write in its transaction.
    index_store = SqlAlchemyRecordIndexStore(sessions, projects)
    repository.after_write = index_store.after_write
    memory.observe_writes(index_store.after_write)  # type: ignore[arg-type]
    service.record_index = RecordIndexService(index_store, service._places)
    from aiwebnovel.story_control.knowledge import KnowledgeService
    from aiwebnovel.story_control.knowledge_persistence import SqlAlchemyKnowledgeRepository

    service.knowledge_service = KnowledgeService(
        SqlAlchemyKnowledgeRepository(sessions, projects), service
    )
    from aiwebnovel.story_control.character_situation import CharacterSituationService
    from aiwebnovel.story_control.character_traits_persistence import (
        SqlAlchemyCharacterTraitsRepository,
    )

    service.situation_service = CharacterSituationService(
        SqlAlchemyCharacterTraitsRepository(sessions, projects), service
    )
    from aiwebnovel.story_control.retrieval_persistence import SqlAlchemyStoryEntityRepository
    from aiwebnovel.story_control.selection import MaterialSelectionService

    service.material_service = MaterialSelectionService(
        SqlAlchemyStoryEntityRepository(sessions, projects),
        service,
        plan_reader,
        scene_goal_reader,
    )
    from aiwebnovel.story_control.agenda_persistence import SqlAlchemyStoryAgendaRepository
    from aiwebnovel.story_control.book_plan import BookPlanService

    # P1-06 supporting character agendas, the whole-book board, impact and dormancy.
    service.book_plan_service = BookPlanService(
        SqlAlchemyStoryAgendaRepository(sessions, projects), service, service.knowledge_service
    )
    if provider is not None and model_reader is not None and budgets is not None:
        from aiwebnovel.story_control.proposal_persistence import SqlAlchemyPlanProposalStore
        from aiwebnovel.story_control.proposals import PlanProposalService

        store = SqlAlchemyPlanProposalStore(sessions, projects)
        store.recover_interrupted()
        service.proposal_service = PlanProposalService(
            store, service, provider, model_reader, budgets
        )
        from aiwebnovel.story_control.foreshadow import ForeshadowExtractionService
        from aiwebnovel.story_control.foreshadow_persistence import SqlAlchemyForeshadowStore

        extractions = SqlAlchemyForeshadowStore(sessions, projects)
        extractions.recover_interrupted()
        service.foreshadow_service = ForeshadowExtractionService(
            extractions, service, provider, model_reader, budgets
        )
        from aiwebnovel.story_control.timeline_extraction import TimelineExtractionService
        from aiwebnovel.story_control.timeline_extraction_persistence import (
            SqlAlchemyTimelineStore,
        )

        timelines = SqlAlchemyTimelineStore(sessions, projects)
        timelines.recover_interrupted()
        service.timeline_service = TimelineExtractionService(
            timelines, service, provider, model_reader, budgets
        )
        from aiwebnovel.story_control.blueprint import BlueprintService
        from aiwebnovel.story_control.blueprint_persistence import SqlAlchemyBlueprintStore

        blueprints = SqlAlchemyBlueprintStore(sessions, projects)
        blueprints.recover_interrupted()
        # P1-06 whole-book blueprint candidates; adoption writes only what the author picks.
        service.blueprint_service = BlueprintService(
            blueprints, service, provider, model_reader, budgets, service.situation_service
        )
    return service
