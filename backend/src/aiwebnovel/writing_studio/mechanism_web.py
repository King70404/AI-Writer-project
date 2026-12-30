"""P3-02 mechanism analysis routes: create, read, estimate and run (one metered request)."""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from aiwebnovel.ai_writing.web import require_json
from aiwebnovel.core.errors import AppError
from aiwebnovel.writing_studio.application.mechanism_service import ReferenceMechanismService
from aiwebnovel.writing_studio.library_web import _invoke
from aiwebnovel.writing_studio.web import get_writing_studio

Body = dict[str, Any]


class StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Scope(StrictRequest):
    work_id: str = Field(min_length=1, max_length=36)
    chapter_from: int | None = Field(default=None, ge=1)
    chapter_to: int | None = Field(default=None, ge=1)
    outcome: Literal["worked", "failed"] | None = None


class CreateAnalysis(StrictRequest):
    question: str = Field(min_length=2, max_length=300)
    mode: Literal["chain", "compare_works", "compare_outcomes"]
    profile_id: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")
    focus_chapter: int | None = Field(default=None, ge=1)
    scopes: list[Scope] = Field(min_length=1, max_length=4)


class RunAnalysis(StrictRequest):
    expected_version: int = Field(ge=1)
    cloud_consent: bool = False


def get_mechanisms(request: Request) -> ReferenceMechanismService:
    service = getattr(get_writing_studio(request), "mechanism_service", None)
    if not isinstance(service, ReferenceMechanismService):
        raise AppError(
            code="REFERENCE_MECHANISM_UNAVAILABLE",
            status_code=503,
            message="Mechanism analysis is unavailable.",
        )
    return service


Service = Annotated[ReferenceMechanismService, Depends(get_mechanisms)]
Json = Annotated[None, Depends(require_json)]


def create_reference_mechanism_router(*, api_prefix: str) -> APIRouter:
    router = APIRouter(
        prefix=api_prefix + "/projects/{project_id}/writing", tags=["Reference Mechanics"]
    )

    @router.get("/reference-mechanisms")
    def list_analyses(project_id: str, response: Response, service: Service) -> list[Body]:
        return _invoke(response, lambda: service.list_all(project_id))

    @router.post("/reference-mechanisms", status_code=201)
    def create_analysis(
        project_id: str, payload: CreateAnalysis, response: Response, service: Service, _json: Json
    ) -> Body:
        return _invoke(
            response,
            lambda: service.create(
                project_id,
                question=payload.question,
                mode=payload.mode,
                profile_id=payload.profile_id,
                focus_chapter=payload.focus_chapter,
                scopes=[scope.model_dump() for scope in payload.scopes],
            ),
        )

    @router.get("/reference-mechanisms/{analysis_id}")
    def get_analysis(
        project_id: str, analysis_id: str, response: Response, service: Service
    ) -> Body:
        return _invoke(response, lambda: service.get(project_id, analysis_id))

    @router.get("/reference-mechanisms/{analysis_id}/estimate")
    def estimate(project_id: str, analysis_id: str, response: Response, service: Service) -> Body:
        return _invoke(response, lambda: service.estimate(project_id, analysis_id))

    @router.post("/reference-mechanisms/{analysis_id}/run")
    def run(
        project_id: str,
        analysis_id: str,
        payload: RunAnalysis,
        response: Response,
        service: Service,
        _json: Json,
    ) -> Body:
        return _invoke(
            response,
            lambda: service.run(
                project_id,
                analysis_id,
                expected_version=payload.expected_version,
                cloud_consent=payload.cloud_consent,
            ),
        )

    return router
