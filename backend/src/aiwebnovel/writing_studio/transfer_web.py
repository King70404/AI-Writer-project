"""P3-03 transferable method routes: candidates, confirmation, versions, matching, use.

None of these routes calls a model.
"""

from collections.abc import Callable
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from aiwebnovel.ai_writing.errors import ReferenceMaterialBlocked
from aiwebnovel.ai_writing.web import require_json
from aiwebnovel.core.errors import AppError
from aiwebnovel.domain.errors import DomainError
from aiwebnovel.writing_studio.application.transfer import (
    FIELD_LABELS,
    MethodConflict,
    MethodIncomplete,
    MethodInputInvalid,
    MethodNotApplicable,
    MethodNotFound,
)
from aiwebnovel.writing_studio.application.transfer_service import TransferableMethodService
from aiwebnovel.writing_studio.web import _invoke as _studio_invoke
from aiwebnovel.writing_studio.web import get_writing_studio

Body = dict[str, Any]
LayerName = Literal["planning", "drafting", "review"]


class StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Condition(StrictRequest):
    key: str = Field(min_length=1, max_length=20)
    note: str = Field(default="", max_length=200)


class Source(StrictRequest):
    kind: Literal["mechanism", "author"]
    conclusion_id: str | None = Field(default=None, min_length=1, max_length=36)
    note: str | None = Field(default=None, max_length=300)


class Fields(StrictRequest):
    name: str = Field(default="", max_length=40)
    purpose: str = Field(default="", max_length=300)
    preconditions: list[Condition] = Field(default_factory=list, max_length=6)
    operation: str = Field(default="", max_length=600)
    cost: str = Field(default="", max_length=300)
    disable_conditions: list[Condition] = Field(default_factory=list, max_length=6)
    positive_example: str = Field(default="", max_length=600)
    negative_example: str = Field(default="", max_length=600)
    sources: list[Source] = Field(default_factory=list, max_length=6)
    layers: list[LayerName] = Field(default_factory=list, max_length=3)

    def raw(self) -> Body:
        data = self.model_dump()
        data["sources"] = [
            {key: value for key, value in source.items() if value is not None}
            for source in data["sources"]
        ]
        return data


class Draft(StrictRequest):
    conclusion_id: str = Field(min_length=1, max_length=36)


class EditDraft(StrictRequest):
    expected_version: int = Field(ge=1)
    fields: Fields


class Confirm(StrictRequest):
    expected_version: int = Field(ge=1)
    confirmed: bool


class Versioned(StrictRequest):
    expected_version: int = Field(ge=1)


class Situation(StrictRequest):
    layer: LayerName
    features: list[str] = Field(max_length=20)
    note: str = Field(default="", max_length=300)


class Apply(Situation):
    chapter_id: str | None = Field(default=None, min_length=1, max_length=30)
    method_ids: list[str] = Field(max_length=8)


def get_transfer(request: Request) -> TransferableMethodService:
    service = getattr(get_writing_studio(request), "transfer_service", None)
    if not isinstance(service, TransferableMethodService):
        raise AppError(
            code="WRITING_METHOD_UNAVAILABLE",
            status_code=503,
            message="Transferable methods are unavailable.",
        )
    return service


_ERRORS: dict[type[DomainError], tuple[str, int]] = {
    MethodInputInvalid: ("WRITING_METHOD_INPUT_INVALID", 422),
    MethodNotFound: ("WRITING_METHOD_NOT_FOUND", 404),
    MethodConflict: ("WRITING_METHOD_CONFLICT", 409),
    ReferenceMaterialBlocked: ("REFERENCE_MATERIAL_BLOCKED", 422),
}


def _invoke[T](response: Response, call: Callable[[], T]) -> T:
    def mapped() -> T:
        try:
            return call()
        except MethodIncomplete as error:
            raise AppError(
                code="WRITING_METHOD_INCOMPLETE",
                status_code=422,
                message=error.message,
                details={
                    "missing": error.missing,
                    "labels": [FIELD_LABELS[name] for name in error.missing],
                },
            ) from None
        except MethodNotApplicable as error:
            raise AppError(
                code="WRITING_METHOD_NOT_APPLICABLE",
                status_code=422,
                message=error.message,
                details={"refused": error.reasons},
            ) from None
        except DomainError as error:
            if type(error) in _ERRORS:
                code, status = _ERRORS[type(error)]
                raise AppError(code=code, status_code=status, message=error.message) from None
            raise

    return _studio_invoke(response, mapped)


Service = Annotated[TransferableMethodService, Depends(get_transfer)]
Json = Annotated[None, Depends(require_json)]


def create_transfer_method_router(*, api_prefix: str) -> APIRouter:
    router = APIRouter(
        prefix=api_prefix + "/projects/{project_id}/writing", tags=["Transferable Methods"]
    )

    @router.get("/transferable-methods")
    def list_methods(project_id: str, response: Response, service: Service) -> list[Body]:
        return _invoke(response, lambda: service.list_all(project_id))

    @router.post("/transferable-methods", status_code=201)
    def create_method(
        project_id: str, payload: Fields, response: Response, service: Service, _json: Json
    ) -> Body:
        return _invoke(response, lambda: service.create(project_id, payload.raw()))

    @router.post("/transferable-methods/drafts", status_code=201)
    def draft_method(
        project_id: str, payload: Draft, response: Response, service: Service, _json: Json
    ) -> Body:
        return _invoke(
            response, lambda: service.draft_from_conclusion(project_id, payload.conclusion_id)
        )

    @router.get("/transferable-methods/{method_id}")
    def get_method(project_id: str, method_id: str, response: Response, service: Service) -> Body:
        return _invoke(response, lambda: service.get(project_id, method_id))

    @router.put("/transferable-methods/{method_id}/draft")
    def edit_draft(
        project_id: str,
        method_id: str,
        payload: EditDraft,
        response: Response,
        service: Service,
        _json: Json,
    ) -> Body:
        return _invoke(
            response,
            lambda: service.edit(
                project_id, method_id, payload.expected_version, payload.fields.raw()
            ),
        )

    @router.post("/transferable-methods/{method_id}/confirm")
    def confirm_method(
        project_id: str,
        method_id: str,
        payload: Confirm,
        response: Response,
        service: Service,
        _json: Json,
    ) -> Body:
        return _invoke(
            response,
            lambda: service.confirm(
                project_id, method_id, payload.expected_version, payload.confirmed
            ),
        )

    @router.post("/transferable-methods/{method_id}/disable")
    def disable_method(
        project_id: str,
        method_id: str,
        payload: Versioned,
        response: Response,
        service: Service,
        _json: Json,
    ) -> Body:
        return _invoke(
            response,
            lambda: service.set_enabled(project_id, method_id, payload.expected_version, False),
        )

    @router.post("/transferable-methods/{method_id}/enable")
    def enable_method(
        project_id: str,
        method_id: str,
        payload: Versioned,
        response: Response,
        service: Service,
        _json: Json,
    ) -> Body:
        return _invoke(
            response,
            lambda: service.set_enabled(project_id, method_id, payload.expected_version, True),
        )

    @router.post("/transferable-methods/match")
    def match_methods(
        project_id: str, payload: Situation, response: Response, service: Service, _json: Json
    ) -> Body:
        return _invoke(
            response,
            lambda: service.preview(
                project_id, layer=payload.layer, features=payload.features, note=payload.note
            ),
        )

    @router.get("/method-applications")
    def list_applications(
        project_id: str,
        response: Response,
        service: Service,
        layer: LayerName | None = None,
        chapter_id: str | None = None,
    ) -> list[Body]:
        return _invoke(response, lambda: service.applications(project_id, layer, chapter_id))

    @router.post("/method-applications", status_code=201)
    def apply_methods(
        project_id: str, payload: Apply, response: Response, service: Service, _json: Json
    ) -> Body:
        return _invoke(
            response,
            lambda: service.apply(
                project_id,
                layer=payload.layer,
                chapter_id=payload.chapter_id,
                features=payload.features,
                note=payload.note,
                method_ids=payload.method_ids,
            ),
        )

    return router
