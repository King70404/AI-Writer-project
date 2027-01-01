"""P3-06 routes: scoped personal experience, conflicts, audit, undo and homogeneity hints."""

from collections.abc import Callable
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from aiwebnovel.ai_writing.errors import ReferenceMaterialBlocked
from aiwebnovel.ai_writing.web import require_json
from aiwebnovel.core.errors import AppError
from aiwebnovel.domain.errors import DomainError
from aiwebnovel.writing_studio.application.experience_service import PersonalExperienceService
from aiwebnovel.writing_studio.application.experiences import (
    ExperienceCarriesText,
    ExperienceInputInvalid,
)
from aiwebnovel.writing_studio.web import _invoke as _studio_invoke
from aiwebnovel.writing_studio.web import get_writing_studio

Body = dict[str, Any]
Scope = Literal["once", "character", "book", "genre", "cross_book"]


class StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class ExceptionRule(StrictRequest):
    kind: Literal["chapter", "character"]
    value: str = Field(min_length=1, max_length=60)
    note: str = Field(default="", max_length=120)


class Create(StrictRequest):
    source_kind: Literal["author_edit", "method"]
    source_id: str = Field(min_length=1, max_length=40)
    scope_kind: Scope | None = None
    scope_value: str | None = Field(default=None, max_length=60)
    stance: Literal["prefer", "avoid"] | None = None
    description: str | None = Field(default=None, min_length=1, max_length=300)
    exceptions: list[ExceptionRule] | None = Field(default=None, max_length=20)
    confirmed: Literal[True]


class Revise(StrictRequest):
    expected_version: int = Field(ge=1)
    scope_kind: Scope | None = None
    scope_value: str | None = Field(default=None, max_length=60)
    stance: Literal["prefer", "avoid"] | None = None
    description: str | None = Field(default=None, min_length=1, max_length=300)
    exceptions: list[ExceptionRule] | None = Field(default=None, max_length=20)


class Versioned(StrictRequest):
    expected_version: int = Field(ge=1)


class Rollback(StrictRequest):
    expected_version: int = Field(ge=1)
    to_number: int = Field(ge=1)


class Delete(StrictRequest):
    expected_version: int = Field(ge=1)
    confirmed: Literal[True]


class Profile(StrictRequest):
    expected_version: int = Field(ge=0)
    genres: list[str] = Field(max_length=8)


class Effect(StrictRequest):
    expected_version: int = Field(ge=0)
    outcome: Literal["unused", "helpful", "neutral", "harmful", "clear"]
    reason: Literal["voice", "pacing", "character", "plot", "repetition", "other"] = "other"


class Resolve(StrictRequest):
    expected_version: int = Field(ge=0)
    chapter_id: str = Field(min_length=1, max_length=40)
    conflict_key: str = Field(pattern=r"^[0-9a-f]{64}$")
    keep_id: str = Field(min_length=1, max_length=36)


def _changes(payload: BaseModel) -> Body:
    return {
        key: value
        for key, value in payload.model_dump().items()
        if value is not None and key not in ("expected_version", "confirmed")
    }


def get_experiences(request: Request) -> PersonalExperienceService:
    service = getattr(get_writing_studio(request), "experience_service", None)
    if not isinstance(service, PersonalExperienceService):
        raise AppError(
            code="PERSONAL_EXPERIENCE_UNAVAILABLE",
            status_code=503,
            message="Personal experience is unavailable.",
        )
    return service


Service = Annotated[PersonalExperienceService, Depends(get_experiences)]
Json = Annotated[None, Depends(require_json)]


def _invoke[T](response: Response, call: Callable[[], T]) -> T:
    def mapped() -> T:
        try:
            return call()
        except ExperienceCarriesText as error:
            raise AppError(
                code="PERSONAL_EXPERIENCE_CARRIES_TEXT",
                status_code=422,
                message=error.message,
                details={"reasons": error.reasons},
            ) from None
        except ExperienceInputInvalid as error:
            raise AppError(
                code="PERSONAL_EXPERIENCE_INPUT_INVALID",
                status_code=422,
                message=error.message,
                details={"reason": error.reason},
            ) from None
        except ReferenceMaterialBlocked as error:
            raise AppError(
                code="REFERENCE_MATERIAL_BLOCKED", status_code=422, message=error.message
            ) from None
        except DomainError:
            raise

    return _studio_invoke(response, mapped)


def create_experience_router(*, api_prefix: str) -> APIRouter:
    router = APIRouter(
        prefix=api_prefix + "/projects/{project_id}/writing", tags=["Personal Experience"]
    )

    @router.get("/personal-experiences")
    def list_items(project_id: str, response: Response, service: Service) -> Body:
        return _invoke(response, lambda: service.list(project_id))

    @router.post("/personal-experiences", status_code=201)
    def create(
        project_id: str, payload: Create, response: Response, service: Service, _json: Json
    ) -> Body:
        changes = _changes(payload)
        return _invoke(response, lambda: service.create(project_id, changes))

    @router.get("/personal-experiences/export")
    def export(project_id: str, response: Response, service: Service) -> Body:
        return _invoke(response, lambda: service.export(project_id))

    @router.get("/personal-experiences/applicable")
    def applicable(project_id: str, chapter_id: str, response: Response, service: Service) -> Body:
        return _invoke(response, lambda: service.applicable(project_id, chapter_id))

    @router.get("/personal-experiences/{experience_id}")
    def get(project_id: str, experience_id: str, response: Response, service: Service) -> Body:
        return _invoke(response, lambda: service.get(project_id, experience_id))

    @router.post("/personal-experiences/{experience_id}/versions")
    def revise(
        project_id: str,
        experience_id: str,
        payload: Revise,
        response: Response,
        service: Service,
        _json: Json,
    ) -> Body:
        changes = _changes(payload)
        return _invoke(
            response,
            lambda: service.revise(project_id, experience_id, payload.expected_version, changes),
        )

    @router.post("/personal-experiences/{experience_id}/rollback")
    def rollback(
        project_id: str,
        experience_id: str,
        payload: Rollback,
        response: Response,
        service: Service,
        _json: Json,
    ) -> Body:
        return _invoke(
            response,
            lambda: service.rollback(
                project_id, experience_id, payload.expected_version, payload.to_number
            ),
        )

    @router.post("/personal-experiences/{experience_id}/disable")
    def disable(
        project_id: str,
        experience_id: str,
        payload: Versioned,
        response: Response,
        service: Service,
        _json: Json,
    ) -> Body:
        return _invoke(
            response,
            lambda: service.set_status(
                project_id, experience_id, payload.expected_version, "disabled"
            ),
        )

    @router.post("/personal-experiences/{experience_id}/enable")
    def enable(
        project_id: str,
        experience_id: str,
        payload: Versioned,
        response: Response,
        service: Service,
        _json: Json,
    ) -> Body:
        return _invoke(
            response,
            lambda: service.set_status(
                project_id, experience_id, payload.expected_version, "active"
            ),
        )

    @router.post("/personal-experiences/{experience_id}/delete")
    def delete(
        project_id: str,
        experience_id: str,
        payload: Delete,
        response: Response,
        service: Service,
        _json: Json,
    ) -> Body:
        return _invoke(
            response,
            lambda: service.delete(project_id, experience_id, payload.expected_version),
        )

    @router.put("/personal-experience-uses/{use_id}/feedback")
    def feedback(
        project_id: str,
        use_id: str,
        payload: Effect,
        response: Response,
        service: Service,
        _json: Json,
    ) -> Body:
        return _invoke(
            response,
            lambda: service.feedback(
                project_id, use_id, payload.outcome, payload.reason, payload.expected_version
            ),
        )

    @router.get("/personal-experience-uses")
    def uses(
        project_id: str, response: Response, service: Service, chapter_id: str | None = None
    ) -> Body:
        return _invoke(response, lambda: service.uses(project_id, chapter_id))

    @router.get("/experience-profile")
    def profile(project_id: str, response: Response, service: Service) -> Body:
        return _invoke(response, lambda: service.profile(project_id))

    @router.put("/experience-profile")
    def save_profile(
        project_id: str, payload: Profile, response: Response, service: Service, _json: Json
    ) -> Body:
        return _invoke(
            response,
            lambda: service.save_genres(project_id, payload.expected_version, list(payload.genres)),
        )

    @router.post("/personal-experience-conflicts/resolve")
    def resolve(
        project_id: str, payload: Resolve, response: Response, service: Service, _json: Json
    ) -> Body:
        return _invoke(
            response,
            lambda: service.resolve(
                project_id,
                payload.chapter_id,
                payload.conflict_key,
                payload.keep_id,
                payload.expected_version,
            ),
        )

    @router.get("/homogeneity")
    def homogeneity(project_id: str, response: Response, service: Service) -> Body:
        return _invoke(response, lambda: service.homogeneity(project_id))

    return router
