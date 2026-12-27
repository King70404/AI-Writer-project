"""P2-03 drafter role (主笔): one action-mode chapter draft per team attempt.

``prepare`` freezes a new action-mode chapter draft that allows exactly one request (the
draft id is the record and the usage-ledger task id). ``send`` makes that single request
through ``ChapterDraftService`` (metered gateway, ``action_draft`` usage, strict reply
format, self-check) and then freezes the draft's pending unit as a ``chapter_draft`` review
target (P2-01), whose id becomes the role's ``output_target_id`` so reviewers read exactly
that draft. The output is only a candidate: adoption stays the chapter draft's own
author-confirmed flow. A later author edit makes the frozen target "不再是当前稿".
No earlier result is offered for reuse.
"""

from collections.abc import Mapping
from typing import Any

from aiwebnovel.ai_writing.application.models import GenerationMessage
from aiwebnovel.ai_writing.chapter_draft import ChapterDraftService
from aiwebnovel.ai_writing.chapter_draft_models import ChapterDraftConflict, ChapterDraftView
from aiwebnovel.domain.errors import DomainError
from aiwebnovel.team_review.roles import PreparedCall, RoleContext, RoleResult, RoleSpec
from aiwebnovel.team_review.target_models import FreezeTarget
from aiwebnovel.team_review.target_service import ReviewTargetService

_SETTING_KEYS = (
    "instruction",
    "scene_id",
    "scene_version",
    "length_min",
    "length_max",
    "length_cap",
    "chapter_min",
    "chapter_max",
)


class DrafterRole:
    spec = RoleSpec(
        kind="drafter",
        label="主笔",
        description="主笔按行动写作: 按行动简报写一个完整行动单元或整章，产出只是候选稿",
        needs_target=False,
    )

    def __init__(self, drafts: ChapterDraftService, targets: ReviewTargetService) -> None:
        self._drafts = drafts
        self._targets = targets

    def prepare(self, context: RoleContext) -> PreparedCall:
        settings: Mapping[str, Any] = context.settings
        values = {key: settings.get(key) for key in _SETTING_KEYS}
        view = self._drafts.prepare(
            context.chapter_id,
            profile_id=context.profile_id,
            instruction=str(values.pop("instruction") or ""),
            max_segments=1,
            mode=str(settings.get("mode") or "unit"),  # type: ignore[arg-type]
            team_task_id=context.team_task_id,
            **values,
        )
        return PreparedCall(view.id, dict(view.model))

    def messages(self, context: RoleContext, ref: str) -> tuple[GenerationMessage, ...]:
        return self._drafts.request_messages(context.chapter_id, ref)

    def send(self, context: RoleContext, ref: str, cloud_consent: bool) -> RoleResult:
        draft = self._drafts.get(context.chapter_id, ref)
        if draft.team_task_id != context.team_task_id or draft.attempts:
            raise ChapterDraftConflict
        draft = self._drafts.send(context.chapter_id, ref, draft.version, cloud_consent, 1)
        pending = [i for i in draft.segment_order if draft.segments[i].status == "pending"]
        if pending:
            target, _ = self._targets.freeze(
                context.chapter_id,
                FreezeTarget(
                    kind="chapter_draft",
                    source_id=draft.id,
                    item_ids=[str(i) for i in pending],
                    expected_revision_id=draft.current_revision_id,
                ),
            )
            self._drafts.bind_target(context.chapter_id, ref, target.id)
        return self.read(context, ref)

    def _result(self, draft: ChapterDraftView) -> RoleResult:
        model = dict(draft.model)
        if draft.status == "running":
            return RoleResult(ref=draft.id, state="running", model=model)
        if not draft.segments:
            if draft.attempts == 0 and draft.status == "ready":
                return RoleResult(ref=draft.id, state="ready", model=model)
            return RoleResult(
                ref=draft.id,
                state="failed",
                error=draft.last_error or "ActionDraftOutputInvalid",
                model=model,
            )
        unit = draft.segments[-1]
        action = unit.action or {}
        if draft.review_target_id is None:
            # The unit is kept on the draft, but no review target could be frozen from it.
            return RoleResult(
                ref=draft.id,
                state="failed",
                summary=f"{unit.characters} 字候选，未冻结审稿对象",
                error="DrafterTargetMissing",
                model=model,
            )
        stale, note = False, None
        try:
            target = self._targets.get(draft.chapter_id, draft.review_target_id)
            if target.status != "current":
                stale = True
                note = "不再是当前稿: " + "; ".join(target.reasons or ["候选已改变"])
        except DomainError:
            stale, note = True, "不再是当前稿: 审稿对象无法读取"
        scene = "场景继续" if action.get("scene_continues") else "场景结束"
        return RoleResult(
            ref=draft.id,
            state="completed",
            summary=f"{unit.characters} 字候选，{action.get('stop_label', '未知')}，{scene}",
            output_target_id=draft.review_target_id,
            stale=stale,
            stale_note=note,
            model=model,
            created_at=draft.updated_at,
        )

    def read(self, context: RoleContext, ref: str) -> RoleResult:
        try:
            draft = self._drafts.get(context.chapter_id, ref)
        except DomainError:
            return RoleResult(ref=ref, state="missing")
        if draft.team_task_id != context.team_task_id:
            return RoleResult(ref=ref, state="missing")
        return self._result(draft)

    def reusable(
        self, context: RoleContext, model: Mapping[str, str | int]
    ) -> tuple[RoleResult, ...]:
        # Every drafter request writes new text; earlier drafts are never offered for reuse.
        return ()
