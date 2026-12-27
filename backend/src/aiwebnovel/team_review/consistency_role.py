"""P2-02's first registered role: the existing consistency review as one team role.

It reuses ``StoryMemoryService`` unchanged: the same recall policy, scene goal, material
selection, review target (P2-01), prompt, output validation, ``story_review`` usage
attribution and frozen model snapshot. The review id is the role's record and the
usage-ledger task id of its single request.
"""

from collections.abc import Mapping

from aiwebnovel.ai_writing.application.models import GenerationMessage
from aiwebnovel.story_memory.models import MemoryNotFound, Review
from aiwebnovel.story_memory.service import StoryMemoryService
from aiwebnovel.team_review.roles import PreparedCall, RoleContext, RoleResult, RoleSpec


def _result(review: Review) -> RoleResult:
    findings = None if review.result is None else len(review.result.findings)
    state = review.status
    return RoleResult(
        ref=review.id,
        state=state,
        summary="" if findings is None else f"{findings} 条意见",
        findings=findings,
        error=review.last_error,
        stale=review.stale,
        stale_note=review.target_note,
        model=dict(review.model),
        created_at=review.updated_at,
    )


class ConsistencyReviewRole:
    spec = RoleSpec(
        kind="consistency",
        label="一致性评审",
        description="原有单项一致性评审: 按已确认事实、本场目标与资料检查审稿对象",
    )

    def __init__(self, memory: StoryMemoryService) -> None:
        self._memory = memory

    def _review(self, context: RoleContext, ref: str) -> Review | None:
        return next(
            (item for item in self._memory.workspace(context.chapter_id).reviews if item.id == ref),
            None,
        )

    def prepare(self, context: RoleContext) -> PreparedCall:
        if context.target_id is None or self._memory.target_reader is None:
            raise MemoryNotFound
        target = self._memory.target_reader(context.chapter_id, context.target_id)
        review = self._memory.prepare(
            context.chapter_id,
            target.baseline_revision_id,
            context.profile_id,
            target_id=context.target_id,
        )
        return PreparedCall(review.id, dict(review.model))

    def messages(self, context: RoleContext, ref: str) -> tuple[GenerationMessage, ...]:
        return self._memory.messages(self._memory.review_for_estimate(context.chapter_id, ref))

    def send(self, context: RoleContext, ref: str, cloud_consent: bool) -> RoleResult:
        review = self._review(context, ref)
        if review is None:
            raise MemoryNotFound
        return _result(self._memory.send(context.chapter_id, ref, review.version, cloud_consent))

    def read(self, context: RoleContext, ref: str) -> RoleResult:
        review = self._review(context, ref)
        return RoleResult(ref=ref, state="missing") if review is None else _result(review)

    def reusable(
        self, context: RoleContext, model: Mapping[str, str | int]
    ) -> tuple[RoleResult, ...]:
        if context.target_id is None:
            return ()
        return tuple(
            _result(item)
            for item in self._memory.workspace(context.chapter_id).reviews
            if item.status == "completed"
            and not item.stale
            and item.target is not None
            and item.target.id == context.target_id
            and dict(item.model) == dict(model)
        )
