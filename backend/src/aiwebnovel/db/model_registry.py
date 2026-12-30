"""Deterministic registration of authorized SQLAlchemy business models."""

from sqlalchemy import MetaData

from aiwebnovel.db.base import Base

PROJECT_TABLE_NAMES = frozenset({"projects", "project_revisions", "project_heads"})
STORY_BIBLE_TABLE_NAMES = frozenset(
    {
        "story_bibles",
        "story_bible_revisions",
        "story_bible_heads",
    }
)
CHARACTER_TABLE_NAMES = frozenset(
    {
        "characters",
        "character_revisions",
        "character_heads",
    }
)
NOVEL_STRUCTURE_TABLE_NAMES = frozenset(
    {
        "outlines",
        "outline_revisions",
        "outline_heads",
        "volumes",
        "volume_revisions",
        "volume_heads",
        "chapters",
        "chapter_revisions",
        "chapter_heads",
    }
)
AI_WORKFLOW_TABLE_NAMES = frozenset({"ai_workflow_runs", "ai_workflow_candidates"})
WRITING_STUDIO_TABLE_NAMES = frozenset(
    {"writing_references", "writing_rule_versions", "chapter_plan_revisions"}
)
STORY_MEMORY_TABLE_NAMES = frozenset({"story_memory_revisions"})
WORKBENCH_TABLE_NAMES = frozenset({"chapter_editorial_revisions"})
USAGE_TABLE_NAMES = frozenset({"model_usage_attempts"})
CANDIDATE_BUDGET_TABLE_NAMES = frozenset(
    {
        "ai_candidate_edits",
        "ai_candidate_edit_adoptions",
        "model_price_revisions",
        "project_budget_revisions",
        "model_budget_reservations",
    }
)
WRITING_JOB_TABLE_NAMES = frozenset({"writing_jobs"})
WRITING_JOB_BUDGET_TABLE_NAMES = frozenset({"writing_job_budgets", "writing_job_runs"})
WRITING_JOB_SCENE_TABLE_NAMES = frozenset({"writing_job_scene_marks"})
PLAN_PROPOSAL_TABLE_NAMES = frozenset({"plan_proposals"})
FORESHADOW_PROPOSAL_TABLE_NAMES = frozenset({"foreshadow_proposals"})
CHAPTER_DRAFT_TABLE_NAMES = frozenset({"chapter_drafts"})
SEMANTIC_INDEX_TABLE_NAMES = frozenset({"semantic_index_entries", "semantic_index_settings"})
TIMELINE_PROPOSAL_TABLE_NAMES = frozenset({"timeline_proposals"})
STORY_KNOWLEDGE_TABLE_NAMES = frozenset({"story_knowledge_revisions"})
CHARACTER_TRAIT_TABLE_NAMES = frozenset({"character_trait_revisions"})
STORY_ENTITY_TABLE_NAMES = frozenset({"story_entity_revisions"})
STORY_SIMULATION_TABLE_NAMES = frozenset({"story_simulations"})
BOOK_PLAN_TABLE_NAMES = frozenset({"story_agenda_revisions", "book_blueprints"})
CLOSURE_REVIEW_TABLE_NAMES = frozenset(
    {"story_closures", "story_summary_revisions", "story_impact_reviews"}
)
STORY_RECORD_INDEX_TABLE_NAMES = frozenset(
    {"story_record_index", "story_record_sources", "story_index_states"}
)
REVIEW_TARGET_TABLE_NAMES = frozenset({"review_targets"})
TEAM_TASK_TABLE_NAMES = frozenset({"team_tasks", "team_role_attempts"})
TEAM_REVIEW_TABLE_NAMES = frozenset({"team_reviews"})
WRITING_METHOD_TABLE_NAMES = frozenset(
    {"writing_methods", "writing_method_versions", "writing_method_applications"}
)
REFERENCE_MECHANISM_TABLE_NAMES = frozenset(
    {
        "reference_mechanism_analyses",
        "reference_mechanism_links",
        "reference_mechanism_conclusions",
    }
)
REFERENCE_LIBRARY_TABLE_NAMES = frozenset(
    {
        "reference_works",
        "reference_material_chunks",
        "reference_segments",
        "reference_studies",
        "reference_findings",
    }
)
AUTHOR_EDIT_TABLE_NAMES = frozenset({"author_edit_records", "author_edit_preferences"})
PERSONAL_EXPERIENCE_TABLE_NAMES = frozenset(
    {
        "personal_experiences",
        "personal_experience_versions",
        "personal_experience_uses",
        "personal_experience_profiles",
    }
)
HANDOFF_TABLE_NAMES = frozenset({"handoff_snapshots", "external_candidates"})
IMPORT_TABLE_NAMES = frozenset({"import_previews", "import_receipts"})
STORY_CONTROL_TABLE_NAMES = frozenset({"story_control_revisions"})
METHOD_VALIDATION_TABLE_NAMES = frozenset(
    {"method_trials", "method_annotations", "method_templates"}
)
BUSINESS_TABLE_NAMES = (
    PROJECT_TABLE_NAMES
    | STORY_BIBLE_TABLE_NAMES
    | CHARACTER_TABLE_NAMES
    | NOVEL_STRUCTURE_TABLE_NAMES
    | AI_WORKFLOW_TABLE_NAMES
    | WRITING_STUDIO_TABLE_NAMES
    | STORY_MEMORY_TABLE_NAMES
    | WORKBENCH_TABLE_NAMES
    | USAGE_TABLE_NAMES
    | CANDIDATE_BUDGET_TABLE_NAMES
    | STORY_CONTROL_TABLE_NAMES
    | IMPORT_TABLE_NAMES
    | HANDOFF_TABLE_NAMES
    | WRITING_JOB_TABLE_NAMES
    | WRITING_JOB_BUDGET_TABLE_NAMES
    | METHOD_VALIDATION_TABLE_NAMES
    | WRITING_JOB_SCENE_TABLE_NAMES
    | PLAN_PROPOSAL_TABLE_NAMES
    | FORESHADOW_PROPOSAL_TABLE_NAMES
    | CHAPTER_DRAFT_TABLE_NAMES
    | SEMANTIC_INDEX_TABLE_NAMES
    | TIMELINE_PROPOSAL_TABLE_NAMES
    | STORY_KNOWLEDGE_TABLE_NAMES
    | CHARACTER_TRAIT_TABLE_NAMES
    | STORY_ENTITY_TABLE_NAMES
    | STORY_SIMULATION_TABLE_NAMES
    | BOOK_PLAN_TABLE_NAMES
    | CLOSURE_REVIEW_TABLE_NAMES
    | STORY_RECORD_INDEX_TABLE_NAMES
    | REVIEW_TARGET_TABLE_NAMES
    | TEAM_TASK_TABLE_NAMES
    | TEAM_REVIEW_TABLE_NAMES
    | REFERENCE_LIBRARY_TABLE_NAMES
    | REFERENCE_MECHANISM_TABLE_NAMES
    | WRITING_METHOD_TABLE_NAMES
    | AUTHOR_EDIT_TABLE_NAMES
    | PERSONAL_EXPERIENCE_TABLE_NAMES
)


def load_model_metadata() -> MetaData:
    """Load the explicit model set without connecting to or migrating a database."""
    from aiwebnovel.ai_writing.persistence.chapter_drafts import ChapterDraftRecord
    from aiwebnovel.ai_writing.persistence.models import (
        AICandidateEditAdoptionRecord,
        AICandidateEditRecord,
        AIWorkflowCandidateRecord,
        AIWorkflowRunRecord,
    )
    from aiwebnovel.chapter_planning.persistence import ChapterPlanRevisionRecord
    from aiwebnovel.character.persistence.models import (
        CharacterHeadRecord,
        CharacterRecord,
        CharacterRevisionRecord,
    )
    from aiwebnovel.handoff.persistence import ExternalCandidateRecord, HandoffRecord
    from aiwebnovel.imports.persistence import ImportPreviewRecord, ImportReceiptRecord
    from aiwebnovel.novel_structure.persistence.models import (
        ChapterHeadRecord,
        ChapterRecord,
        ChapterRevisionRecord,
        OutlineHeadRecord,
        OutlineRecord,
        OutlineRevisionRecord,
        VolumeHeadRecord,
        VolumeRecord,
        VolumeRevisionRecord,
    )
    from aiwebnovel.project.persistence.models import (
        ProjectHeadRecord,
        ProjectRecord,
        ProjectRevisionRecord,
    )
    from aiwebnovel.semantic_index.persistence import (
        SemanticIndexEntryRecord,
        SemanticIndexSettingsRecord,
    )
    from aiwebnovel.story_bible.persistence.models import (
        StoryBibleHeadRecord,
        StoryBibleRecord,
        StoryBibleRevisionRecord,
    )
    from aiwebnovel.story_control.agenda_persistence import StoryAgendaRevisionRecord
    from aiwebnovel.story_control.blueprint_persistence import BookBlueprintRecord
    from aiwebnovel.story_control.character_traits_persistence import (
        CharacterTraitRevisionRecord,
    )
    from aiwebnovel.story_control.closure_persistence import (
        StoryClosureRecord,
        StoryImpactReviewRecord,
        StorySummaryRevisionRecord,
    )
    from aiwebnovel.story_control.foreshadow_persistence import ForeshadowProposalRecord
    from aiwebnovel.story_control.knowledge_persistence import StoryKnowledgeRevisionRecord
    from aiwebnovel.story_control.persistence import StoryControlRevisionRecord
    from aiwebnovel.story_control.proposal_persistence import PlanProposalRecord
    from aiwebnovel.story_control.record_index_persistence import (
        StoryIndexStateRecord,
        StoryRecordIndexRecord,
        StoryRecordSourceRecord,
    )
    from aiwebnovel.story_control.retrieval_persistence import StoryEntityRevisionRecord
    from aiwebnovel.story_control.simulation_persistence import StorySimulationRecord
    from aiwebnovel.story_control.timeline_extraction_persistence import TimelineProposalRecord
    from aiwebnovel.story_memory.persistence import StoryMemoryRevisionRecord
    from aiwebnovel.team_review.reviewer_persistence import TeamReviewRecord
    from aiwebnovel.team_review.target_persistence import ReviewTargetRecord
    from aiwebnovel.team_review.team_persistence import (
        TeamRoleAttemptRecord,
        TeamTaskRecord,
    )
    from aiwebnovel.usage.budget_persistence import (
        ModelBudgetReservationRecord,
        ModelPriceRevisionRecord,
        ProjectBudgetRevisionRecord,
    )
    from aiwebnovel.usage.persistence import ModelUsageAttemptRecord
    from aiwebnovel.workbench.persistence import ChapterEditorialRevisionRecord
    from aiwebnovel.writing_jobs.persistence import (
        WritingJobBudgetRecord,
        WritingJobRecord,
        WritingJobRunRecord,
        WritingJobSceneMarkRecord,
    )
    from aiwebnovel.writing_studio.persistence.author_edit_models import (
        AuthorEditPreferenceRecord,
        AuthorEditRecord,
    )
    from aiwebnovel.writing_studio.persistence.experience_models import (
        PersonalExperienceProfileRecord,
        PersonalExperienceRecord,
        PersonalExperienceUseRecord,
        PersonalExperienceVersionRecord,
    )
    from aiwebnovel.writing_studio.persistence.library_models import (
        ReferenceFindingRecord,
        ReferenceMaterialChunkRecord,
        ReferenceSegmentRecord,
        ReferenceStudyRecord,
        ReferenceWorkRecord,
    )
    from aiwebnovel.writing_studio.persistence.mechanism_models import (
        ReferenceMechanismAnalysisRecord,
        ReferenceMechanismConclusionRecord,
        ReferenceMechanismLinkRecord,
    )
    from aiwebnovel.writing_studio.persistence.method_models import (
        MethodAnnotationRecord,
        MethodTemplateRecord,
        MethodTrialRecord,
    )
    from aiwebnovel.writing_studio.persistence.models import (
        WritingReferenceRecord,
        WritingRuleVersionRecord,
    )
    from aiwebnovel.writing_studio.persistence.transfer_models import (
        WritingMethodApplicationRecord,
        WritingMethodRecord,
        WritingMethodVersionRecord,
    )

    registered_records = (
        MethodTrialRecord,
        MethodAnnotationRecord,
        MethodTemplateRecord,
        WritingJobRecord,
        WritingJobBudgetRecord,
        WritingJobRunRecord,
        WritingJobSceneMarkRecord,
        PlanProposalRecord,
        ForeshadowProposalRecord,
        ChapterDraftRecord,
        SemanticIndexEntryRecord,
        SemanticIndexSettingsRecord,
        TimelineProposalRecord,
        StoryKnowledgeRevisionRecord,
        CharacterTraitRevisionRecord,
        StoryEntityRevisionRecord,
        StorySimulationRecord,
        StoryAgendaRevisionRecord,
        BookBlueprintRecord,
        StoryClosureRecord,
        StorySummaryRevisionRecord,
        StoryImpactReviewRecord,
        StoryRecordIndexRecord,
        StoryRecordSourceRecord,
        StoryIndexStateRecord,
        ReviewTargetRecord,
        TeamTaskRecord,
        TeamRoleAttemptRecord,
        TeamReviewRecord,
        ReferenceWorkRecord,
        ReferenceMaterialChunkRecord,
        ReferenceSegmentRecord,
        ReferenceStudyRecord,
        ReferenceFindingRecord,
        ReferenceMechanismAnalysisRecord,
        ReferenceMechanismLinkRecord,
        ReferenceMechanismConclusionRecord,
        WritingMethodRecord,
        WritingMethodVersionRecord,
        WritingMethodApplicationRecord,
        AuthorEditRecord,
        AuthorEditPreferenceRecord,
        PersonalExperienceRecord,
        PersonalExperienceVersionRecord,
        PersonalExperienceUseRecord,
        PersonalExperienceProfileRecord,
        HandoffRecord,
        ExternalCandidateRecord,
        ImportPreviewRecord,
        ImportReceiptRecord,
        AIWorkflowRunRecord,
        AIWorkflowCandidateRecord,
        AICandidateEditRecord,
        AICandidateEditAdoptionRecord,
        WritingReferenceRecord,
        WritingRuleVersionRecord,
        ChapterPlanRevisionRecord,
        StoryMemoryRevisionRecord,
        ChapterEditorialRevisionRecord,
        ModelUsageAttemptRecord,
        ModelPriceRevisionRecord,
        ProjectBudgetRevisionRecord,
        ModelBudgetReservationRecord,
        StoryControlRevisionRecord,
        ProjectRecord,
        ProjectRevisionRecord,
        ProjectHeadRecord,
        StoryBibleRecord,
        StoryBibleRevisionRecord,
        StoryBibleHeadRecord,
        CharacterRecord,
        CharacterRevisionRecord,
        CharacterHeadRecord,
        OutlineRecord,
        OutlineRevisionRecord,
        OutlineHeadRecord,
        VolumeRecord,
        VolumeRevisionRecord,
        VolumeHeadRecord,
        ChapterRecord,
        ChapterRevisionRecord,
        ChapterHeadRecord,
    )
    if any(record.metadata is not Base.metadata for record in registered_records):
        raise RuntimeError("Registered models must use the shared database metadata")
    if frozenset(Base.metadata.tables) != BUSINESS_TABLE_NAMES:
        raise RuntimeError("Registered database model tables do not match the authorized set")
    return Base.metadata
