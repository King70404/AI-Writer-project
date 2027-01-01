"""P3-04 endpoints: transferable-method trials on unseen scenes, verdicts and the report.

Preparation, verdicts, abstentions and the report never call a model. Sending, the
estimate and revealing reuse the existing ``method-trials`` endpoints, so every request
goes through the same metered gateway, send-time estimate and strict budget.
"""

from collections.abc import Callable
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field

from aiwebnovel.ai_writing.web import require_json
from aiwebnovel.core.errors import AppError
from aiwebnovel.writing_studio.application.method_service import MethodService
from aiwebnovel.writing_studio.application.validation import (
    TrialNotApplicable,
    TrialSourceGenreMismatch,
    TrialSourceOverlap,
    TrialVariableInvalid,
)
from aiwebnovel.writing_studio.method_web import get_method_service
from aiwebnovel.writing_studio.transfer_web import _invoke as _transfer_invoke


class StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class PrepareTransfer(StrictRequest):
    chapter_id: str = Field(min_length=1, max_length=60)
    manuscript_revision_id: str = Field(min_length=1, max_length=60)
    plan_revision_id: str = Field(min_length=1, max_length=60)
    scene_id: str = Field(min_length=1, max_length=60)
    profile_id: str = Field(min_length=1, max_length=100)
    mode: Literal["presence", "versions"]
    with_version_id: str = Field(min_length=1, max_length=36)
    without_version_id: str | None = Field(default=None, min_length=1, max_length=36)
    layer: Literal["drafting", "planning", "review"] = "drafting"
    purpose: Literal["transfer", "counterexample"]
    goal: str = Field(min_length=2, max_length=200)
    genre: str = Field(min_length=1, max_length=20)
    source_genre: str = Field(min_length=1, max_length=20)
    features: list[str] = Field(default_factory=list, max_length=20)


class Quote(StrictRequest):
    slot: Literal["A", "B"]
    quote: str = Field(min_length=2, max_length=200)


class Verdict(StrictRequest):
    expected_version: int = Field(ge=1)
    choice: Literal["A", "B", "tie", "both_bad", "cannot_judge"]
    reason: str = Field(min_length=1, max_length=500)
    evidence: list[Quote] = Field(default_factory=list, max_length=6)


class Abstain(StrictRequest):
    expected_version: int = Field(ge=1)
    reason: str = Field(default="", max_length=500)


def _invoke[T](response: Response, call: Callable[[], T]) -> T:
    def mapped() -> T:
        try:
            return call()
        except TrialSourceOverlap as error:
            raise AppError(
                code="METHOD_TRIAL_SOURCE_OVERLAP",
                status_code=422,
                message=error.message,
                details={"overlaps": error.overlaps},
            ) from None
        except TrialNotApplicable as error:
            raise AppError(
                code="METHOD_TRIAL_NOT_APPLICABLE",
                status_code=422,
                message=error.message,
                details={"reason": error.reason},
            ) from None
        except TrialSourceGenreMismatch as error:
            raise AppError(
                code="METHOD_TRIAL_SOURCE_GENRE_MISMATCH",
                status_code=422,
                message=error.message,
                details={"expected": error.expected},
            ) from None
        except TrialVariableInvalid as error:
            raise AppError(
                code="METHOD_TRIAL_MULTIPLE_VARIABLES", status_code=422, message=error.message
            ) from None

    return _transfer_invoke(response, mapped)


Service = Annotated[MethodService, Depends(get_method_service)]
Json = Annotated[None, Depends(require_json)]


def create_method_validation_router(*, api_prefix: str) -> APIRouter:
    router = APIRouter(
        prefix=api_prefix + "/projects/{project_id}/writing", tags=["Writing Methods"]
    )

    @router.post("/transferable-methods/{method_id}/trials", status_code=201)
    def prepare(
        project_id: str,
        method_id: str,
        payload: PrepareTransfer,
        response: Response,
        service: Service,
        _json: Json,
    ) -> dict[str, object]:
        values = payload.model_dump()
        return _invoke(response, lambda: service.prepare_transfer(project_id, method_id, **values))

    @router.get("/transferable-methods/{method_id}/trials")
    def trials(
        project_id: str, method_id: str, response: Response, service: Service
    ) -> list[dict[str, object]]:
        return _invoke(response, lambda: service.list_for_method(project_id, method_id))

    @router.get("/transferable-methods/{method_id}/validation-report")
    def report(
        project_id: str, method_id: str, response: Response, service: Service
    ) -> dict[str, object]:
        return _invoke(response, lambda: service.report(project_id, method_id))

    @router.post("/method-trials/{trial_id}/verdict")
    def verdict(
        project_id: str,
        trial_id: str,
        payload: Verdict,
        response: Response,
        service: Service,
        _json: Json,
    ) -> dict[str, object]:
        return _invoke(
            response,
            lambda: service.verdict(
                project_id,
                trial_id,
                expected_version=payload.expected_version,
                choice=payload.choice,
                reason=payload.reason,
                evidence=[item.model_dump() for item in payload.evidence],
            ),
        )

    @router.post("/method-trials/{trial_id}/abstain")
    def abstain(
        project_id: str,
        trial_id: str,
        payload: Abstain,
        response: Response,
        service: Service,
        _json: Json,
    ) -> dict[str, object]:
        return _invoke(
            response,
            lambda: service.abstain(
                project_id,
                trial_id,
                expected_version=payload.expected_version,
                reason=payload.reason,
            ),
        )

    return router
