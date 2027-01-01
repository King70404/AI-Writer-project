"""Story control HTTP: author-entered plans, plot threads, timeline and recall; no model calls."""

import re
from collections.abc import Callable
from typing import Annotated, get_args

from fastapi import APIRouter, Depends, Request, Response
from pydantic import ValidationError

from aiwebnovel.ai_writing.web import map_error, require_json
from aiwebnovel.api.etags import InvalidIfMatch, format_strong_etag, parse_strong_if_match
from aiwebnovel.core.errors import AppError
from aiwebnovel.domain.errors import DomainError, InvalidDomainIdentifier
from aiwebnovel.project.errors import ProjectNotFound
from aiwebnovel.story_control.blueprint import BlueprintService
from aiwebnovel.story_control.blueprint_models import (
    AdoptBlueprint,
    BlueprintCardInvalid,
    BlueprintConflict,
    BlueprintConsentRequired,
    BlueprintInvalid,
    BlueprintList,
    BlueprintNotFound,
    BlueprintOutputInvalid,
    BlueprintStale,
    BlueprintVersionConflict,
    BlueprintView,
    PrepareBlueprint,
    SendBlueprint,
)
from aiwebnovel.story_control.book_plan import BookPlanService
from aiwebnovel.story_control.book_plan_models import (
    DEFAULT_DORMANT_AFTER,
    AgendaHistory,
    AgendaInvalid,
    AgendaNotFound,
    AgendaVersionConflict,
    BookPlanBoard,
    ImpactPreview,
    SaveAgenda,
    StoryAgenda,
)
from aiwebnovel.story_control.character_situation import CharacterSituationService
from aiwebnovel.story_control.character_situation_models import (
    CharacterSituation,
    CharacterTraits,
    CharacterTraitsVersionConflict,
    SaveTraits,
    SituationQuery,
    TraitsHistory,
    TraitsView,
)
from aiwebnovel.story_control.closure import ClosureService
from aiwebnovel.story_control.closure_impact import ImpactService
from aiwebnovel.story_control.closure_models import (
    IMPACT_KEY_PATTERN,
    AdoptClosure,
    ClosureCardInvalid,
    ClosureConflict,
    ClosureConsentRequired,
    ClosureInvalid,
    ClosureList,
    ClosureNotFound,
    ClosureOutputInvalid,
    ClosureStale,
    ClosureVersionConflict,
    ClosureView,
    EditSummary,
    ImpactChanged,
    ImpactInvalid,
    ImpactReport,
    PrepareClosure,
    RecordReview,
    SendClosure,
    StorySummary,
    SummaryBoard,
    SummaryHistory,
    SummaryInvalid,
    SummaryNotFound,
    SummaryVersionConflict,
)
from aiwebnovel.story_control.foreshadow import ForeshadowExtractionService
from aiwebnovel.story_control.foreshadow_models import (
    AdoptForeshadowCards,
    EditForeshadowCard,
    ForeshadowCardInvalid,
    ForeshadowConflict,
    ForeshadowConsentRequired,
    ForeshadowInvalid,
    ForeshadowNotFound,
    ForeshadowOutputInvalid,
    ForeshadowProposalList,
    ForeshadowProposalView,
    ForeshadowStale,
    ForeshadowUndoConflict,
    PrepareExtraction,
    PreviewRange,
    RangePreview,
    SendExtraction,
    UndoForeshadowAdoption,
)
from aiwebnovel.story_control.knowledge import KnowledgeService
from aiwebnovel.story_control.knowledge_models import (
    HolderKind,
    KnowledgeAtQuery,
    KnowledgeBoard,
    KnowledgeHistory,
    KnowledgeInvalid,
    KnowledgeNotFound,
    KnowledgeSnapshot,
    KnowledgeVersionConflict,
    Proposition,
    SaveProposition,
    SaveStance,
    Stance,
)
from aiwebnovel.story_control.models import (
    NODE_KEY_PATTERN,
    ArcPlan,
    ChapterGuide,
    DisposeThread,
    Event,
    FactSearchPage,
    Goal,
    PlotThreadVersionConflict,
    RecallPinsInvalid,
    RecallPolicyState,
    RecallPreview,
    RecallPreviewInput,
    SaveEvent,
    SaveGoal,
    SaveRecallPolicy,
    SaveState,
    SaveThread,
    State,
    StateDocument,
    StoryControlConflict,
    StoryControlCycle,
    StoryControlInvalid,
    StoryControlNotFound,
    Thread,
    ThreadStatus,
    Timeline,
    UpdateState,
)
from aiwebnovel.story_control.proposal_models import (
    AdoptCards,
    EditCard,
    PlanProposalCardInvalid,
    PlanProposalConflict,
    PlanProposalConsentRequired,
    PlanProposalInvalid,
    PlanProposalList,
    PlanProposalNotFound,
    PlanProposalOutputInvalid,
    PlanProposalStale,
    PlanProposalUndoConflict,
    PlanProposalView,
    PrepareProposal,
    SendProposal,
    UndoAdoption,
)
from aiwebnovel.story_control.proposals import PlanProposalService
from aiwebnovel.story_control.record_index import RecordIndexService
from aiwebnovel.story_control.record_index_models import (
    RECORD_KINDS,
    TARGET_TYPES,
    IndexAction,
    IndexActionInput,
    IndexState,
    RecordIndexConflict,
    RecordPage,
    RecordQuery,
    RecordQueryInvalid,
    SourcePage,
    SourceQuery,
)
from aiwebnovel.story_control.retrieval_models import (
    EntityHistory,
    EntityList,
    SaveEntity,
    SelectionPreview,
    SelectionPreviewInput,
    StoryEntity,
    StoryEntityInvalid,
    StoryEntityNotFound,
    StoryEntityVersionConflict,
)
from aiwebnovel.story_control.selection import MaterialSelectionService
from aiwebnovel.story_control.service import StoryControlService
from aiwebnovel.story_control.simulation import SimulationService
from aiwebnovel.story_control.simulation_models import (
    AdoptChoice,
    AuthorReview,
    PrepareSimulation,
    SendSimulation,
    SimulationConflict,
    SimulationConsentRequired,
    SimulationInvalid,
    SimulationList,
    SimulationNotFound,
    SimulationOptionInvalid,
    SimulationOutputInvalid,
    SimulationSceneChanged,
    SimulationVersionConflict,
    SimulationView,
)
from aiwebnovel.story_control.timeline_extraction import TimelineExtractionService
from aiwebnovel.story_control.timeline_extraction_models import (
    AdoptTimelineCards,
    TimelineCardInvalid,
    TimelineCardNeedsEvent,
    TimelineConflict,
    TimelineConsentRequired,
    TimelineInvalid,
    TimelineNotFound,
    TimelineOutputInvalid,
    TimelineProposalList,
    TimelineProposalView,
    TimelineRangePreview,
    TimelineStale,
)
from aiwebnovel.usage.budget import SendEstimate

_MAX_OFFSET = 1_000_000
_ERRORS: dict[type[DomainError], tuple[int, str]] = {
    StoryControlConflict: (409, "STORY_CONTROL_CONFLICT"),
    StoryControlInvalid: (422, "STORY_CONTROL_INVALID"),
    StoryControlNotFound: (404, "STORY_CONTROL_NOT_FOUND"),
    StoryControlCycle: (422, "STORY_CONTROL_CYCLE"),
    RecallPinsInvalid: (409, "AI_RECALL_PINS_INVALID"),
    PlanProposalConflict: (409, "PLAN_PROPOSAL_CONFLICT"),
    PlanProposalStale: (409, "PLAN_PROPOSAL_STALE"),
    PlanProposalInvalid: (422, "PLAN_PROPOSAL_INVALID"),
    PlanProposalNotFound: (404, "PLAN_PROPOSAL_NOT_FOUND"),
    PlanProposalConsentRequired: (403, "PLAN_PROPOSAL_CONSENT_REQUIRED"),
    PlanProposalOutputInvalid: (422, "PLAN_PROPOSAL_OUTPUT_INVALID"),
    PlanProposalCardInvalid: (422, "PLAN_PROPOSAL_CARD_INVALID"),
    PlanProposalUndoConflict: (409, "PLAN_PROPOSAL_UNDO_CONFLICT"),
    ForeshadowConflict: (409, "FORESHADOW_EXTRACTION_CONFLICT"),
    ForeshadowStale: (409, "FORESHADOW_EXTRACTION_STALE"),
    ForeshadowInvalid: (422, "FORESHADOW_EXTRACTION_INVALID"),
    ForeshadowCardInvalid: (422, "FORESHADOW_CARD_INVALID"),
    ForeshadowNotFound: (404, "FORESHADOW_EXTRACTION_NOT_FOUND"),
    ForeshadowConsentRequired: (403, "FORESHADOW_EXTRACTION_CONSENT_REQUIRED"),
    ForeshadowOutputInvalid: (422, "FORESHADOW_EXTRACTION_OUTPUT_INVALID"),
    ForeshadowUndoConflict: (409, "FORESHADOW_UNDO_CONFLICT"),
    TimelineConflict: (409, "TIMELINE_EXTRACTION_CONFLICT"),
    TimelineStale: (409, "TIMELINE_EXTRACTION_STALE"),
    TimelineInvalid: (422, "TIMELINE_EXTRACTION_INVALID"),
    TimelineCardInvalid: (422, "TIMELINE_CARD_INVALID"),
    TimelineCardNeedsEvent: (422, "TIMELINE_CARD_NEEDS_EVENT"),
    TimelineNotFound: (404, "TIMELINE_EXTRACTION_NOT_FOUND"),
    TimelineConsentRequired: (403, "TIMELINE_EXTRACTION_CONSENT_REQUIRED"),
    TimelineOutputInvalid: (422, "TIMELINE_EXTRACTION_OUTPUT_INVALID"),
    StoryEntityInvalid: (422, "STORY_ENTITY_INVALID"),
    StoryEntityNotFound: (404, "STORY_ENTITY_NOT_FOUND"),
    StoryEntityVersionConflict: (412, "STORY_ENTITY_VERSION_CONFLICT"),
    KnowledgeInvalid: (422, "STORY_KNOWLEDGE_INVALID"),
    KnowledgeNotFound: (404, "STORY_KNOWLEDGE_NOT_FOUND"),
    KnowledgeVersionConflict: (412, "STORY_KNOWLEDGE_VERSION_CONFLICT"),
    CharacterTraitsVersionConflict: (412, "CHARACTER_TRAITS_VERSION_CONFLICT"),
    SimulationConflict: (409, "STORY_SIMULATION_CONFLICT"),
    SimulationVersionConflict: (412, "STORY_SIMULATION_VERSION_CONFLICT"),
    SimulationInvalid: (422, "STORY_SIMULATION_INVALID"),
    SimulationNotFound: (404, "STORY_SIMULATION_NOT_FOUND"),
    SimulationConsentRequired: (403, "STORY_SIMULATION_CONSENT_REQUIRED"),
    SimulationOptionInvalid: (422, "STORY_SIMULATION_OPTION_INVALID"),
    SimulationSceneChanged: (409, "STORY_SIMULATION_SCENE_CHANGED"),
    SimulationOutputInvalid: (422, "STORY_SIMULATION_OUTPUT_INVALID"),
    PlotThreadVersionConflict: (412, "PLOT_THREAD_VERSION_CONFLICT"),
    AgendaInvalid: (422, "STORY_AGENDA_INVALID"),
    AgendaNotFound: (404, "STORY_AGENDA_NOT_FOUND"),
    AgendaVersionConflict: (412, "STORY_AGENDA_VERSION_CONFLICT"),
    BlueprintConflict: (409, "BOOK_BLUEPRINT_CONFLICT"),
    BlueprintVersionConflict: (412, "BOOK_BLUEPRINT_VERSION_CONFLICT"),
    BlueprintStale: (409, "BOOK_BLUEPRINT_STALE"),
    BlueprintInvalid: (422, "BOOK_BLUEPRINT_INVALID"),
    BlueprintNotFound: (404, "BOOK_BLUEPRINT_NOT_FOUND"),
    BlueprintConsentRequired: (403, "BOOK_BLUEPRINT_CONSENT_REQUIRED"),
    BlueprintCardInvalid: (422, "BOOK_BLUEPRINT_CARD_INVALID"),
    BlueprintOutputInvalid: (422, "BOOK_BLUEPRINT_OUTPUT_INVALID"),
    ClosureConflict: (409, "STORY_CLOSURE_CONFLICT"),
    ClosureVersionConflict: (412, "STORY_CLOSURE_VERSION_CONFLICT"),
    ClosureStale: (409, "STORY_CLOSURE_STALE"),
    ClosureInvalid: (422, "STORY_CLOSURE_INVALID"),
    ClosureNotFound: (404, "STORY_CLOSURE_NOT_FOUND"),
    ClosureConsentRequired: (403, "STORY_CLOSURE_CONSENT_REQUIRED"),
    ClosureCardInvalid: (422, "STORY_CLOSURE_CARD_INVALID"),
    ClosureOutputInvalid: (422, "STORY_CLOSURE_OUTPUT_INVALID"),
    SummaryNotFound: (404, "STORY_SUMMARY_NOT_FOUND"),
    SummaryVersionConflict: (412, "STORY_SUMMARY_VERSION_CONFLICT"),
    SummaryInvalid: (422, "STORY_SUMMARY_INVALID"),
    ImpactChanged: (409, "STORY_IMPACT_CHANGED"),
    ImpactInvalid: (422, "STORY_IMPACT_INVALID"),
    RecordIndexConflict: (409, "STORY_INDEX_CONFLICT"),
    RecordQueryInvalid: (422, "INVALID_STORY_RECORD_QUERY"),
}


def get_story_control_service(request: Request) -> StoryControlService:
    if getattr(request.app.state, "ai_workflow_schema_required", False):
        raise AppError(
            code="AI_WORKFLOW_SCHEMA_REQUIRED",
            message="Back up and explicitly upgrade the database to use story planning.",
            status_code=503,
        )
    service = getattr(request.app.state, "story_control_service", None)
    if not isinstance(service, StoryControlService):
        raise AppError(
            code="STORY_CONTROL_UNAVAILABLE",
            message="Story planning is unavailable.",
            status_code=503,
        )
    return service


def get_plan_proposal_service(request: Request) -> PlanProposalService:
    proposals = get_story_control_service(request).proposal_service
    if not isinstance(proposals, PlanProposalService):
        raise AppError(
            code="STORY_CONTROL_UNAVAILABLE",
            message="Story planning is unavailable.",
            status_code=503,
        )
    return proposals


def get_simulation_service(request: Request) -> SimulationService:
    simulations = get_story_control_service(request).simulation_service
    if not isinstance(simulations, SimulationService):
        raise AppError(
            code="STORY_CONTROL_UNAVAILABLE",
            message="Story planning is unavailable.",
            status_code=503,
        )
    return simulations


def get_simulation_query(request: Request) -> str | None:
    _only(request, frozenset({"chapter_id"}))
    return _single(request, "chapter_id")


def get_foreshadow_service(request: Request) -> ForeshadowExtractionService:
    extractions = get_story_control_service(request).foreshadow_service
    if not isinstance(extractions, ForeshadowExtractionService):
        raise AppError(
            code="STORY_CONTROL_UNAVAILABLE",
            message="Story planning is unavailable.",
            status_code=503,
        )
    return extractions


def get_timeline_extraction_service(request: Request) -> TimelineExtractionService:
    timelines = get_story_control_service(request).timeline_service
    if not isinstance(timelines, TimelineExtractionService):
        raise AppError(
            code="STORY_CONTROL_UNAVAILABLE",
            message="Story planning is unavailable.",
            status_code=503,
        )
    return timelines


def _invoke[T](response: Response, action: Callable[[], T], *, project: bool = False) -> T:
    response.headers["Cache-Control"] = "no-store"
    try:
        return action()
    except ProjectNotFound:
        raise AppError(
            code="PROJECT_NOT_FOUND", message="Project not found.", status_code=404
        ) from None
    except InvalidDomainIdentifier as error:
        if project:
            raise AppError(
                code="INVALID_PROJECT_ID",
                message="The Project identifier is invalid.",
                status_code=422,
            ) from None
        raise map_error(error) from None
    except DomainError as error:
        if isinstance(error, RecallPinsInvalid) and error.details:
            raise AppError(
                code="AI_RECALL_PINS_INVALID",
                message=error.message,
                status_code=409,
                details=error.details,
                suggested_action=str(error.details.get("suggestion") or "") or None,
            ) from None
        if type(error) in _ERRORS:
            status, code = _ERRORS[type(error)]
            raise AppError(code=code, message=error.message, status_code=status) from None
        raise map_error(error) from None


def _invalid_query() -> AppError:
    return AppError(
        code="INVALID_STORY_CONTROL_QUERY",
        message="The story planning query parameters are invalid.",
        status_code=422,
    )


def _single(request: Request, name: str, maximum: int = 60) -> str | None:
    values = request.query_params.getlist(name)
    if not values:
        return None
    if len(values) > 1 or not 1 <= len(values[0]) <= maximum:
        raise _invalid_query()
    return values[0]


def _integer(request: Request, name: str, default: int, maximum: int, minimum: int) -> int:
    raw = _single(request, name, 7)
    if raw is None:
        return default
    if not raw.isascii() or not raw.isdecimal():
        raise _invalid_query()
    value = int(raw, 10)
    if not minimum <= value <= maximum:
        raise _invalid_query()
    return value


def _only(request: Request, allowed: frozenset[str]) -> None:
    if any(key not in allowed for key in request.query_params):
        raise _invalid_query()


_THREAD_STATUSES = frozenset(get_args(ThreadStatus))
_FACT_STATUSES = frozenset({"pending", "confirmed", "rejected"})


def get_timeline_query(request: Request) -> tuple[str | None, str | None, ThreadStatus | None]:
    _only(request, frozenset({"character_id", "volume_id", "status"}))
    status = _single(request, "status")
    if status is not None and status not in _THREAD_STATUSES:
        raise _invalid_query()
    return (
        _single(request, "character_id"),
        _single(request, "volume_id"),
        status,  # type: ignore[return-value]
    )


def get_fact_query(request: Request) -> dict[str, object]:
    _only(request, frozenset({"q", "chapter_id", "status", "for_chapter", "offset", "limit"}))
    status = _single(request, "status")
    if status is not None and status not in _FACT_STATUSES:
        raise _invalid_query()
    query = request.query_params.getlist("q")
    if len(query) > 1 or (query and len(query[0]) > 100):
        raise _invalid_query()
    return {
        "query": query[0] if query else "",
        "chapter_id": _single(request, "chapter_id"),
        "status": status,
        "for_chapter": _single(request, "for_chapter"),
        "offset": _integer(request, "offset", 0, _MAX_OFFSET, 0),
        "limit": _integer(request, "limit", 50, 100, 1),
    }


def get_knowledge_service(request: Request) -> KnowledgeService:
    knowledge = get_story_control_service(request).knowledge_service
    if not isinstance(knowledge, KnowledgeService):
        raise AppError(
            code="STORY_CONTROL_UNAVAILABLE",
            message="Story planning is unavailable.",
            status_code=503,
        )
    return knowledge


def get_if_match_version(request: Request) -> int:
    """Require exactly one canonical strong ETag, as every other versioned resource does."""
    values = request.headers.getlist("If-Match")
    if not values:
        raise AppError(
            code="PRECONDITION_REQUIRED",
            message="If-Match with the current version ETag is required.",
            status_code=428,
        )
    if len(values) != 1:
        raise AppError(code="INVALID_IF_MATCH", message="If-Match is invalid.", status_code=400)
    try:
        return int(parse_strong_if_match(values[0]))
    except InvalidIfMatch:
        raise AppError(
            code="INVALID_IF_MATCH", message="If-Match is invalid.", status_code=400
        ) from None


def get_optional_if_match_version(request: Request) -> int | None:
    """Accept an optional strong ETag; a present but malformed one is still rejected."""
    if not request.headers.getlist("If-Match"):
        return None
    return get_if_match_version(request)


def _state_update(payload: UpdateState, header_version: int | None) -> tuple[SaveState, bool]:
    """Resolve the expected version from ``If-Match`` or the legacy ``expected_version``."""
    body_version = payload.expected_version
    if header_version is None and body_version is None:
        raise AppError(
            code="PRECONDITION_REQUIRED",
            message="If-Match with the current version ETag is required.",
            status_code=428,
        )
    if header_version is not None and body_version is not None and header_version != body_version:
        raise AppError(
            code="INVALID_IF_MATCH",
            message="If-Match and expected_version disagree.",
            status_code=400,
        )
    version = header_version if header_version is not None else body_version
    assert version is not None
    # The document fields were already validated as ``UpdateState``; reuse them as-is.
    document = {name: getattr(payload, name) for name in StateDocument.model_fields}
    data = SaveState.model_construct(**document, expected_version=version)
    return data, header_version is not None


_HOLDERS = frozenset(get_args(HolderKind))


def get_knowledge_query(request: Request) -> KnowledgeAtQuery:
    _only(
        request,
        frozenset({"holder", "character_id", "at_event_id", "at_chapter_id", "branch_id"}),
    )
    holder = _single(request, "holder")
    if holder not in _HOLDERS:
        raise _invalid_query()
    try:
        return KnowledgeAtQuery.model_validate(
            {
                "holder": holder,
                "character_id": _single(request, "character_id"),
                "at_event_id": _single(request, "at_event_id"),
                "at_chapter_id": _single(request, "at_chapter_id"),
                "branch_id": _single(request, "branch_id"),
            }
        )
    except ValidationError:
        raise _invalid_query() from None


def get_situation_service(request: Request) -> CharacterSituationService:
    situations = get_story_control_service(request).situation_service
    if not isinstance(situations, CharacterSituationService):
        raise AppError(
            code="STORY_CONTROL_UNAVAILABLE",
            message="Story planning is unavailable.",
            status_code=503,
        )
    return situations


def get_situation_query(request: Request) -> SituationQuery:
    _only(request, frozenset({"character_id", "at_event_id", "branch_id"}))
    try:
        return SituationQuery.model_validate(
            {
                "character_id": _single(request, "character_id"),
                "at_event_id": _single(request, "at_event_id"),
                "branch_id": _single(request, "branch_id"),
            }
        )
    except ValidationError:
        raise _invalid_query() from None


def get_material_service(request: Request) -> MaterialSelectionService:
    material = get_story_control_service(request).material_service
    if not isinstance(material, MaterialSelectionService):
        raise AppError(
            code="STORY_CONTROL_UNAVAILABLE",
            message="Story planning is unavailable.",
            status_code=503,
        )
    return material


def get_book_plan_service(request: Request) -> BookPlanService:
    plans = get_story_control_service(request).book_plan_service
    if not isinstance(plans, BookPlanService):
        raise AppError(
            code="STORY_CONTROL_UNAVAILABLE",
            message="Story planning is unavailable.",
            status_code=503,
        )
    return plans


def get_blueprint_service(request: Request) -> BlueprintService:
    blueprints = get_story_control_service(request).blueprint_service
    if not isinstance(blueprints, BlueprintService):
        raise AppError(
            code="STORY_CONTROL_UNAVAILABLE",
            message="Story planning is unavailable.",
            status_code=503,
        )
    return blueprints


def get_closure_service(request: Request) -> ClosureService:
    closures = get_story_control_service(request).closure_service
    if not isinstance(closures, ClosureService):
        raise AppError(
            code="STORY_CONTROL_UNAVAILABLE",
            message="Story planning is unavailable.",
            status_code=503,
        )
    return closures


def get_impact_service(request: Request) -> ImpactService:
    impacts = get_story_control_service(request).impact_service
    if not isinstance(impacts, ImpactService):
        raise AppError(
            code="STORY_CONTROL_UNAVAILABLE",
            message="Story planning is unavailable.",
            status_code=503,
        )
    return impacts


def get_closure_query(request: Request) -> str | None:
    _only(request, frozenset({"chapter_id"}))
    return _single(request, "chapter_id")


def get_story_impact_query(request: Request) -> str:
    _only(request, frozenset({"key"}))
    key = _single(request, "key", 80)
    if key is None or re.fullmatch(IMPACT_KEY_PATTERN, key) is None:
        raise _invalid_query()
    return key


def get_board_query(request: Request) -> int:
    _only(request, frozenset({"dormant_after"}))
    return _integer(request, "dormant_after", DEFAULT_DORMANT_AFTER, 1000, 1)


def get_impact_query(request: Request) -> str:
    _only(request, frozenset({"key"}))
    key = _single(request, "key", 130)
    if key is None or (
        re.fullmatch(NODE_KEY_PATTERN, key) is None
        and re.fullmatch(r"agenda:[A-Za-z0-9_-]{1,60}", key) is None
    ):
        raise _invalid_query()
    return key


def get_record_index_service(request: Request) -> RecordIndexService:
    records = get_story_control_service(request).record_index
    if not isinstance(records, RecordIndexService):
        raise AppError(
            code="STORY_CONTROL_UNAVAILABLE",
            message="Story planning is unavailable.",
            status_code=503,
        )
    return records


def get_record_query(request: Request) -> RecordQuery:
    _only(
        request,
        frozenset(
            {
                "kind",
                "limit",
                "cursor",
                "status",
                "archived",
                "character_id",
                "chapter_from",
                "chapter_to",
                "at_chapter_id",
                "at_event_id",
            }
        ),
    )
    kind = _single(request, "kind")
    if kind not in RECORD_KINDS:
        raise _invalid_query()
    try:
        return RecordQuery.model_validate(
            {
                "kind": kind,
                "limit": _integer(request, "limit", 50, 200, 1),
                "cursor": _single(request, "cursor", 200),
                "status": _single(request, "status", 20),
                "archived": _single(request, "archived", 10) or "include",
                "character_id": _single(request, "character_id"),
                "chapter_from": _single(request, "chapter_from"),
                "chapter_to": _single(request, "chapter_to"),
                "at_chapter_id": _single(request, "at_chapter_id"),
                "at_event_id": _single(request, "at_event_id"),
            }
        )
    except ValidationError:
        raise _invalid_query() from None


def get_source_query(request: Request) -> SourceQuery:
    _only(request, frozenset({"target_type", "target_id", "revision_id", "limit", "cursor"}))
    target_type = _single(request, "target_type")
    if target_type not in TARGET_TYPES:
        raise _invalid_query()
    try:
        return SourceQuery.model_validate(
            {
                "target_type": target_type,
                "target_id": _single(request, "target_id"),
                "revision_id": _single(request, "revision_id"),
                "limit": _integer(request, "limit", 50, 200, 1),
                "cursor": _single(request, "cursor", 300),
            }
        )
    except ValidationError:
        raise _invalid_query() from None


Service = Annotated[StoryControlService, Depends(get_story_control_service)]
Records = Annotated[RecordIndexService, Depends(get_record_index_service)]
Materials = Annotated[MaterialSelectionService, Depends(get_material_service)]
Situations = Annotated[CharacterSituationService, Depends(get_situation_service)]
Json = Annotated[None, Depends(require_json)]
Proposals = Annotated[PlanProposalService, Depends(get_plan_proposal_service)]
Extractions = Annotated[ForeshadowExtractionService, Depends(get_foreshadow_service)]
Timelines = Annotated[TimelineExtractionService, Depends(get_timeline_extraction_service)]
Simulations = Annotated[SimulationService, Depends(get_simulation_service)]
IfMatch = Annotated[int, Depends(get_if_match_version)]
BookPlans = Annotated[BookPlanService, Depends(get_book_plan_service)]
Blueprints = Annotated[BlueprintService, Depends(get_blueprint_service)]
Closures = Annotated[ClosureService, Depends(get_closure_service)]
Impacts = Annotated[ImpactService, Depends(get_impact_service)]


def create_story_control_router(*, api_prefix: str) -> APIRouter:
    router = APIRouter(prefix=api_prefix, tags=["Story Control"])
    project = "/projects/{project_id}"

    @router.get(project + "/arc-plans", response_model=ArcPlan)
    def arc_plan(project_id: str, response: Response, service: Service) -> ArcPlan:
        return _invoke(response, lambda: service.arc_plan(project_id), project=True)

    @router.post(project + "/arc-plans", response_model=Goal, status_code=201)
    def create_goal(
        project_id: str, payload: SaveGoal, response: Response, service: Service, _json: Json
    ) -> Goal:
        return _invoke(response, lambda: service.save_goal(project_id, None, payload), project=True)

    @router.put(project + "/arc-plans/{goal_id}", response_model=Goal)
    def update_goal(
        project_id: str,
        goal_id: str,
        payload: SaveGoal,
        response: Response,
        service: Service,
        _json: Json,
    ) -> Goal:
        return _invoke(
            response, lambda: service.save_goal(project_id, goal_id, payload), project=True
        )

    proposals = project + "/plan-proposals"

    @router.get(proposals, response_model=PlanProposalList)
    def list_proposals(project_id: str, response: Response, service: Proposals) -> PlanProposalList:
        return _invoke(
            response,
            lambda: PlanProposalList(
                project_id=project_id, items=service.list_proposals(project_id)
            ),
            project=True,
        )

    @router.post(proposals, response_model=PlanProposalView, status_code=201)
    def prepare_proposal(
        project_id: str,
        payload: PrepareProposal,
        response: Response,
        service: Proposals,
        _json: Json,
    ) -> PlanProposalView:
        # Freezes the goal, existing plans and chapter titles; no model request.
        return _invoke(
            response,
            lambda: service.prepare(
                project_id, payload.goal_id, payload.profile_id, payload.author_request
            ),
            project=True,
        )

    @router.get(proposals + "/{proposal_id}", response_model=PlanProposalView)
    def get_proposal(
        project_id: str, proposal_id: str, response: Response, service: Proposals
    ) -> PlanProposalView:
        return _invoke(response, lambda: service.get(project_id, proposal_id), project=True)

    @router.get(proposals + "/{proposal_id}/estimate", response_model=SendEstimate)
    def estimate_proposal(
        project_id: str, proposal_id: str, response: Response, service: Proposals
    ) -> SendEstimate:
        return _invoke(response, lambda: service.estimate(project_id, proposal_id), project=True)

    @router.post(proposals + "/{proposal_id}/send", response_model=PlanProposalView)
    def send_proposal(
        project_id: str,
        proposal_id: str,
        payload: SendProposal,
        response: Response,
        service: Proposals,
        _json: Json,
    ) -> PlanProposalView:
        return _invoke(
            response,
            lambda: service.send(
                project_id, proposal_id, payload.expected_version, payload.cloud_consent
            ),
            project=True,
        )

    @router.post(proposals + "/{proposal_id}/adopt", response_model=PlanProposalView)
    def adopt_proposal(
        project_id: str,
        proposal_id: str,
        payload: AdoptCards,
        response: Response,
        service: Proposals,
        _json: Json,
    ) -> PlanProposalView:
        return _invoke(
            response,
            lambda: service.adopt(project_id, proposal_id, payload.card_indexes),
            project=True,
        )

    @router.put(proposals + "/{proposal_id}/cards/{card_index}", response_model=PlanProposalView)
    def edit_proposal_card(
        project_id: str,
        proposal_id: str,
        card_index: int,
        payload: EditCard,
        response: Response,
        service: Proposals,
        _json: Json,
    ) -> PlanProposalView:
        # Stores the author's edit beside the untouched original card; writes no plan.
        return _invoke(
            response,
            lambda: service.edit_card(
                project_id, proposal_id, card_index, payload.expected_version, payload.card
            ),
            project=True,
        )

    @router.post(proposals + "/{proposal_id}/undo", response_model=PlanProposalView)
    def undo_proposal_card(
        project_id: str,
        proposal_id: str,
        payload: UndoAdoption,
        response: Response,
        service: Proposals,
        _json: Json,
    ) -> PlanProposalView:
        return _invoke(
            response,
            lambda: service.undo(
                project_id, proposal_id, payload.card_index, payload.expected_version
            ),
            project=True,
        )

    extractions = project + "/foreshadow-proposals"

    @router.get(extractions, response_model=ForeshadowProposalList)
    def list_extractions(
        project_id: str, response: Response, service: Extractions
    ) -> ForeshadowProposalList:
        return _invoke(
            response,
            lambda: ForeshadowProposalList(
                project_id=project_id, items=service.list_proposals(project_id)
            ),
            project=True,
        )

    @router.post(extractions + "/preview", response_model=RangePreview)
    def preview_extraction(
        project_id: str,
        payload: PreviewRange,
        response: Response,
        service: Extractions,
        _json: Json,
    ) -> RangePreview:
        # Lists the chosen chapters and their saved sizes; no model request, nothing stored.
        return _invoke(
            response, lambda: service.preview(project_id, payload.chapter_ids), project=True
        )

    @router.post(extractions, response_model=ForeshadowProposalView, status_code=201)
    def prepare_extraction(
        project_id: str,
        payload: PrepareExtraction,
        response: Response,
        service: Extractions,
        _json: Json,
    ) -> ForeshadowProposalView:
        # Freezes the chosen chapters' saved text and the open threads; no model request.
        return _invoke(
            response,
            lambda: service.prepare(
                project_id, payload.chapter_ids, payload.profile_id, payload.author_request
            ),
            project=True,
        )

    @router.get(extractions + "/{proposal_id}", response_model=ForeshadowProposalView)
    def get_extraction(
        project_id: str, proposal_id: str, response: Response, service: Extractions
    ) -> ForeshadowProposalView:
        return _invoke(response, lambda: service.get(project_id, proposal_id), project=True)

    @router.get(extractions + "/{proposal_id}/estimate", response_model=SendEstimate)
    def estimate_extraction(
        project_id: str, proposal_id: str, response: Response, service: Extractions
    ) -> SendEstimate:
        return _invoke(response, lambda: service.estimate(project_id, proposal_id), project=True)

    @router.post(extractions + "/{proposal_id}/send", response_model=ForeshadowProposalView)
    def send_extraction(
        project_id: str,
        proposal_id: str,
        payload: SendExtraction,
        response: Response,
        service: Extractions,
        _json: Json,
    ) -> ForeshadowProposalView:
        return _invoke(
            response,
            lambda: service.send(
                project_id, proposal_id, payload.expected_version, payload.cloud_consent
            ),
            project=True,
        )

    @router.post(extractions + "/{proposal_id}/adopt", response_model=ForeshadowProposalView)
    def adopt_extraction(
        project_id: str,
        proposal_id: str,
        payload: AdoptForeshadowCards,
        response: Response,
        service: Extractions,
        _json: Json,
    ) -> ForeshadowProposalView:
        return _invoke(
            response,
            lambda: service.adopt(project_id, proposal_id, payload.card_indexes),
            project=True,
        )

    @router.put(
        extractions + "/{proposal_id}/cards/{card_index}", response_model=ForeshadowProposalView
    )
    def edit_extraction_card(
        project_id: str,
        proposal_id: str,
        card_index: int,
        payload: EditForeshadowCard,
        response: Response,
        service: Extractions,
        _json: Json,
    ) -> ForeshadowProposalView:
        # Stores the author's edit beside the untouched original card; writes no thread.
        return _invoke(
            response,
            lambda: service.edit_card(
                project_id, proposal_id, card_index, payload.expected_version, payload.card
            ),
            project=True,
        )

    @router.post(extractions + "/{proposal_id}/undo", response_model=ForeshadowProposalView)
    def undo_extraction_card(
        project_id: str,
        proposal_id: str,
        payload: UndoForeshadowAdoption,
        response: Response,
        service: Extractions,
        _json: Json,
    ) -> ForeshadowProposalView:
        return _invoke(
            response,
            lambda: service.undo(
                project_id, proposal_id, payload.card_index, payload.expected_version
            ),
            project=True,
        )

    timelines = project + "/timeline-proposals"

    @router.get(timelines, response_model=TimelineProposalList)
    def list_timeline_extractions(
        project_id: str, response: Response, service: Timelines
    ) -> TimelineProposalList:
        return _invoke(
            response,
            lambda: TimelineProposalList(
                project_id=project_id, items=service.list_proposals(project_id)
            ),
            project=True,
        )

    @router.post(timelines + "/preview", response_model=TimelineRangePreview)
    def preview_timeline_extraction(
        project_id: str,
        payload: PreviewRange,
        response: Response,
        service: Timelines,
        _json: Json,
    ) -> TimelineRangePreview:
        # Lists the chosen chapters, their saved sizes and what else is sent; no model request.
        return _invoke(
            response, lambda: service.preview(project_id, payload.chapter_ids), project=True
        )

    @router.post(timelines, response_model=TimelineProposalView, status_code=201)
    def prepare_timeline_extraction(
        project_id: str,
        payload: PrepareExtraction,
        response: Response,
        service: Timelines,
        _json: Json,
    ) -> TimelineProposalView:
        # Freezes the chosen chapters' saved text, characters, events and states; no request.
        return _invoke(
            response,
            lambda: service.prepare(
                project_id, payload.chapter_ids, payload.profile_id, payload.author_request
            ),
            project=True,
        )

    @router.get(timelines + "/{proposal_id}", response_model=TimelineProposalView)
    def get_timeline_extraction(
        project_id: str, proposal_id: str, response: Response, service: Timelines
    ) -> TimelineProposalView:
        return _invoke(response, lambda: service.get(project_id, proposal_id), project=True)

    @router.get(timelines + "/{proposal_id}/estimate", response_model=SendEstimate)
    def estimate_timeline_extraction(
        project_id: str, proposal_id: str, response: Response, service: Timelines
    ) -> SendEstimate:
        return _invoke(response, lambda: service.estimate(project_id, proposal_id), project=True)

    @router.post(timelines + "/{proposal_id}/send", response_model=TimelineProposalView)
    def send_timeline_extraction(
        project_id: str,
        proposal_id: str,
        payload: SendExtraction,
        response: Response,
        service: Timelines,
        _json: Json,
    ) -> TimelineProposalView:
        return _invoke(
            response,
            lambda: service.send(
                project_id, proposal_id, payload.expected_version, payload.cloud_consent
            ),
            project=True,
        )

    @router.post(timelines + "/{proposal_id}/adopt", response_model=TimelineProposalView)
    def adopt_timeline_extraction(
        project_id: str,
        proposal_id: str,
        payload: AdoptTimelineCards,
        response: Response,
        service: Timelines,
        _json: Json,
    ) -> TimelineProposalView:
        return _invoke(
            response,
            lambda: service.adopt(project_id, proposal_id, payload.card_indexes),
            project=True,
        )

    @router.get(project + "/timeline", response_model=Timeline)
    def timeline(
        project_id: str,
        response: Response,
        service: Service,
        query: Annotated[
            tuple[str | None, str | None, ThreadStatus | None], Depends(get_timeline_query)
        ],
    ) -> Timeline:
        return _invoke(response, lambda: service.timeline(project_id, *query), project=True)

    @router.post(project + "/plot-threads", response_model=Thread, status_code=201)
    def create_thread(
        project_id: str, payload: SaveThread, response: Response, service: Service, _json: Json
    ) -> Thread:
        return _invoke(
            response, lambda: service.save_thread(project_id, None, payload), project=True
        )

    @router.put(project + "/plot-threads/{thread_id}", response_model=Thread)
    def update_thread(
        project_id: str,
        thread_id: str,
        payload: SaveThread,
        response: Response,
        service: Service,
        _json: Json,
    ) -> Thread:
        return _invoke(
            response, lambda: service.save_thread(project_id, thread_id, payload), project=True
        )

    @router.post(project + "/story-events", response_model=Event, status_code=201)
    def create_event(
        project_id: str, payload: SaveEvent, response: Response, service: Service, _json: Json
    ) -> Event:
        return _invoke(
            response, lambda: service.save_event(project_id, None, payload), project=True
        )

    @router.put(project + "/story-events/{event_id}", response_model=Event)
    def update_event(
        project_id: str,
        event_id: str,
        payload: SaveEvent,
        response: Response,
        service: Service,
        _json: Json,
    ) -> Event:
        return _invoke(
            response, lambda: service.save_event(project_id, event_id, payload), project=True
        )

    @router.get(project + "/state-intervals/history/{character_id}", response_model=list[State])
    def state_history(
        project_id: str, character_id: str, response: Response, service: Service
    ) -> list[State]:
        return _invoke(
            response, lambda: service.state_history(project_id, character_id), project=True
        )

    @router.post(project + "/state-intervals", response_model=State, status_code=201)
    def create_state(
        project_id: str, payload: SaveState, response: Response, service: Service, _json: Json
    ) -> State:
        saved = _invoke(
            response, lambda: service.save_state(project_id, None, payload), project=True
        )
        response.headers["ETag"] = format_strong_etag(saved.version)
        return saved

    @router.put(project + "/state-intervals/{state_id}", response_model=State)
    def update_state(
        project_id: str,
        state_id: str,
        payload: UpdateState,
        response: Response,
        service: Service,
        _json: Json,
        if_match: Annotated[int | None, Depends(get_optional_if_match_version)],
    ) -> State:
        data, conditional = _state_update(payload, if_match)
        try:
            saved = _invoke(
                response, lambda: service.save_state(project_id, state_id, data), project=True
            )
        except AppError as error:
            if conditional and error.code == "STORY_CONTROL_CONFLICT":
                raise AppError(
                    code="STATE_INTERVAL_VERSION_CONFLICT",
                    message="The state interval changed; reload it before saving.",
                    status_code=412,
                ) from None
            raise
        response.headers["ETag"] = format_strong_etag(saved.version)
        return saved

    @router.get(project + "/facts/search", response_model=FactSearchPage)
    def search_facts(
        project_id: str,
        response: Response,
        service: Service,
        query: Annotated[dict[str, object], Depends(get_fact_query)],
    ) -> FactSearchPage:
        return _invoke(
            response,
            lambda: service.search_facts(project_id, **query),  # type: ignore[arg-type]
            project=True,
        )

    @router.get(project + "/story-records", response_model=RecordPage)
    def story_records(
        project_id: str,
        response: Response,
        records: Records,
        query: Annotated[RecordQuery, Depends(get_record_query)],
    ) -> RecordPage:
        return _invoke(response, lambda: records.records(project_id, query), project=True)

    @router.get(project + "/story-records/sources", response_model=SourcePage)
    def story_record_sources(
        project_id: str,
        response: Response,
        records: Records,
        query: Annotated[SourceQuery, Depends(get_source_query)],
    ) -> SourcePage:
        return _invoke(response, lambda: records.sources(project_id, query), project=True)

    @router.get(project + "/story-index", response_model=IndexState)
    def story_index(project_id: str, response: Response, records: Records) -> IndexState:
        return _invoke(response, lambda: records.state(project_id), project=True)

    @router.post(project + "/story-index/{action}", response_model=IndexState)
    def story_index_action(
        project_id: str,
        action: IndexAction,
        payload: IndexActionInput,
        response: Response,
        records: Records,
        _json: Json,
    ) -> IndexState:
        return _invoke(response, lambda: records.act(project_id, action, payload), project=True)

    chapter = "/chapters/{chapter_id}"

    @router.get(chapter + "/story-guide", response_model=ChapterGuide)
    def guide(chapter_id: str, response: Response, service: Service) -> ChapterGuide:
        return _invoke(response, lambda: service.chapter_guide(chapter_id))

    def policy_state(chapter_id: str, service: StoryControlService) -> RecallPolicyState:
        policy = service.recall_policy(chapter_id)
        return RecallPolicyState(
            chapter_id=chapter_id,
            version=0 if policy is None else policy.version,
            pinned_fact_ids=[] if policy is None else policy.pinned_fact_ids,
            excluded_fact_ids=[] if policy is None else policy.excluded_fact_ids,
            updated_at=None if policy is None else policy.updated_at,
            pinned_items=[] if policy is None else policy.pinned_items,
            excluded_items=[] if policy is None else policy.excluded_items,
        )

    @router.get(chapter + "/recall-policy", response_model=RecallPolicyState)
    def recall_policy(chapter_id: str, response: Response, service: Service) -> RecallPolicyState:
        return _invoke(response, lambda: policy_state(chapter_id, service))

    @router.put(chapter + "/recall-policy", response_model=RecallPolicyState)
    def save_recall_policy(
        chapter_id: str,
        payload: SaveRecallPolicy,
        response: Response,
        service: Service,
        _json: Json,
    ) -> RecallPolicyState:
        def save() -> RecallPolicyState:
            service.save_recall_policy(chapter_id, payload)
            return policy_state(chapter_id, service)

        return _invoke(response, save)

    @router.post(chapter + "/recall-preview", response_model=RecallPreview)
    def recall_preview(
        chapter_id: str,
        payload: RecallPreviewInput,
        response: Response,
        service: Service,
        _json: Json,
    ) -> RecallPreview:
        return _invoke(response, lambda: service.recall_preview(chapter_id, payload))

    knowledge = project + "/story-knowledge"

    @router.get(knowledge, response_model=KnowledgeBoard)
    def knowledge_board(project_id: str, response: Response, request: Request) -> KnowledgeBoard:
        service = get_knowledge_service(request)
        return _invoke(response, lambda: service.board(project_id), project=True)

    @router.get(knowledge + "/at", response_model=KnowledgeSnapshot)
    def knowledge_at(
        project_id: str,
        response: Response,
        request: Request,
        query: Annotated[KnowledgeAtQuery, Depends(get_knowledge_query)],
    ) -> KnowledgeSnapshot:
        # Read-only: cut by story time for characters, by narration for the reader.
        service = get_knowledge_service(request)
        return _invoke(response, lambda: service.knowledge_at(project_id, query), project=True)

    def _tagged[T: (Proposition, Stance)](response: Response, item: T) -> T:
        response.headers["ETag"] = format_strong_etag(item.version)
        return item

    @router.post(knowledge + "/propositions", response_model=Proposition, status_code=201)
    def create_proposition(
        project_id: str,
        payload: SaveProposition,
        response: Response,
        request: Request,
        _json: Json,
    ) -> Proposition:
        service = get_knowledge_service(request)
        return _tagged(
            response,
            _invoke(
                response,
                lambda: service.save_proposition(project_id, None, payload, 0),
                project=True,
            ),
        )

    @router.put(knowledge + "/propositions/{proposition_id}", response_model=Proposition)
    def update_proposition(
        project_id: str,
        proposition_id: str,
        payload: SaveProposition,
        response: Response,
        request: Request,
        _json: Json,
        version: Annotated[int, Depends(get_if_match_version)],
    ) -> Proposition:
        service = get_knowledge_service(request)
        return _tagged(
            response,
            _invoke(
                response,
                lambda: service.save_proposition(project_id, proposition_id, payload, version),
                project=True,
            ),
        )

    @router.post(knowledge + "/stances", response_model=Stance, status_code=201)
    def create_stance(
        project_id: str,
        payload: SaveStance,
        response: Response,
        request: Request,
        _json: Json,
    ) -> Stance:
        service = get_knowledge_service(request)
        return _tagged(
            response,
            _invoke(
                response, lambda: service.save_stance(project_id, None, payload, 0), project=True
            ),
        )

    @router.put(knowledge + "/stances/{stance_id}", response_model=Stance)
    def update_stance(
        project_id: str,
        stance_id: str,
        payload: SaveStance,
        response: Response,
        request: Request,
        _json: Json,
        version: Annotated[int, Depends(get_if_match_version)],
    ) -> Stance:
        service = get_knowledge_service(request)
        return _tagged(
            response,
            _invoke(
                response,
                lambda: service.save_stance(project_id, stance_id, payload, version),
                project=True,
            ),
        )

    @router.get(
        knowledge + "/propositions/{proposition_id}/revisions", response_model=KnowledgeHistory
    )
    def proposition_history(
        project_id: str, proposition_id: str, response: Response, request: Request
    ) -> KnowledgeHistory:
        service = get_knowledge_service(request)
        return _invoke(
            response,
            lambda: service.history(project_id, "proposition", proposition_id),
            project=True,
        )

    @router.get(knowledge + "/stances/{stance_id}/revisions", response_model=KnowledgeHistory)
    def stance_history(
        project_id: str, stance_id: str, response: Response, request: Request
    ) -> KnowledgeHistory:
        service = get_knowledge_service(request)
        return _invoke(
            response, lambda: service.history(project_id, "stance", stance_id), project=True
        )

    situation = project + "/character-situation"
    traits = project + "/character-traits/{character_id}"

    @router.get(situation, response_model=CharacterSituation)
    def character_situation(
        project_id: str,
        response: Response,
        service: Situations,
        query: Annotated[SituationQuery, Depends(get_situation_query)],
    ) -> CharacterSituation:
        # Read-only and model-free: cut by story time; unordered items come back "unknown".
        return _invoke(
            response, lambda: service.character_situation_at(project_id, query), project=True
        )

    @router.get(traits, response_model=TraitsView)
    def character_traits(
        project_id: str, character_id: str, response: Response, service: Situations
    ) -> TraitsView:
        view = _invoke(response, lambda: service.traits(project_id, character_id), project=True)
        if view.traits is not None:
            response.headers["ETag"] = format_strong_etag(view.traits.version)
        return view

    @router.post(traits, response_model=CharacterTraits, status_code=201)
    def create_character_traits(
        project_id: str,
        character_id: str,
        payload: SaveTraits,
        response: Response,
        service: Situations,
        _json: Json,
    ) -> CharacterTraits:
        saved = _invoke(
            response,
            lambda: service.save_traits(project_id, character_id, payload, 0),
            project=True,
        )
        response.headers["ETag"] = format_strong_etag(saved.version)
        return saved

    @router.put(traits, response_model=CharacterTraits)
    def update_character_traits(
        project_id: str,
        character_id: str,
        payload: SaveTraits,
        response: Response,
        service: Situations,
        _json: Json,
        version: Annotated[int, Depends(get_if_match_version)],
    ) -> CharacterTraits:
        saved = _invoke(
            response,
            lambda: service.save_traits(project_id, character_id, payload, version),
            project=True,
        )
        response.headers["ETag"] = format_strong_etag(saved.version)
        return saved

    @router.get(traits + "/revisions", response_model=TraitsHistory)
    def character_traits_history(
        project_id: str, character_id: str, response: Response, service: Situations
    ) -> TraitsHistory:
        return _invoke(
            response, lambda: service.traits_history(project_id, character_id), project=True
        )

    # ------------------------------------------------------------ P1-04 retrieval terms

    entities = project + "/story-entities"

    @router.get(entities, response_model=EntityList)
    def story_entities(project_id: str, response: Response, service: Materials) -> EntityList:
        return _invoke(response, lambda: service.list_entities(project_id), project=True)

    @router.post(entities, response_model=StoryEntity, status_code=201)
    def create_story_entity(
        project_id: str,
        payload: SaveEntity,
        response: Response,
        service: Materials,
        _json: Json,
    ) -> StoryEntity:
        saved = _invoke(
            response, lambda: service.save_entity(project_id, None, payload, 0), project=True
        )
        response.headers["ETag"] = format_strong_etag(saved.version)
        return saved

    @router.put(entities + "/{entity_id}", response_model=StoryEntity)
    def update_story_entity(
        project_id: str,
        entity_id: str,
        payload: SaveEntity,
        response: Response,
        service: Materials,
        _json: Json,
        version: Annotated[int, Depends(get_if_match_version)],
    ) -> StoryEntity:
        saved = _invoke(
            response,
            lambda: service.save_entity(project_id, entity_id, payload, version),
            project=True,
        )
        response.headers["ETag"] = format_strong_etag(saved.version)
        return saved

    @router.get(entities + "/{entity_id}/revisions", response_model=EntityHistory)
    def story_entity_history(
        project_id: str, entity_id: str, response: Response, service: Materials
    ) -> EntityHistory:
        return _invoke(
            response, lambda: service.entity_history(project_id, entity_id), project=True
        )

    simulations = project + "/story-simulations"

    def _simulation_tag(response: Response, view: SimulationView) -> SimulationView:
        response.headers["ETag"] = format_strong_etag(view.version)
        return view

    @router.get(simulations, response_model=SimulationList)
    def list_simulations(
        project_id: str,
        response: Response,
        service: Simulations,
        chapter_id: Annotated[str | None, Depends(get_simulation_query)],
    ) -> SimulationList:
        return _invoke(
            response, lambda: service.list_simulations(project_id, chapter_id), project=True
        )

    @router.post(simulations, response_model=SimulationView, status_code=201)
    def prepare_simulation(
        project_id: str,
        payload: PrepareSimulation,
        response: Response,
        service: Simulations,
        _json: Json,
    ) -> SimulationView:
        # Selects each character's reachable material and freezes the request; no model.
        view = _invoke(response, lambda: service.prepare(project_id, payload), project=True)
        return _simulation_tag(response, view)

    @router.get(simulations + "/{simulation_id}", response_model=SimulationView)
    def get_simulation(
        project_id: str, simulation_id: str, response: Response, service: Simulations
    ) -> SimulationView:
        view = _invoke(response, lambda: service.get(project_id, simulation_id), project=True)
        return _simulation_tag(response, view)

    @router.get(simulations + "/{simulation_id}/estimate", response_model=SendEstimate)
    def estimate_simulation(
        project_id: str, simulation_id: str, response: Response, service: Simulations
    ) -> SendEstimate:
        return _invoke(response, lambda: service.estimate(project_id, simulation_id), project=True)

    @router.post(simulations + "/{simulation_id}/send", response_model=SimulationView)
    def send_simulation(
        project_id: str,
        simulation_id: str,
        payload: SendSimulation,
        response: Response,
        service: Simulations,
        _json: Json,
        version: IfMatch,
    ) -> SimulationView:
        view = _invoke(
            response,
            lambda: service.send(project_id, simulation_id, version, payload.cloud_consent),
            project=True,
        )
        return _simulation_tag(response, view)

    @router.put(simulations + "/{simulation_id}/review", response_model=SimulationView)
    def review_simulation(
        project_id: str,
        simulation_id: str,
        payload: AuthorReview,
        response: Response,
        service: Simulations,
        _json: Json,
        version: IfMatch,
    ) -> SimulationView:
        # The author's edits, merges, discards and anomalies; writes no story data.
        view = _invoke(
            response,
            lambda: service.review(project_id, simulation_id, version, payload),
            project=True,
        )
        return _simulation_tag(response, view)

    @router.post(simulations + "/{simulation_id}/adopt", response_model=SimulationView)
    def adopt_simulation(
        project_id: str,
        simulation_id: str,
        payload: AdoptChoice,
        response: Response,
        service: Simulations,
        _json: Json,
        version: IfMatch,
    ) -> SimulationView:
        # Writes only the chosen option into the chosen scene's goal (a plan revision).
        view = _invoke(
            response,
            lambda: service.adopt(
                project_id,
                simulation_id,
                version,
                payload.choice,
                payload.scene_id,
                payload.scene_version,
            ),
            project=True,
        )
        return _simulation_tag(response, view)

    @router.post(chapter + "/material-selection/preview", response_model=SelectionPreview)
    def material_selection_preview(
        chapter_id: str,
        payload: SelectionPreviewInput,
        response: Response,
        service: Materials,
        _json: Json,
    ) -> SelectionPreview:
        # Read-only and model-free: the selection a preparation would freeze, and why a
        # preparation would be refused (budget conflict, blocked pin).
        return _invoke(response, lambda: service.preview(chapter_id, payload))

    # ------------------------------------------------------------ P1-06 whole book

    @router.get(project + "/book-plan", response_model=BookPlanBoard)
    def book_plan(
        project_id: str,
        response: Response,
        service: BookPlans,
        dormant_after: Annotated[int, Depends(get_board_query)],
    ) -> BookPlanBoard:
        # Read-only and model-free: lines and stages, agendas, turns, dormancy, decisions.
        return _invoke(response, lambda: service.board(project_id, dormant_after), project=True)

    @router.get(project + "/book-plan/impact", response_model=ImpactPreview)
    def book_plan_impact(
        project_id: str,
        response: Response,
        service: BookPlans,
        key: Annotated[str, Depends(get_impact_query)],
    ) -> ImpactPreview:
        return _invoke(response, lambda: service.impact(project_id, key), project=True)

    agendas = project + "/story-agendas"

    @router.post(agendas, response_model=StoryAgenda, status_code=201)
    def create_agenda(
        project_id: str, payload: SaveAgenda, response: Response, service: BookPlans, _json: Json
    ) -> StoryAgenda:
        saved = _invoke(
            response, lambda: service.save_agenda(project_id, None, payload, 0), project=True
        )
        response.headers["ETag"] = format_strong_etag(saved.version)
        return saved

    @router.put(agendas + "/{agenda_id}", response_model=StoryAgenda)
    def update_agenda(
        project_id: str,
        agenda_id: str,
        payload: SaveAgenda,
        response: Response,
        service: BookPlans,
        _json: Json,
        version: IfMatch,
    ) -> StoryAgenda:
        saved = _invoke(
            response,
            lambda: service.save_agenda(project_id, agenda_id, payload, version),
            project=True,
        )
        response.headers["ETag"] = format_strong_etag(saved.version)
        return saved

    @router.get(agendas + "/{agenda_id}/revisions", response_model=AgendaHistory)
    def agenda_history(
        project_id: str, agenda_id: str, response: Response, service: BookPlans
    ) -> AgendaHistory:
        return _invoke(
            response, lambda: service.agenda_history(project_id, agenda_id), project=True
        )

    @router.post(project + "/plot-threads/{thread_id}/dispositions", response_model=Thread)
    def dispose_thread(
        project_id: str,
        thread_id: str,
        payload: DisposeThread,
        response: Response,
        service: Service,
        _json: Json,
        version: IfMatch,
    ) -> Thread:
        # Delay, transform, partially pay off, pay off or abandon, always with a reason.
        saved = _invoke(
            response,
            lambda: service.dispose_thread(project_id, thread_id, version, payload),
            project=True,
        )
        response.headers["ETag"] = format_strong_etag(saved.version)
        return saved

    blueprints = project + "/book-blueprints"

    def _blueprint_tag(response: Response, view: BlueprintView) -> BlueprintView:
        response.headers["ETag"] = format_strong_etag(view.version)
        return view

    @router.get(blueprints, response_model=BlueprintList)
    def list_blueprints(project_id: str, response: Response, service: Blueprints) -> BlueprintList:
        return _invoke(response, lambda: service.list_blueprints(project_id), project=True)

    @router.post(blueprints, response_model=BlueprintView, status_code=201)
    def prepare_blueprint(
        project_id: str,
        payload: PrepareBlueprint,
        response: Response,
        service: Blueprints,
        _json: Json,
    ) -> BlueprintView:
        # Freezes one idea or the chosen chapters; no model request.
        view = _invoke(response, lambda: service.prepare(project_id, payload), project=True)
        return _blueprint_tag(response, view)

    @router.get(blueprints + "/{blueprint_id}", response_model=BlueprintView)
    def get_blueprint(
        project_id: str, blueprint_id: str, response: Response, service: Blueprints
    ) -> BlueprintView:
        view = _invoke(response, lambda: service.get(project_id, blueprint_id), project=True)
        return _blueprint_tag(response, view)

    @router.get(blueprints + "/{blueprint_id}/estimate", response_model=SendEstimate)
    def estimate_blueprint(
        project_id: str, blueprint_id: str, response: Response, service: Blueprints
    ) -> SendEstimate:
        return _invoke(response, lambda: service.estimate(project_id, blueprint_id), project=True)

    @router.post(blueprints + "/{blueprint_id}/send", response_model=BlueprintView)
    def send_blueprint(
        project_id: str,
        blueprint_id: str,
        payload: SendBlueprint,
        response: Response,
        service: Blueprints,
        _json: Json,
        version: IfMatch,
    ) -> BlueprintView:
        view = _invoke(
            response,
            lambda: service.send(project_id, blueprint_id, version, payload.cloud_consent),
            project=True,
        )
        return _blueprint_tag(response, view)

    @router.post(blueprints + "/{blueprint_id}/adopt", response_model=BlueprintView)
    def adopt_blueprint(
        project_id: str,
        blueprint_id: str,
        payload: AdoptBlueprint,
        response: Response,
        service: Blueprints,
        _json: Json,
        version: IfMatch,
    ) -> BlueprintView:
        # Writes only the selected cards; endings become options, never the outcome.
        view = _invoke(
            response,
            lambda: service.adopt(project_id, blueprint_id, version, payload),
            project=True,
        )
        return _blueprint_tag(response, view)

    # ------------------------------------------------------------ P1-07 closure and review

    closures = project + "/story-closures"

    def _closure_tag(response: Response, view: ClosureView) -> ClosureView:
        response.headers["ETag"] = format_strong_etag(view.version)
        return view

    @router.get(closures, response_model=ClosureList)
    def list_closures(
        project_id: str,
        response: Response,
        service: Closures,
        chapter_id: Annotated[str | None, Depends(get_closure_query)],
    ) -> ClosureList:
        return _invoke(
            response, lambda: service.list_closures(project_id, chapter_id), project=True
        )

    @router.post(closures, response_model=ClosureView, status_code=201)
    def prepare_closure(
        project_id: str,
        payload: PrepareClosure,
        response: Response,
        service: Closures,
        _json: Json,
    ) -> ClosureView:
        # Freezes the selected chapter text or the current child summaries; no model request.
        view = _invoke(response, lambda: service.prepare(project_id, payload), project=True)
        return _closure_tag(response, view)

    @router.get(closures + "/{closure_id}", response_model=ClosureView)
    def get_closure(
        project_id: str, closure_id: str, response: Response, service: Closures
    ) -> ClosureView:
        view = _invoke(response, lambda: service.get(project_id, closure_id), project=True)
        return _closure_tag(response, view)

    @router.get(closures + "/{closure_id}/estimate", response_model=SendEstimate)
    def estimate_closure(
        project_id: str, closure_id: str, response: Response, service: Closures
    ) -> SendEstimate:
        return _invoke(response, lambda: service.estimate(project_id, closure_id), project=True)

    @router.post(closures + "/{closure_id}/send", response_model=ClosureView)
    def send_closure(
        project_id: str,
        closure_id: str,
        payload: SendClosure,
        response: Response,
        service: Closures,
        _json: Json,
        version: IfMatch,
    ) -> ClosureView:
        view = _invoke(
            response,
            lambda: service.send(project_id, closure_id, version, payload.cloud_consent),
            project=True,
        )
        return _closure_tag(response, view)

    @router.post(closures + "/{closure_id}/adopt", response_model=ClosureView)
    def adopt_closure(
        project_id: str,
        closure_id: str,
        payload: AdoptClosure,
        response: Response,
        service: Closures,
        _json: Json,
        version: IfMatch,
    ) -> ClosureView:
        # Writes only the selected cards; manuscript text is never written here.
        view = _invoke(
            response,
            lambda: service.adopt(project_id, closure_id, version, payload),
            project=True,
        )
        return _closure_tag(response, view)

    summaries = project + "/story-summaries"

    @router.get(summaries, response_model=SummaryBoard)
    def summary_board(project_id: str, response: Response, service: Closures) -> SummaryBoard:
        return _invoke(response, lambda: service.board(project_id), project=True)

    @router.put(summaries + "/{summary_id}", response_model=StorySummary)
    def edit_summary(
        project_id: str,
        summary_id: str,
        payload: EditSummary,
        response: Response,
        service: Closures,
        _json: Json,
        version: IfMatch,
    ) -> StorySummary:
        saved = _invoke(
            response,
            lambda: service.edit_summary(project_id, summary_id, version, payload),
            project=True,
        )
        response.headers["ETag"] = format_strong_etag(saved.version)
        return saved

    @router.get(summaries + "/{summary_id}/revisions", response_model=SummaryHistory)
    def summary_history(
        project_id: str, summary_id: str, response: Response, service: Closures
    ) -> SummaryHistory:
        return _invoke(
            response, lambda: service.summary_history(project_id, summary_id), project=True
        )

    @router.get(project + "/story-impact", response_model=ImpactReport)
    def story_impact(
        project_id: str,
        response: Response,
        service: Impacts,
        key: Annotated[str, Depends(get_story_impact_query)],
    ) -> ImpactReport:
        # Read-only and model-free: stale citations apart from possible effects.
        return _invoke(response, lambda: service.report(project_id, key), project=True)

    @router.post(project + "/story-impact/reviews", response_model=ImpactReport, status_code=201)
    def record_impact_review(
        project_id: str,
        payload: RecordReview,
        response: Response,
        service: Impacts,
        _json: Json,
    ) -> ImpactReport:
        # Keep / add setup (planned thread) / local rewrite; never rewrites later text.
        return _invoke(response, lambda: service.record(project_id, payload), project=True)

    return router
