"""P2-06 revision cycle HTTP boundary: read the cycle, start a round, record author choices.

None of these calls a model. Starting a round only appends the round's roles; each of its
requests is sent through ``team-tasks/{id}/roles/{key}/send`` under its own permission.
Both writes need CSRF, JSON and ``If-Match`` with the team task version.
"""

from collections.abc import Callable
from typing import TYPE_CHECKING, Annotated, Any

from fastapi import APIRouter, Depends, Request, Response

from aiwebnovel.ai_writing.web import require_json
from aiwebnovel.api.etags import format_strong_etag
from aiwebnovel.core.errors import AppError
from aiwebnovel.domain.concurrency import ConcurrencyVersion
from aiwebnovel.domain.errors import DomainError
from aiwebnovel.novel_structure.web.dependencies import get_required_version
from aiwebnovel.project.errors import ProjectNotFound
from aiwebnovel.story_memory.web import get_memory_service
from aiwebnovel.team_review.revision_models import AuthorDecision, RevisionCycleView, StartRound
from aiwebnovel.team_review.team_web import _error

if TYPE_CHECKING:
    from aiwebnovel.team_review.revision_cycle import RevisionCycleService


def get_revision_service(request: Request) -> "RevisionCycleService":
    from aiwebnovel.team_review.revision_cycle import RevisionCycleService

    service = getattr(get_memory_service(request), "revision_cycle", None)
    if not isinstance(service, RevisionCycleService):
        raise AppError(
            code="TEAM_TASK_UNAVAILABLE", message="Team tasks are unavailable.", status_code=503
        )
    return service


def _invoke(response: Response, action: Callable[[], RevisionCycleView]) -> RevisionCycleView:
    response.headers["Cache-Control"] = "no-store"
    try:
        view = action()
    except ProjectNotFound:
        raise AppError(
            code="PROJECT_NOT_FOUND", message="Project not found.", status_code=404
        ) from None
    except DomainError as error:
        raise _error(error) from None
    response.headers["ETag"] = format_strong_etag(view.task_version)
    return view


if TYPE_CHECKING:
    Service = Annotated[RevisionCycleService, Depends(get_revision_service)]
else:
    Service = Annotated[Any, Depends(get_revision_service)]
Json = Annotated[None, Depends(require_json)]
Version = Annotated[ConcurrencyVersion, Depends(get_required_version)]


def create_revision_router(*, api_prefix: str) -> APIRouter:
    router = APIRouter(
        prefix=api_prefix + "/chapters/{chapter_id}/team-tasks/{task_id}/revision",
        tags=["Team Review"],
    )

    @router.get("", response_model=RevisionCycleView)
    def cycle(
        chapter_id: str, task_id: str, response: Response, service: Service
    ) -> RevisionCycleView:
        return _invoke(response, lambda: service.view(chapter_id, task_id))

    @router.post("/rounds", response_model=RevisionCycleView)
    def start(
        chapter_id: str,
        task_id: str,
        payload: StartRound,
        version: Version,
        response: Response,
        service: Service,
        _json: Json,
    ) -> RevisionCycleView:
        return _invoke(
            response, lambda: service.start_round(chapter_id, task_id, int(version), payload)
        )

    @router.post("/decisions", response_model=RevisionCycleView)
    def decide(
        chapter_id: str,
        task_id: str,
        payload: AuthorDecision,
        version: Version,
        response: Response,
        service: Service,
        _json: Json,
    ) -> RevisionCycleView:
        return _invoke(response, lambda: service.decide(chapter_id, task_id, int(version), payload))

    return router
