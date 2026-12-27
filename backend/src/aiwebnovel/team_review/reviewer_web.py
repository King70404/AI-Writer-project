"""P2-04/P2-05 reviewer and chief editor records over HTTP: read only, never cached."""

from typing import TYPE_CHECKING, Annotated, Any

from fastapi import APIRouter, Depends, Request, Response

from aiwebnovel.core.errors import AppError
from aiwebnovel.domain.errors import DomainError
from aiwebnovel.project.errors import ProjectNotFound
from aiwebnovel.story_memory.web import get_memory_service
from aiwebnovel.team_review.chief_models import ChiefRulingView
from aiwebnovel.team_review.reviewer_models import TeamReviewNotFound, TeamReviewView

if TYPE_CHECKING:
    from aiwebnovel.team_review.chief_editor_service import ChiefEditorService
    from aiwebnovel.team_review.reviewer_service import TeamReviewerService


def get_reviewer_service(request: Request) -> "TeamReviewerService":
    from aiwebnovel.team_review.reviewer_service import TeamReviewerService

    service = getattr(get_memory_service(request), "team_reviews", None)
    if not isinstance(service, TeamReviewerService):
        raise AppError(
            code="TEAM_REVIEW_UNAVAILABLE", message="Team reviews are unavailable.", status_code=503
        )
    return service


if TYPE_CHECKING:
    Service = Annotated[TeamReviewerService, Depends(get_reviewer_service)]
else:
    Service = Annotated[Any, Depends(get_reviewer_service)]


def create_team_review_router(*, api_prefix: str) -> APIRouter:
    router = APIRouter(
        prefix=api_prefix + "/chapters/{chapter_id}/team-reviews", tags=["Team Review"]
    )

    @router.get("/{review_id}", response_model=TeamReviewView)
    def detail(
        chapter_id: str, review_id: str, response: Response, service: Service
    ) -> TeamReviewView:
        response.headers["Cache-Control"] = "no-store"
        try:
            return service.view(chapter_id, review_id)
        except (TeamReviewNotFound, ProjectNotFound):
            raise AppError(
                code="TEAM_REVIEW_NOT_FOUND",
                message="The team review record is unavailable.",
                status_code=404,
            ) from None
        except DomainError as error:
            raise AppError(
                code="TEAM_REVIEW_INVALID", message=error.message, status_code=422
            ) from None

    return router


def get_chief_editor(request: Request) -> "ChiefEditorService":
    from aiwebnovel.team_review.chief_editor_service import ChiefEditorService

    service = getattr(get_memory_service(request), "chief_editor", None)
    if not isinstance(service, ChiefEditorService):
        raise AppError(
            code="TEAM_REVIEW_UNAVAILABLE", message="Team reviews are unavailable.", status_code=503
        )
    return service


if TYPE_CHECKING:
    Chief = Annotated[ChiefEditorService, Depends(get_chief_editor)]
else:
    Chief = Annotated[Any, Depends(get_chief_editor)]


def create_chief_ruling_router(*, api_prefix: str) -> APIRouter:
    """P2-05: read one chief editor ruling (read only, no model request, never cached)."""
    router = APIRouter(
        prefix=api_prefix + "/chapters/{chapter_id}/chief-rulings", tags=["Team Review"]
    )

    @router.get("/{ruling_id}", response_model=ChiefRulingView)
    def detail(
        chapter_id: str, ruling_id: str, response: Response, service: Chief
    ) -> ChiefRulingView:
        response.headers["Cache-Control"] = "no-store"
        try:
            return service.ruling_view(chapter_id, ruling_id)
        except (TeamReviewNotFound, ProjectNotFound):
            raise AppError(
                code="TEAM_REVIEW_NOT_FOUND",
                message="The chief editor ruling is unavailable.",
                status_code=404,
            ) from None
        except DomainError as error:
            raise AppError(
                code="TEAM_REVIEW_INVALID", message=error.message, status_code=422
            ) from None

    return router
