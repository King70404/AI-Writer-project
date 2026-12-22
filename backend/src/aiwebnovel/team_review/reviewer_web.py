"""P2-04 reviewer record HTTP boundary: read only, no model request, never cached."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from aiwebnovel.core.errors import AppError
from aiwebnovel.domain.errors import DomainError
from aiwebnovel.project.errors import ProjectNotFound
from aiwebnovel.story_memory.web import get_memory_service
from aiwebnovel.team_review.reviewer_models import TeamReviewNotFound, TeamReviewView
from aiwebnovel.team_review.reviewer_service import TeamReviewerService


def get_reviewer_service(request: Request) -> TeamReviewerService:
    service = getattr(get_memory_service(request), "team_reviews", None)
    if not isinstance(service, TeamReviewerService):
        raise AppError(
            code="TEAM_REVIEW_UNAVAILABLE", message="Team reviews are unavailable.", status_code=503
        )
    return service


Service = Annotated[TeamReviewerService, Depends(get_reviewer_service)]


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
