"""P3-01 reference library routes: rights-declared import, studies, evidence."""

from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from aiwebnovel.ai_writing.web import require_json
from aiwebnovel.core.errors import AppError
from aiwebnovel.domain.errors import DomainError
from aiwebnovel.writing_studio.application.library import (
    MAX_CHUNK_CHARS,
    LibraryConflict,
    LibraryConsentRequired,
    LibraryInputInvalid,
    LibraryNotFound,
    LibraryOutputInvalid,
    LibraryRightsRequired,
)
from aiwebnovel.writing_studio.application.library_service import ReferenceLibraryService
from aiwebnovel.writing_studio.web import _invoke as _studio_invoke
from aiwebnovel.writing_studio.web import get_writing_studio

Body = dict[str, Any]


class StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class CreateWork(StrictRequest):
    title: str = Field(min_length=1, max_length=120)
    rights_declared: bool
    rights_basis: str = Field(min_length=2, max_length=200)
    protected_terms: list[str] = Field(default_factory=list, max_length=200)


class Terms(StrictRequest):
    expected_version: int = Field(ge=1)
    terms: list[str] = Field(max_length=200)


class StartMaterial(StrictRequest):
    expected_version: int = Field(ge=1)
    chunk_count: int = Field(ge=1, le=60)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    characters: int = Field(ge=1, le=4_000_000)


class Chunk(StrictRequest):
    text: str = Field(min_length=1, max_length=MAX_CHUNK_CHARS)


class Versioned(StrictRequest):
    expected_version: int = Field(ge=1)


class CreateStudy(StrictRequest):
    question: str = Field(min_length=2, max_length=300)
    profile_id: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")
    chapter_from: int | None = Field(default=None, ge=1)
    chapter_to: int | None = Field(default=None, ge=1)
    keywords: list[str] = Field(default_factory=list, max_length=8)


class Run(StrictRequest):
    expected_version: int = Field(ge=1)
    cloud_consent: bool = False
    max_segments: int = Field(default=5, ge=1, le=50)
    retry_failed: bool = False


def get_library(request: Request) -> ReferenceLibraryService:
    service = getattr(get_writing_studio(request), "library_service", None)
    if not isinstance(service, ReferenceLibraryService):
        raise AppError(
            code="REFERENCE_LIBRARY_UNAVAILABLE",
            status_code=503,
            message="The reference library is unavailable.",
        )
    return service


_ERRORS: dict[type[DomainError], tuple[str, int]] = {
    LibraryInputInvalid: ("REFERENCE_INPUT_INVALID", 422),
    LibraryNotFound: ("REFERENCE_NOT_FOUND", 404),
    LibraryConflict: ("REFERENCE_CONFLICT", 409),
    LibraryRightsRequired: ("REFERENCE_RIGHTS_REQUIRED", 422),
    LibraryOutputInvalid: ("REFERENCE_OUTPUT_INVALID", 502),
    LibraryConsentRequired: ("REFERENCE_CONSENT_REQUIRED", 422),
}


def _invoke[T](response: Response, call: Callable[[], T]) -> T:
    def mapped() -> T:
        try:
            return call()
        except DomainError as error:
            if type(error) in _ERRORS:
                code, status = _ERRORS[type(error)]
                raise AppError(code=code, status_code=status, message=error.message) from None
            raise

    return _studio_invoke(response, mapped)


Service = Annotated[ReferenceLibraryService, Depends(get_library)]
Json = Annotated[None, Depends(require_json)]


def create_reference_library_router(*, api_prefix: str) -> APIRouter:
    router = APIRouter(
        prefix=api_prefix + "/projects/{project_id}/writing", tags=["Reference Library"]
    )

    @router.get("/reference-works")
    def list_works(project_id: str, response: Response, service: Service) -> list[Body]:
        return _invoke(response, lambda: service.list_works(project_id))

    @router.post("/reference-works", status_code=201)
    def create_work(
        project_id: str, payload: CreateWork, response: Response, service: Service, _json: Json
    ) -> Body:
        return _invoke(response, lambda: service.create_work(project_id, **payload.model_dump()))

    @router.get("/reference-works/{work_id}")
    def get_work(project_id: str, work_id: str, response: Response, service: Service) -> Body:
        return _invoke(response, lambda: service.get_work(project_id, work_id))

    @router.put("/reference-works/{work_id}/protected-terms")
    def set_terms(
        project_id: str,
        work_id: str,
        payload: Terms,
        response: Response,
        service: Service,
        _json: Json,
    ) -> Body:
        return _invoke(
            response,
            lambda: service.set_terms(
                project_id,
                work_id,
                expected_version=payload.expected_version,
                terms=list(payload.terms),
            ),
        )

    @router.post("/reference-works/{work_id}/materials", status_code=201)
    def start_material(
        project_id: str,
        work_id: str,
        payload: StartMaterial,
        response: Response,
        service: Service,
        _json: Json,
    ) -> Body:
        return _invoke(
            response,
            lambda: service.start_material(project_id, work_id, **payload.model_dump()),
        )

    @router.put("/reference-works/{work_id}/materials/{material}/chunks/{ordinal}")
    def put_chunk(
        project_id: str,
        work_id: str,
        material: int,
        ordinal: int,
        payload: Chunk,
        response: Response,
        service: Service,
        _json: Json,
    ) -> Body:
        return _invoke(
            response,
            lambda: service.put_chunk(project_id, work_id, material, ordinal, text=payload.text),
        )

    @router.post("/reference-works/{work_id}/materials/{material}/finalize")
    def finalize(
        project_id: str,
        work_id: str,
        material: int,
        payload: Versioned,
        response: Response,
        service: Service,
        _json: Json,
    ) -> Body:
        return _invoke(
            response,
            lambda: service.finalize_material(
                project_id, work_id, material, expected_version=payload.expected_version
            ),
        )

    @router.get("/reference-works/{work_id}/segments/{segment_id}")
    def get_segment(
        project_id: str, work_id: str, segment_id: str, response: Response, service: Service
    ) -> Body:
        return _invoke(response, lambda: service.get_segment(project_id, work_id, segment_id))

    @router.get("/reference-works/{work_id}/studies")
    def list_studies(
        project_id: str, work_id: str, response: Response, service: Service
    ) -> list[Body]:
        return _invoke(response, lambda: service.list_studies(project_id, work_id))

    @router.post("/reference-works/{work_id}/studies", status_code=201)
    def create_study(
        project_id: str,
        work_id: str,
        payload: CreateStudy,
        response: Response,
        service: Service,
        _json: Json,
    ) -> Body:
        return _invoke(
            response,
            lambda: service.create_study(
                project_id,
                work_id,
                question=payload.question,
                profile_id=payload.profile_id,
                chapter_from=payload.chapter_from,
                chapter_to=payload.chapter_to,
                keywords=list(payload.keywords),
            ),
        )

    @router.get("/reference-studies/{study_id}")
    def get_study(project_id: str, study_id: str, response: Response, service: Service) -> Body:
        return _invoke(response, lambda: service.get_study(project_id, study_id))

    @router.get("/reference-studies/{study_id}/estimate")
    def estimate(
        project_id: str,
        study_id: str,
        response: Response,
        service: Service,
        retry_failed: bool = False,
    ) -> Body:
        return _invoke(
            response, lambda: service.estimate(project_id, study_id, retry_failed=retry_failed)
        )

    @router.post("/reference-studies/{study_id}/run")
    def run(
        project_id: str,
        study_id: str,
        payload: Run,
        response: Response,
        service: Service,
        _json: Json,
    ) -> Body:
        return _invoke(response, lambda: service.run(project_id, study_id, **payload.model_dump()))

    @router.post("/reference-studies/{study_id}/pause")
    def pause(
        project_id: str,
        study_id: str,
        payload: Versioned,
        response: Response,
        service: Service,
        _json: Json,
    ) -> Body:
        return _invoke(
            response,
            lambda: service.pause(project_id, study_id, expected_version=payload.expected_version),
        )

    @router.post("/reference-studies/{study_id}/rebase")
    def rebase(
        project_id: str,
        study_id: str,
        payload: Versioned,
        response: Response,
        service: Service,
        _json: Json,
    ) -> Body:
        return _invoke(
            response,
            lambda: service.rebase(project_id, study_id, expected_version=payload.expected_version),
        )

    return router
