"""Bind providers and persistent workflows at the composition boundary."""

from collections.abc import Callable

from sqlalchemy import Engine, inspect
from sqlalchemy.orm import Session

from aiwebnovel.ai_writing.application.context import ChapterWritingContextBuilder
from aiwebnovel.ai_writing.application.models import ContextSource, GeneratedText, GenerationMessage
from aiwebnovel.ai_writing.application.selection import PlanBrief, PlannedSceneBrief
from aiwebnovel.ai_writing.application.services import AIWritingService
from aiwebnovel.ai_writing.application.workflow import AIWorkflowService
from aiwebnovel.ai_writing.application.workflow_models import ModelSnapshot
from aiwebnovel.ai_writing.errors import AIProviderNotConfigured, AIWorkflowSchemaRequired
from aiwebnovel.ai_writing.runtime import WorkflowRuntimeLock
from aiwebnovel.chapter_planning.service import ChapterPlanningService
from aiwebnovel.character.application.services import CharacterQueryService
from aiwebnovel.core.config import Settings
from aiwebnovel.db.engine import database_file_path
from aiwebnovel.model_gateway.errors import ModelProfileNotFound
from aiwebnovel.model_gateway.service import ModelGatewayService
from aiwebnovel.novel_structure.application.services import NovelStructureQueryService
from aiwebnovel.project.application.services import ProjectQueryService
from aiwebnovel.storage.paths import StoragePaths
from aiwebnovel.story_bible.application.services import StoryBibleQueryService
from aiwebnovel.story_control.composition import compose_story_control
from aiwebnovel.story_control.service import StoryControlService
from aiwebnovel.story_memory.composition import compose_story_memory
from aiwebnovel.story_memory.service import StoryMemoryService
from aiwebnovel.usage.budget_service import UsageBudgetService
from aiwebnovel.usage.composition import compose_usage_ledger
from aiwebnovel.usage.models import UsageLedgerUnavailable
from aiwebnovel.usage.service import UsageLedgerService
from aiwebnovel.workbench.composition import compose_workbench
from aiwebnovel.workbench.service import WorkbenchService
from aiwebnovel.writing_studio.application.service import WritingStudioService
from aiwebnovel.writing_studio.composition import compose_writing_studio


class UnmeteredSendRefused:
    """Stands in until the usage ledger is ready: legacy endpoints never send unmetered."""

    def generate(self, messages: tuple[GenerationMessage, ...]) -> GeneratedText:
        raise UsageLedgerUnavailable


class MeteredWorkflowProvider:
    """Routes legacy continue/rewrite through the workflow's metered, budgeted gateway."""

    def __init__(self, workflow: AIWorkflowService) -> None:
        self._workflow = workflow

    def generate(self, messages: tuple[GenerationMessage, ...]) -> GeneratedText:
        try:
            return self._workflow.send_text(messages)
        except ModelProfileNotFound:
            # Keep the legacy contract: no default model means "not configured".
            raise AIProviderNotConfigured from None


def compose_ai_writing(
    settings: Settings,
    structure: NovelStructureQueryService,
    projects: ProjectQueryService,
    story_bibles: StoryBibleQueryService,
    characters: CharacterQueryService,
    workflow: AIWorkflowService | None = None,
    planning: ChapterPlanningService | None = None,
) -> AIWritingService:
    del settings  # The model endpoint comes from the gateway profile, not raw settings.
    return AIWritingService(
        ChapterWritingContextBuilder(
            structure,
            projects,
            story_bibles,
            characters,
            planning.context_sources if planning is not None else None,
        ),
        UnmeteredSendRefused() if workflow is None else MeteredWorkflowProvider(workflow),
    )


def compose_ai_workflow(
    settings: Settings,
    storage_paths: StoragePaths,
    engine: Engine,
    session_factory: Callable[[], Session],
    structure: NovelStructureQueryService,
    projects: ProjectQueryService,
    story_bibles: StoryBibleQueryService,
    characters: CharacterQueryService,
) -> (
    tuple[
        AIWorkflowService,
        ModelGatewayService,
        WorkflowRuntimeLock,
        WritingStudioService,
        ChapterPlanningService,
        StoryMemoryService,
        WorkbenchService,
        UsageLedgerService,
        UsageBudgetService,
        StoryControlService,
    ]
    | None
):
    # Runtime composition must not create or migrate an empty database. The launcher
    # initializes its schema explicitly; readiness owns the first connection otherwise.
    database_path = database_file_path(engine.url)
    if database_path is None or not database_path.is_file():
        return None
    inspector = inspect(engine)
    if not {
        "ai_workflow_runs",
        "ai_workflow_candidates",
        "writing_references",
        "writing_rule_versions",
        "chapter_plan_revisions",
        "story_memory_revisions",
        "chapter_editorial_revisions",
        "model_usage_attempts",
        "ai_candidate_edits",
        "model_budget_reservations",
        "story_control_revisions",
        "method_trials",
        "method_annotations",
        "method_templates",
        "plan_proposals",
        "foreshadow_proposals",
        "chapter_drafts",
        "semantic_index_entries",
        "semantic_index_settings",
        "timeline_proposals",
        "story_knowledge_revisions",
        "character_trait_revisions",
        "story_entity_revisions",
        "story_simulations",
        "story_agenda_revisions",
        "book_blueprints",
        "story_closures",
        "story_summary_revisions",
        "story_impact_reviews",
        "story_record_index",
        "story_record_sources",
        "story_index_states",
        "review_targets",
        "team_tasks",
        "team_role_attempts",
        "team_reviews",
        "reference_works",
        "reference_material_chunks",
        "reference_segments",
        "reference_studies",
        "reference_findings",
    } <= set(inspector.get_table_names()):
        raise AIWorkflowSchemaRequired
    # Revision 0026 has all the same tables but cannot persist short or long rewrites.
    if not any(
        item["name"] == "ck_ai_candidates_size" and "BETWEEN 1 AND 3000" in item["sqltext"]
        for item in inspector.get_check_constraints("ai_workflow_candidates")
    ):
        raise AIWorkflowSchemaRequired
    # Revisions 0040/0041 have the same tables but cannot keep chief editor or arc review
    # records (0040) or P2-06 revision, recheck and re-ruling records (0041).
    if not any(
        item["name"] == "ck_team_review_kind" and "revision_rerule" in item["sqltext"]
        for item in inspector.get_check_constraints("team_reviews")
    ):
        raise AIWorkflowSchemaRequired
    # Revision 0029 (P1-03) records the basis of scene completion.
    if "basis" not in {
        column["name"] for column in inspector.get_columns("writing_job_scene_marks")
    }:
        raise AIWorkflowSchemaRequired
    from aiwebnovel.ai_writing.persistence.repository import SqlAlchemyWorkflowRepository

    runtime = WorkflowRuntimeLock(storage_paths.runtime_locks)
    if not runtime.acquire():
        return None
    try:
        gateway = ModelGatewayService(
            storage_paths.root,
            default_base_url=settings.ai_base_url,
            default_model=settings.ai_model,
        )
        usage, budgets = compose_usage_ledger(session_factory, projects, gateway.get_profile)
        assert budgets is not None
        usage.recover_interrupted()
        # P3-01: original-writing requests are checked against the reference library
        # after final serialization and before budget, ledger or network.
        request_guards: list[Callable[[tuple[GenerationMessage, ...]], None]] = []

        def generate(
            profile_id: str | None,
            messages: tuple[GenerationMessage, ...],
            max_output: int,
            model_snapshot: ModelSnapshot | None,
        ) -> GeneratedText:
            # Character and provider-token budgets are distinct, both bounded.
            expected = (
                None
                if model_snapshot is None
                else (
                    model_snapshot.kind,
                    model_snapshot.base_url,
                    model_snapshot.model,
                    model_snapshot.max_output_tokens,
                )
            )
            for guard in request_guards:
                guard(messages)
            # Every request that leaves the process is recorded under the caller's
            # explicit attribution; local pre-send failures write no ledger row.
            return usage.metered(
                messages,
                lambda before_send: gateway.generate(
                    profile_id or "default-local",
                    messages,
                    expected_configuration=expected,
                    before_send=before_send,
                ),
            )

        def read_model(profile_id: str | None) -> ModelSnapshot:
            profile = gateway.get_profile(profile_id or "default-local")
            return ModelSnapshot(
                profile.id,
                profile.name,
                profile.kind,
                profile.base_url,
                profile.model,
                profile.max_output_tokens,
            )

        studio, planning = compose_writing_studio(
            session_factory,
            structure,
            projects,
            characters,
            story_bibles,
            generate,
            read_model,
            budgets,
        )
        from aiwebnovel.writing_studio.application.library_service import (
            ReferenceLibraryService,
        )

        if isinstance(studio.library_service, ReferenceLibraryService):
            request_guards.append(studio.library_service.guard)

        def generation_sources(chapter_id: str) -> tuple[ContextSource, ...]:
            from sqlalchemy import select

            from aiwebnovel.ai_writing.persistence.chapter_drafts import ChapterDraftRecord
            from aiwebnovel.novel_structure.identifiers import ChapterId

            with session_factory() as session:
                contexts = session.scalars(
                    select(ChapterDraftRecord.payload["context"]).where(
                        ChapterDraftRecord.chapter_id == ChapterId.parse(chapter_id)
                    )
                )
                draft_refs = tuple(
                    (key, rev)
                    for ctx in contexts
                    for kind, key, rev in ctx.get("dependencies") or ()
                    if kind == "story_memory"
                )
            return (
                ContextSource("story_memory", draft_refs, "", "整章候选稿", None, False),
                *(
                    source
                    for run in service.list(chapter_id)
                    for source in run.context.manifest.sources
                    if source.source == "story_memory" and source.omitted_reason is None
                ),
            )

        memory = compose_story_memory(
            session_factory,
            projects,
            structure,
            generate,
            read_model,
            generation_sources,
            lambda chapter_id: control.selection_policy(chapter_id),
            planning.scene_goal,
        )
        from aiwebnovel.semantic_index.composition import compose_semantic_index
        from aiwebnovel.semantic_index.models import EmbeddingModel

        def read_embedding_model(profile_id: str) -> EmbeddingModel | None:
            try:
                profile = gateway.get_profile(profile_id)
            except ModelProfileNotFound:
                return None
            return EmbeddingModel(
                profile.id,
                profile.name,
                profile.kind,
                profile.base_url,
                profile.model,
                profile.purpose,
            )

        def embed(
            profile_id: str, texts: tuple[str, ...], expected: tuple[str, str, str]
        ) -> tuple[tuple[float, ...], ...]:
            # Only an explicitly confirmed build reaches here; each request is metered
            # under ``semantic_index`` and checked against the budget before it leaves.
            return usage.metered_embedding(
                texts,
                lambda before_send: gateway.embed(
                    profile_id, texts, expected_configuration=expected, before_send=before_send
                ),
            ).vectors

        compose_semantic_index(
            session_factory,
            projects,
            memory,
            structure,
            read_embedding_model,
            embed,
            budgets.estimate_embedding,
        )

        def plan_brief(chapter_id: str) -> PlanBrief | None:
            plan = planning.get(chapter_id)
            if plan is None:
                return None
            from aiwebnovel.chapter_planning.models import ChapterPlanDocument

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
            return PlanBrief(
                plan.revision_id,
                document.prompt_document(),
                tuple(
                    PlannedSceneBrief(
                        scene.id,
                        scene.title,
                        tuple(scene.character_ids),
                        "" if scene.goal is None else scene.goal.open_questions,
                    )
                    for scene in plan.scenes
                ),
            )

        control = compose_story_control(
            session_factory,
            projects,
            structure,
            characters,
            memory,
            provider=generate,
            model_reader=read_model,
            budgets=budgets,
            plan_reader=plan_brief,
            scene_goal_reader=planning.scene_goal,
        )
        material = control.material_service
        assert material is not None
        from aiwebnovel.story_control.simulation import SimulationService
        from aiwebnovel.story_control.simulation_persistence import SqlAlchemySimulationStore

        simulations = SqlAlchemySimulationStore(session_factory, projects)
        simulations.recover_interrupted()
        # P1-05: per-character material from the same selection, adoption into scene goals.
        control.simulation_service = SimulationService(
            simulations, control, material, planning, generate, read_model, budgets
        )
        from aiwebnovel.story_control.closure import ClosureService
        from aiwebnovel.story_control.closure_impact import ImpactService
        from aiwebnovel.story_control.closure_persistence import (
            SqlAlchemyClosureStore,
            SqlAlchemyImpactReviewRepository,
            SqlAlchemySummaryRepository,
        )
        from aiwebnovel.story_control.closure_sources import frozen_request_reader, scene_reader

        closures = SqlAlchemyClosureStore(session_factory, projects)
        closures.recover_interrupted()
        # P1-07: closure extraction and layered summaries (candidates until adopted) and the
        # impact review over frozen runs, drafts, reviews, handoffs, summaries and records.
        control.closure_service = ClosureService(
            closures,
            SqlAlchemySummaryRepository(session_factory, projects),
            control,
            generate,
            read_model,
            budgets,
            scene_reader(session_factory),
        )
        control.impact_service = ImpactService(
            control,
            control.closure_service,
            frozen_request_reader(session_factory),
            SqlAlchemyImpactReviewRepository(session_factory, projects),
        )
        # P1-04: every recall (preview, workspace, review) and every prepared request uses
        # the same request focus, material selection and pre-send version check.
        memory.focus_reader = material.focus
        memory.material_reader = material.select
        memory.material_verifier = material.verify

        def extra_sources(chapter_id: str) -> tuple[ContextSource, ...]:
            # Author plans are labelled guidance; confirmed facts arrive through the
            # P1-04 selection (same recall policy, plus the request focus).
            return planning.context_sources(chapter_id) + control.guide_sources(chapter_id)

        workflows = SqlAlchemyWorkflowRepository(session_factory)
        if studio.author_edit_recorder is not None:
            workflows.adoption_listeners.append(studio.author_edit_recorder)
        service = AIWorkflowService(
            workflows,
            ChapterWritingContextBuilder(
                structure,
                projects,
                story_bibles,
                characters,
                extra_sources,
                planning.scene_goal,
                material.select,
            ),
            structure,
            generate,
            read_model,
            budgets.estimate,
        )
        service.selection_verifier = material.verify
        service.recover_interrupted()
        from aiwebnovel.ai_writing.chapter_draft import ChapterDraftService
        from aiwebnovel.ai_writing.persistence.chapter_drafts import SqlAlchemyChapterDraftStore

        drafts = SqlAlchemyChapterDraftStore(session_factory)
        drafts.recover_interrupted()
        # P3-05: adopted edits are recorded in the same adoption transaction.
        if studio.author_edit_recorder is not None:
            drafts.adoption_listeners.append(studio.author_edit_recorder)
        # Chapter drafts share the frozen writing context but always send through the
        # metered gateway under their own ``chapter_draft`` usage operation.
        chapter_drafts = ChapterDraftService(
            drafts,
            ChapterWritingContextBuilder(
                structure,
                projects,
                story_bibles,
                characters,
                extra_sources,
                planning.scene_goal,
                material.select,
            ),
            structure,
            generate,
            read_model,
            budgets.estimate,
        )
        chapter_drafts.selection_verifier = material.verify
        service.chapter_drafts = chapter_drafts
        from aiwebnovel.novel_structure.application.queries import GetChapterContentQuery
        from aiwebnovel.team_review.target_persistence import SqlAlchemyReviewTargetRepository
        from aiwebnovel.team_review.target_service import ReviewTargetService
        from aiwebnovel.team_review.target_sources import dependency_checker, handoff_reader

        # P2-01: one frozen review target per reviewed draft, read through the owning
        # services (runs, chapter drafts) and a read-only handoff adapter; no model calls.
        targets = ReviewTargetService(
            SqlAlchemyReviewTargetRepository(session_factory, projects),
            lambda chapter_id: structure.get_chapter_content(GetChapterContentQuery(chapter_id)),
            service.get,
            service.list,
            drafts.get,
            drafts.list_recent,
            handoff_reader(session_factory),
            dependency_checker(session_factory),
        )
        memory.review_targets = targets
        memory.target_reader = targets.get
        from aiwebnovel.team_review.arc_sources import arc_reader
        from aiwebnovel.team_review.chief_editor_service import (
            ChiefEditorRole,
            ChiefEditorService,
        )
        from aiwebnovel.team_review.consistency_role import ConsistencyReviewRole
        from aiwebnovel.team_review.reviewer_models import ARC_KINDS, REVIEWER_KINDS
        from aiwebnovel.team_review.reviewer_persistence import SqlAlchemyTeamReviewStore
        from aiwebnovel.team_review.reviewer_service import ReviewerRole, TeamReviewerService
        from aiwebnovel.team_review.roles import RoleRegistry
        from aiwebnovel.team_review.team_persistence import SqlAlchemyTeamTaskStore
        from aiwebnovel.team_review.team_service import TeamTaskService

        # P2-02: team tasks coordinate registered roles; each role sends its own single
        # request through the metered gateway. The existing consistency review is the
        # first registered role; P2-03..06 register theirs on the same registry.
        roles = RoleRegistry()
        roles.register(ConsistencyReviewRole(memory))
        from aiwebnovel.team_review.drafter_role import DrafterRole

        # P2-03: the drafter writes by action through the same chapter draft service; its
        # drafts were reconciled above (``drafts.recover_interrupted``) before team recovery.
        roles.register(DrafterRole(chapter_drafts, targets))
        # P2-04: three independent reviewers, each with its own material share, record,
        # usage operation and single request; none reads another reviewer's opinion.
        review_store = SqlAlchemyTeamReviewStore(session_factory, projects)
        reviewers = TeamReviewerService(
            review_store,
            targets.get,
            material.select,
            material.verify,
            read_model,
            generate,
            arc_reader(structure, control),
        )
        transfer = getattr(studio, "transfer_service", None)
        if transfer is not None:
            # P3-03: review and plot-planning requests carry the author's latest
            # application of transferable methods for that layer (abstract fields only).
            reviewers.method_reader = transfer.current
            if control.proposal_service is not None:
                control.proposal_service.method_reader = transfer.current
        for kind in REVIEWER_KINDS:
            roles.register(ReviewerRole(kind, reviewers))
        # P2-05: chapter/volume reviews on author request (single checks) and the chief
        # editor, who reads only its dependencies' records in the same store.
        for arc_kind in ARC_KINDS:
            roles.register(ReviewerRole(arc_kind, reviewers))
        chief = ChiefEditorService(review_store, targets.get, read_model, generate)
        roles.register(ChiefEditorRole(chief))
        from aiwebnovel.team_review.revision_models import REVISION_KINDS
        from aiwebnovel.team_review.revision_service import RevisionRole, RevisionService

        # P2-06: revision rounds (revise, recheck, re-rule) share the same store; a revised
        # version is frozen as a review target through the target service (no model call).
        revisions = RevisionService(
            review_store, targets.get, read_model, generate, targets.freeze_revision
        )
        for revision_kind in REVISION_KINDS:
            roles.register(RevisionRole(revision_kind, revisions))
        # Requests left in flight are marked interrupted before the coordinator reconciles.
        reviewers.recover()
        team = TeamTaskService(
            SqlAlchemyTeamTaskStore(session_factory, projects),
            roles,
            lambda chapter_id: structure.get_chapter_content(GetChapterContentQuery(chapter_id)),
            targets.get,
            read_model,
            budgets,
        )
        team.recover_interrupted()
        memory.team_tasks = team
        memory.team_reviews = reviewers
        memory.chief_editor = chief
        from aiwebnovel.team_review.revision_cycle import RevisionCycleService

        memory.revision_cycle = RevisionCycleService(team, revisions, targets.get)
        return (
            service,
            gateway,
            runtime,
            studio,
            planning,
            memory,
            compose_workbench(session_factory, projects),
            usage,
            budgets,
            control,
        )
    except BaseException:
        runtime.close()
        raise
