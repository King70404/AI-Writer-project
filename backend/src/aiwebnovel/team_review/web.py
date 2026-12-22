"""P2-01 review target HTTP boundary: shared session, CSRF and JSON rules; no model calls."""

from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from aiwebnovel.ai_writing.web import map_error, require_json
from aiwebnovel.core.errors import AppError
from aiwebnovel.domain.errors import DomainError
from aiwebnovel.project.errors import ProjectNotFound
from aiwebnovel.story_memory.web import get_memory_service
from aiwebnovel.team_review.target_models import (
    FreezeTarget,
    ReviewTargetChanged,
    ReviewTargetInvalid,
    ReviewTargetList,
    ReviewTargetNotFound,
    ReviewTargetView,
    TargetOptions,
)
from aiwebnovel.team_review.target_service import ReviewTargetService


def get_target_service(request: Request) -> ReviewTargetService:
    service = getattr(get_memory_service(request), "review_targets", None)
    if not isinstance(service, ReviewTargetService):
        raise AppError(
            code="REVIEW_TARGET_UNAVAILABLE",
            message="Review targets are unavailable.",
            status_code=503,
        )
    return service


def _invoke[T](response: Response, action: Callable[[], T]) -> T:
    response.headers["Cache-Control"] = "no-store"
    try:
        return action()
    except ProjectNotFound:
        raise AppError(
            code="PROJECT_NOT_FOUND", message="Project not found.", status_code=404
        ) from None
    except ReviewTargetChanged as error:
        raise AppError(
            code="REVIEW_TARGET_CHANGED",
            message=error.message,
            status_code=409,
            details={"reasons": list(error.reasons)[:20]},
        ) from None
    except ReviewTargetInvalid as error:
        raise AppError(
            code="REVIEW_TARGET_INVALID", message=error.message, status_code=422
        ) from None
    except ReviewTargetNotFound as error:
        raise AppError(
            code="REVIEW_TARGET_NOT_FOUND", message=error.message, status_code=404
        ) from None
    except DomainError as error:
        raise map_error(error) from None


Service = Annotated[ReviewTargetService, Depends(get_target_service)]
Json = Annotated[None, Depends(require_json)]


def create_review_target_router(*, api_prefix: str) -> APIRouter:
    router = APIRouter(
        prefix=api_prefix + "/chapters/{chapter_id}/review-targets", tags=["Team Review"]
    )

    @router.get("/options", response_model=TargetOptions)
    def options(chapter_id: str, response: Response, service: Service) -> TargetOptions:
        return _invoke(response, lambda: service.options(chapter_id))

    @router.get("", response_model=ReviewTargetList)
    def listing(chapter_id: str, response: Response, service: Service) -> ReviewTargetList:
        return _invoke(response, lambda: service.list(chapter_id))

    @router.post("", response_model=ReviewTargetView, status_code=201)
    def freeze(
        chapter_id: str, payload: FreezeTarget, response: Response, service: Service, _json: Json
    ) -> ReviewTargetView:
        target, created = _invoke(response, lambda: service.freeze(chapter_id, payload))
        if not created:
            # The same snapshot already exists: every reviewer shares that target.
            response.status_code = 200
        return target

    @router.get("/{target_id}", response_model=ReviewTargetView)
    def detail(
        chapter_id: str, target_id: str, response: Response, service: Service
    ) -> ReviewTargetView:
        return _invoke(response, lambda: service.get(chapter_id, target_id))

    return router
