"""P3-05 routes: adopted-edit records, author classification, preference suggestions."""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from aiwebnovel.ai_writing.web import require_json
from aiwebnovel.core.errors import AppError
from aiwebnovel.writing_studio.application.author_edit_service import AuthorEditService
from aiwebnovel.writing_studio.web import _invoke, get_writing_studio

Body = dict[str, Any]


class StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Classify(StrictRequest):
    expected_version: int = Field(ge=1)
    category: Literal[
        "correction", "plot_change", "character_voice", "pacing", "aesthetic", "unspecified"
    ]
    character_name: str | None = Field(default=None, max_length=60)


class Decide(StrictRequest):
    pattern: str = Field(min_length=1, max_length=60, pattern=r"^[a-z_]+$")
    scope_kind: Literal["character", "book"]
    scope_value: str = Field(default="", max_length=120)
    decision: Literal["confirm", "dismiss"]
    evidence_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    idempotency_key: str = Field(min_length=8, max_length=100, pattern=r"^[A-Za-z0-9_.:-]+$")


class Versioned(StrictRequest):
    expected_version: int = Field(ge=1)


def get_author_edits(request: Request) -> AuthorEditService:
    service = getattr(get_writing_studio(request), "author_edit_service", None)
    if not isinstance(service, AuthorEditService):
        raise AppError(
            code="AUTHOR_EDITS_UNAVAILABLE",
            status_code=503,
            message="Author edit learning is unavailable.",
        )
    return service


Service = Annotated[AuthorEditService, Depends(get_author_edits)]
Json = Annotated[None, Depends(require_json)]


def create_author_edit_router(*, api_prefix: str) -> APIRouter:
    router = APIRouter(
        prefix=api_prefix + "/projects/{project_id}/writing", tags=["Author Edit Learning"]
    )

    @router.get("/author-edits")
    def list_edits(
        project_id: str, response: Response, service: Service, chapter_id: str | None = None
    ) -> Body:
        return _invoke(response, lambda: service.list_records(project_id, chapter_id))

    @router.put("/author-edits/{record_id}/classification")
    def classify(
        project_id: str,
        record_id: str,
        payload: Classify,
        response: Response,
        service: Service,
        _json: Json,
    ) -> Body:
        return _invoke(
            response,
            lambda: service.classify(
                project_id,
                record_id,
                payload.expected_version,
                payload.category,
                payload.character_name,
            ),
        )

    @router.get("/author-edit-suggestions")
    def suggestions(project_id: str, response: Response, service: Service) -> Body:
        return _invoke(response, lambda: service.suggestions(project_id))

    @router.post("/author-edit-suggestions/decisions", status_code=201)
    def decide(
        project_id: str, payload: Decide, response: Response, service: Service, _json: Json
    ) -> Body:
        return _invoke(response, lambda: service.decide(project_id, **payload.model_dump()))

    @router.post("/author-edit-preferences/{decision_id}/revoke")
    def revoke(
        project_id: str,
        decision_id: str,
        payload: Versioned,
        response: Response,
        service: Service,
        _json: Json,
    ) -> Body:
        return _invoke(
            response, lambda: service.revoke(project_id, decision_id, payload.expected_version)
        )

    return router
