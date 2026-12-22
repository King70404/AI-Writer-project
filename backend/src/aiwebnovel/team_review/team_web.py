"""P2-02 team task HTTP boundary: shared session, CSRF, JSON, If-Match and idempotency keys.

Only ``.../send`` can make a model request, and only one per call, for one role, under one
author permission. Every other operation reads or records without calling a model.
"""

from collections.abc import Callable
from typing import TYPE_CHECKING, Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request, Response

from aiwebnovel.ai_writing.web import map_error, require_json
from aiwebnovel.api.etags import format_strong_etag
from aiwebnovel.core.errors import AppError
from aiwebnovel.domain.concurrency import ConcurrencyVersion
from aiwebnovel.domain.errors import DomainError
from aiwebnovel.novel_structure.web.dependencies import get_required_version
from aiwebnovel.project.errors import ProjectNotFound
from aiwebnovel.story_memory.models import (
    MemoryConflict,
    MemoryConsentRequired,
    MemoryInvalid,
    MemoryNotFound,
)
from aiwebnovel.story_memory.web import get_memory_service
from aiwebnovel.team_review.reviewer_models import TeamReviewConflict, TeamReviewNotFound
from aiwebnovel.team_review.roles import TeamRoleUnavailable
from aiwebnovel.team_review.target_models import ReviewTargetNotFound
from aiwebnovel.team_review.team_models import (
    CreateTeamTask,
    PrepareRole,
    ReuseRole,
    SendRole,
    Strict,
    TeamBudgetInsufficient,
    TeamConsentRequired,
    TeamEstimateChanged,
    TeamModelChanged,
    TeamOptions,
    TeamRolesMissing,
    TeamTaskConflict,
    TeamTaskInvalid,
    TeamTaskList,
    TeamTaskNotFound,
    TeamTaskView,
)

if TYPE_CHECKING:
    from aiwebnovel.team_review.team_service import TeamTaskService


class NoBody(Strict):
    pass


def get_team_service(request: Request) -> "TeamTaskService":
    from aiwebnovel.team_review.team_service import TeamTaskService

    service = getattr(get_memory_service(request), "team_tasks", None)
    if not isinstance(service, TeamTaskService):
        raise AppError(
            code="TEAM_TASK_UNAVAILABLE", message="Team tasks are unavailable.", status_code=503
        )
    return service


def _error(error: DomainError) -> AppError:
    if isinstance(error, TeamTaskConflict):
        return AppError(
            code="TEAM_TASK_CONFLICT",
            message=error.message,
            status_code=409,
            details={"reasons": list(error.reasons)[:20]},
        )
    if isinstance(error, TeamReviewConflict):
        return AppError(
            code="TEAM_REVIEW_CONFLICT",
            message=error.message,
            status_code=409,
            details={"reasons": list(error.reasons)[:20]},
        )
    if isinstance(error, TeamRolesMissing):
        return AppError(
            code="TEAM_ROLE_UNAVAILABLE",
            message=error.message,
            status_code=422,
            details={"missing": list(error.missing)},
        )
    if isinstance(error, TeamModelChanged):
        return AppError(
            code="TEAM_ROLE_MODEL_CHANGED",
            message=error.message,
            status_code=409,
            details={"before": error.before, "after": error.after},
        )
    if isinstance(error, TeamBudgetInsufficient):
        return AppError(
            code="TEAM_BUDGET_INSUFFICIENT",
            message=error.message,
            status_code=409,
            details=error.details,
        )
    if isinstance(error, TeamEstimateChanged):
        return AppError(
            code="TEAM_ESTIMATE_CHANGED",
            message=error.message,
            status_code=409,
            details=error.details,
        )
    simple: dict[type[DomainError], tuple[int, str]] = {
        TeamTaskInvalid: (422, "TEAM_TASK_INVALID"),
        TeamTaskNotFound: (404, "TEAM_TASK_NOT_FOUND"),
        TeamConsentRequired: (403, "TEAM_CLOUD_CONSENT_REQUIRED"),
        TeamRoleUnavailable: (422, "TEAM_ROLE_UNAVAILABLE"),
        TeamReviewNotFound: (404, "TEAM_REVIEW_NOT_FOUND"),
        ReviewTargetNotFound: (404, "REVIEW_TARGET_NOT_FOUND"),
        MemoryConflict: (409, "MEMORY_CONFLICT"),
        MemoryInvalid: (422, "MEMORY_INVALID"),
        MemoryNotFound: (404, "MEMORY_NOT_FOUND"),
        MemoryConsentRequired: (403, "MEMORY_CONSENT_REQUIRED"),
    }
    if type(error) in simple:
        status, code = simple[type(error)]
        return AppError(code=code, message=error.message, status_code=status)
    return map_error(error)


def _invoke[T](response: Response, action: Callable[[], T]) -> T:
    response.headers["Cache-Control"] = "no-store"
    try:
        result = action()
    except ProjectNotFound:
        raise AppError(
            code="PROJECT_NOT_FOUND", message="Project not found.", status_code=404
        ) from None
    except DomainError as error:
        raise _error(error) from None
    view = result[0] if isinstance(result, tuple) else result
    if isinstance(view, TeamTaskView):
        response.headers["ETag"] = format_strong_etag(view.version)
    return result


if TYPE_CHECKING:
    Service = Annotated[TeamTaskService, Depends(get_team_service)]
else:
    Service = Annotated[Any, Depends(get_team_service)]
Json = Annotated[None, Depends(require_json)]
Version = Annotated[ConcurrencyVersion, Depends(get_required_version)]


def create_team_task_router(*, api_prefix: str) -> APIRouter:
    router = APIRouter(
        prefix=api_prefix + "/chapters/{chapter_id}/team-tasks", tags=["Team Review"]
    )

    @router.get("/options", response_model=TeamOptions)
    def options(chapter_id: str, response: Response, service: Service) -> TeamOptions:
        return _invoke(response, lambda: service.options(chapter_id))

    @router.get("", response_model=TeamTaskList)
    def listing(chapter_id: str, response: Response, service: Service) -> TeamTaskList:
        return _invoke(response, lambda: service.list_tasks(chapter_id))

    @router.post("", response_model=TeamTaskView, status_code=201)
    def create(
        chapter_id: str,
        payload: CreateTeamTask,
        response: Response,
        service: Service,
        _json: Json,
    ) -> TeamTaskView:
        view, created = _invoke(response, lambda: service.create(chapter_id, payload))
        if not created:
            # The same idempotency key and request: the task already exists.
            response.status_code = 200
        return view

    @router.get("/{task_id}", response_model=TeamTaskView)
    def detail(chapter_id: str, task_id: str, response: Response, service: Service) -> TeamTaskView:
        return _invoke(response, lambda: service.get(chapter_id, task_id))

    @router.post("/{task_id}/{action}", response_model=TeamTaskView)
    def change(
        chapter_id: str,
        task_id: str,
        action: Literal["pause", "resume", "cancel"],
        _payload: NoBody,
        version: Version,
        response: Response,
        service: Service,
        _json: Json,
    ) -> TeamTaskView:
        return _invoke(response, lambda: service.change(chapter_id, task_id, action, int(version)))

    @router.post("/{task_id}/roles/{role_key}/prepare", response_model=TeamTaskView)
    def prepare(
        chapter_id: str,
        task_id: str,
        role_key: str,
        payload: PrepareRole,
        version: Version,
        response: Response,
        service: Service,
        _json: Json,
    ) -> TeamTaskView:
        return _invoke(
            response,
            lambda: service.prepare(chapter_id, task_id, role_key, int(version), payload),
        )

    @router.post("/{task_id}/roles/{role_key}/reuse", response_model=TeamTaskView)
    def reuse(
        chapter_id: str,
        task_id: str,
        role_key: str,
        payload: ReuseRole,
        version: Version,
        response: Response,
        service: Service,
        _json: Json,
    ) -> TeamTaskView:
        return _invoke(
            response, lambda: service.reuse(chapter_id, task_id, role_key, int(version), payload)
        )

    @router.post("/{task_id}/roles/{role_key}/send", response_model=TeamTaskView)
    def send(
        chapter_id: str,
        task_id: str,
        role_key: str,
        payload: SendRole,
        response: Response,
        service: Service,
        _json: Json,
    ) -> TeamTaskView:
        return _invoke(response, lambda: service.send(chapter_id, task_id, role_key, payload))

    return router
