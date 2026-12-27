"""P2-02 coordinator for team tasks: roles, dependencies, permissions, budget and recovery.

What the coordinator guarantees, independent of any role's prompt:

* A team task's roles, dependencies and per-role model snapshot are fixed when it is
  created. A mode whose roles are not all registered is refused, never shrunk.
* A role is sendable only when the task is active, its dependencies have results and it
  has no request in flight. Roles without mutual dependencies may run at the same time;
  each send is still one author permission for one request.
* Before a request leaves: cloud consent, the unchanged model snapshot (no silent model
  change), the B-2 estimate (strict project budget refusal, no higher than the approved
  estimate) and the task's own cost cap with in-flight reservations, under the writer lock.
* Nothing is resent, retried, re-routed to another model or skipped automatically. After a
  restart a request marked in flight is reconciled: a stored result is reused, otherwise
  the attempt is "interrupted" with unknown cost and waits for an explicit retry.
* "All roles completed" is never presented as approval: results stay candidates/opinions.
"""

import hashlib
import json
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from aiwebnovel.ai_writing.application.workflow_models import ModelSnapshot
from aiwebnovel.ai_writing.errors import AIProviderTimeout, AIProviderUnavailable
from aiwebnovel.domain.errors import DomainError
from aiwebnovel.novel_structure.application.models import ChapterContentSnapshot
from aiwebnovel.story_memory.models import snapshot_model
from aiwebnovel.team_review.roles import (
    KNOWN_KINDS,
    MAX_REVISION_ROUNDS,
    MODE_LABELS,
    REVISION_ROUND_KINDS,
    SINGLE_CHECK_KINDS,
    PlannedRole,
    RoleContext,
    RoleRegistry,
    RoleResult,
    plan_revision_round,
    plan_roles,
)
from aiwebnovel.team_review.target_models import KIND_LABELS, ReviewTargetView
from aiwebnovel.team_review.team_models import (
    MAX_ATTEMPTS_PER_ROLE,
    MAX_EVENTS,
    MAX_SENT_ATTEMPTS,
    AttemptView,
    CostView,
    CreateTeamTask,
    EstimateView,
    ModelUseView,
    ModelView,
    ModeOption,
    ModeRoleOption,
    PrepareRole,
    ReusableView,
    ReuseRole,
    RoleState,
    RoleView,
    SendRole,
    TargetStateView,
    TaskCostView,
    TeamBudgetInsufficient,
    TeamConsentRequired,
    TeamEstimateChanged,
    TeamModelChanged,
    TeamOptions,
    TeamRolesMissing,
    TeamTaskConflict,
    TeamTaskInvalid,
    TeamTaskList,
    TeamTaskView,
    UnfinishedView,
)
from aiwebnovel.team_review.team_persistence import (
    AttemptRow,
    JobReader,
    SqlAlchemyTeamTaskStore,
    TaskRow,
)
from aiwebnovel.usage.budget import (
    MAX_BUDGET_MICROS,
    BudgetInputInvalid,
    BudgetRefused,
    SendEstimate,
    format_amount,
    parse_amount,
)
from aiwebnovel.usage.budget_service import UsageBudgetService

DONE = ("completed", "reused")
SENT = ("running", "completed", "failed", "timeout", "interrupted")
RETRYABLE = ("pending", "prepared", "failed", "timeout", "interrupted", "budget_refused")
LIST_LIMIT = 30
COST_EXAMPLE = (
    "费用示例: 一次单元主笔含自检 1 次、三岗各 1 次、总编 1 次，共 5 次; "
    "若每轮另有返修、独立复核、再裁决各 1 次，最多三轮合计 14 次。"
    "多单元、额外章评、资料分析、补充复核与重试另计。实际费用随模型、输入和输出变化。"
)
MODE_DESCRIPTIONS = {
    "quick_draft": "只有主笔一个岗位，按行动写出候选稿(不含独立评审)。",
    "single_check": "对一个冻结的审稿对象做一项检查，一个岗位、一次请求。",
    "full_team": "主笔(未指定审稿对象时)→ 人物与因果、连续性、语言叙事三岗独立审阅 → 总编裁决。",
}
STATE_REASONS: dict[str, str] = {
    "pending": "尚未发送",
    "prepared": "已准备，等待作者许可发送",
    "running": "请求进行中",
    "timeout": "请求超时，未自动重发; 可人工重试",
    "interrupted": "请求中断(关机或崩溃)，费用未明，未自动重发; 可人工重试",
    "budget_refused": "预算不足，未发送; 可调整预算后人工重试",
    "cancelled": "任务已取消",
}


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _micros(value: str | None) -> int | None:
    return None if value is None else parse_amount(value, maximum=MAX_BUDGET_MICROS)


def _model_view(model: Mapping[str, Any] | None) -> ModelView | None:
    if not model:
        return None
    return ModelView(
        id=str(model["id"]),
        name=str(model["name"]),
        kind=str(model["kind"]),
        base_url=str(model["base_url"]),
        model=str(model["model"]),
        max_output_tokens=int(model["max_output_tokens"]),
    )


def _estimate_payload(estimate: SendEstimate) -> dict[str, Any]:
    return {
        "cost_upper": estimate.estimated_cost_upper,
        "currency": estimate.currency,
        "decision": estimate.decision,
        "reasons": list(estimate.reasons),
        "input_tokens_upper": estimate.input_tokens_upper,
        "output_tokens_upper": estimate.output_tokens_upper,
    }


class TeamTaskService:
    def __init__(
        self,
        store: SqlAlchemyTeamTaskStore,
        registry: RoleRegistry,
        chapter_reader: Callable[[str], ChapterContentSnapshot],
        target_reader: Callable[[str, str], ReviewTargetView],
        model_reader: Callable[[str | None], ModelSnapshot],
        budgets: UsageBudgetService,
    ) -> None:
        self._store = store
        self.registry = registry
        self._chapter = chapter_reader
        self._target = target_reader
        self._model = model_reader
        self._budgets = budgets

    # ------------------------------------------------------------------ helpers

    def _snapshot(self, profile_id: str) -> dict[str, str | int]:
        try:
            return snapshot_model(self._model(profile_id))
        except DomainError:
            raise TeamTaskConflict(("模型配置不存在或已删除",)) from None

    @staticmethod
    def _roles(task: TaskRow) -> list[dict[str, Any]]:
        return list(task.payload["roles"])

    @staticmethod
    def _role(task: TaskRow, key: str) -> dict[str, Any]:
        role: dict[str, Any] | None = next(
            (item for item in task.payload["roles"] if item["key"] == key), None
        )
        if role is None:
            raise TeamTaskInvalid
        return role

    @staticmethod
    def _of(attempts: list[AttemptRow], key: str) -> list[AttemptRow]:
        return sorted((row for row in attempts if row.role_key == key), key=lambda r: r.sequence)

    @staticmethod
    def _event(task: TaskRow, action: str, role: str | None = None, note: str = "") -> None:
        events = task.payload.setdefault("events", [])
        events.append({"at": _now(), "action": action, "role": role, "note": note})
        del events[:-MAX_EVENTS]

    def _context(
        self, task: TaskRow, role: dict[str, Any], attempts: list[AttemptRow]
    ) -> RoleContext:
        dependencies: dict[str, RoleResult] = {}
        for key in role["depends_on"]:
            done = [row for row in self._of(attempts, key) if row.status in DONE]
            if done:
                last = done[-1]
                dependencies[key] = RoleResult(
                    ref=str(last.payload.get("ref")),
                    state="completed",
                    summary=str(last.payload.get("summary") or ""),
                    findings=last.payload.get("findings"),
                    output_target_id=last.payload.get("output_target_id"),
                )
        output = self._input_target(task, role, attempts)
        return RoleContext(
            project_id=task.project_id,
            chapter_id=task.chapter_id,
            team_task_id=task.id,
            role_key=role["key"],
            profile_id=role["profile_id"],
            target_id=output,
            dependencies=dependencies,
            settings=self._settings(task, role),
        )

    @staticmethod
    def _settings(task: TaskRow, role: dict[str, Any]) -> dict[str, Any]:
        if role["kind"] == "drafter":
            return dict(task.payload.get("drafter") or {})
        if role["kind"] in REVISION_ROUND_KINDS and role.get("round") is not None:
            # P2-06: the round's chosen issues, frozen on the task when the round started.
            return dict(
                next(
                    item
                    for item in task.payload.get("revision_rounds", [])
                    if item["round"] == role["round"]
                )
            )
        return {}

    def _input_target(
        self, task: TaskRow, role: dict[str, Any], attempts: list[AttemptRow]
    ) -> str | None:
        """The review target a role reads: a dependency's own output (the draft a drafter
        froze), else the target its dependencies read, else the task's target.

        Integration A: in a full team without a given target the chief editor depends only
        on the reviewers, who produce no draft; it must still read the drafter's target,
        so the target passes through roles that only review."""
        output = task.payload.get("target_id")
        for key in role["depends_on"]:
            done = [row for row in self._of(attempts, key) if row.status in DONE]
            if not done:
                continue
            produced = done[-1].payload.get("output_target_id")
            output = produced or self._input_target(task, self._role(task, key), attempts) or output
        return output

    def _state(
        self, task: TaskRow, role: dict[str, Any], attempts: list[AttemptRow]
    ) -> tuple[RoleState, str | None]:
        if not self.registry.has(role["kind"]):
            return (
                "unavailable",
                f"岗位尚未接入({KNOWN_KINDS.get(role['kind'], ('', '后续任务'))[1]})",
            )
        mine = [row for row in self._of(attempts, role["key"]) if row.status != "discarded"]
        last = mine[-1] if mine else None
        if last is not None and last.status in DONE:
            return ("completed" if last.status == "completed" else "reused"), None
        if task.status == "cancelled" and (last is None or last.status != "running"):
            return "cancelled", STATE_REASONS["cancelled"]
        waiting = [
            key
            for key in role["depends_on"]
            if not any(row.status in DONE for row in self._of(attempts, key))
        ]
        if last is None:
            if waiting:
                labels = "、".join(self._role(task, key)["label"] for key in waiting)
                return "waiting", f"等待依赖岗位完成: {labels}"
            return "pending", STATE_REASONS["pending"]
        status = last.status
        if status == "failed":
            sent = sum(row.status in SENT for row in mine)
            limit = "，已达人工重试上限" if sent >= MAX_SENT_ATTEMPTS else "，可人工重试"
            return "failed", f"失败({last.payload.get('error') or '未知原因'})，未自动重发{limit}"
        reason = STATE_REASONS.get(status)
        if status == "prepared" and last.payload.get("refusal"):
            reason = f"已准备，上次发送被拒: {last.payload['refusal']}"
        return status, reason  # type: ignore[return-value]

    def _sendable(self, task: TaskRow, role: dict[str, Any], attempts: list[AttemptRow]) -> bool:
        if task.status != "active":
            return False
        state, _ = self._state(task, role, attempts)
        sent = sum(row.status in SENT for row in self._of(attempts, role["key"]))
        return state in RETRYABLE and sent < MAX_SENT_ATTEMPTS

    def _require_ready(
        self, task: TaskRow, role: dict[str, Any], attempts: list[AttemptRow]
    ) -> None:
        reasons: list[str] = []
        if task.status == "paused":
            reasons.append("团队任务已暂停")
        elif task.status == "cancelled":
            reasons.append("团队任务已取消")
        state, reason = self._state(task, role, attempts)
        if state not in RETRYABLE:
            reasons.append(reason or f"岗位当前状态为 {state}")
        sent = sum(row.status in SENT for row in self._of(attempts, role["key"]))
        if sent >= MAX_SENT_ATTEMPTS:
            reasons.append("该岗位已达人工重试上限")
        if reasons:
            raise TeamTaskConflict(tuple(reasons))

    def _require_job(self, task: TaskRow, jobs: JobReader) -> None:
        job_id = task.payload.get("writing_job_id")
        if job_id is None:
            return
        job = jobs(job_id)
        if job is None or job.status != "planned":
            raise TeamTaskConflict(("关联的写作任务已暂停、取消或完成",))

    def _require_target(self, task: TaskRow) -> None:
        target_id = task.payload.get("target_id")
        if target_id is None:
            return
        target = self._target(task.chapter_id, target_id)
        if target.status != "current":
            raise TeamTaskConflict(("审稿对象已改变，不再是当前稿", *target.reasons))

    # ------------------------------------------------------------------ cost

    def _currency(self, task: TaskRow, attempts: list[AttemptRow]) -> str | None:
        if task.payload.get("currency"):
            return str(task.payload["currency"])
        try:
            budget = self._budgets.budget_view(task.project_id).currency
        except DomainError:
            budget = None
        if budget:
            return budget
        for row in attempts:
            estimate = row.payload.get("estimate") or {}
            if estimate.get("currency"):
                return str(estimate["currency"])
        return None

    @staticmethod
    def _billable(attempts: list[AttemptRow]) -> list[AttemptRow]:
        return [
            row
            for row in attempts
            if row.payload.get("ref") and row.status in (*SENT, "budget_refused")
        ]

    def _committed(
        self, task: TaskRow, attempts: list[AttemptRow], currency: str | None
    ) -> tuple[int, int, int]:
        """(upper bound spent or reserved, unknown-cost attempts, reserved) in ``currency``."""
        upper = unknown = reserved = 0
        for row in self._billable(attempts):
            spend, _ = self._budgets.task_spend(task.project_id, [row.payload["ref"]], currency)
            unknown += spend.unpriced_attempts + spend.other_currency_attempts
            held = int(row.payload.get("reserved_micros") or 0) if row.status == "running" else 0
            if held and row.payload.get("reserved_currency") != currency:
                unknown += 1
                held = 0
            reserved += max(0, held - spend.upper_micros)
            upper += max(spend.upper_micros, held)
        return upper, unknown, reserved

    def _cost(self, task: TaskRow, attempts: list[AttemptRow]) -> TaskCostView:
        currency = self._currency(task, attempts)
        refs = [row.payload["ref"] for row in self._billable(attempts)]
        spend, pending = self._budgets.task_spend(task.project_id, refs, currency)
        upper, _, reserved = self._committed(task, attempts, currency)
        limit = task.payload.get("cost_limit_micros")
        unpriced = spend.unpriced_attempts + spend.other_currency_attempts
        return TaskCostView(
            currency=currency,
            limit=None if limit is None else format_amount(int(limit)),
            settled=format_amount(spend.settled_micros),
            upper=format_amount(upper),
            reserved=format_amount(reserved),
            remaining=None if limit is None else format_amount(max(0, int(limit) - upper)),
            unpriced_attempts=unpriced,
            pending_attempts=pending,
            note=(
                "金额为上限估算: 未结清或费用未明的请求按预留上限计; "
                + ("有未定价或其他币种的请求，总额无法确定。" if unpriced else "")
                + "实际花费以用量账本为准。"
            ),
        )

    def _estimate(self, task: TaskRow, ctx: RoleContext, ref: str, profile: str) -> SendEstimate:
        handler = self.registry.get(self._role(task, ctx.role_key)["kind"])
        return self._budgets.estimate(
            chapter_id=task.chapter_id,
            project_id=task.project_id,
            task_id=ref,
            profile_id=profile,
            messages=handler.messages(ctx, ref),
        )

    # ------------------------------------------------------------------ views

    def _attempt_view(self, task: TaskRow, row: AttemptRow, currency: str | None) -> AttemptView:
        payload = row.payload
        estimate = payload.get("estimate")
        cost = None
        if payload.get("ref") and row.status in (*SENT, "budget_refused"):
            spend, pending = self._budgets.task_spend(task.project_id, [payload["ref"]], currency)
            cost = CostView(
                currency=currency,
                attempts=spend.attempts,
                settled=format_amount(spend.settled_micros),
                upper=format_amount(spend.upper_micros),
                unpriced_attempts=spend.unpriced_attempts + spend.other_currency_attempts,
                pending_attempts=pending,
            )
        permit = payload.get("permit") or {}
        reserved = payload.get("reserved_micros") if row.status == "running" else None
        return AttemptView(
            id=row.id,
            sequence=row.sequence,
            status=row.status,  # type: ignore[arg-type]
            version=row.version,
            ref=payload.get("ref"),
            model=_model_view(payload.get("model")),
            model_change=payload.get("model_change"),
            estimate=None if estimate is None else EstimateView(**estimate),
            cloud_consent=permit.get("cloud_consent"),
            approved_cost_upper=permit.get("approved_cost_upper"),
            permitted_at=permit.get("at"),
            reserved=None if reserved is None else format_amount(int(reserved)),
            error=payload.get("error"),
            summary=str(payload.get("summary") or ""),
            findings=payload.get("findings"),
            reused_from=payload.get("reused_from"),
            note=payload.get("note") or payload.get("refusal"),
            cost=cost,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    def _view(self, task: TaskRow, attempts: list[AttemptRow]) -> TeamTaskView:
        currency = self._currency(task, attempts)
        roles: list[RoleView] = []
        unfinished: list[UnfinishedView] = []
        stale_any = False
        for role in self._roles(task):
            state, reason = self._state(task, role, attempts)
            mine = self._of(attempts, role["key"])
            done = [row for row in mine if row.status in DONE]
            result_ref = done[-1].payload.get("ref") if done else None
            stale, note, output = False, None, None
            reusable: list[ReusableView] = []
            available = self.registry.has(role["kind"])
            if available:
                handler = self.registry.get(role["kind"])
                ctx = self._context(task, role, attempts)
                if result_ref is not None:
                    read = handler.read(ctx, str(result_ref))
                    stale, note = read.stale, read.stale_note
                    output = done[-1].payload.get("output_target_id")
                    if read.state == "missing":
                        stale, note = True, "岗位结果记录已不存在"
                elif state in RETRYABLE and task.status == "active":
                    try:
                        found = handler.reusable(ctx, role["model"])
                    except DomainError:
                        found = ()
                    reusable = [
                        ReusableView(ref=item.ref, summary=item.summary, created_at=item.created_at)
                        for item in found[:10]
                    ]
            if stale:
                stale_any = True
            if state not in DONE or stale:
                unfinished.append(
                    UnfinishedView(
                        key=role["key"],
                        label=role["label"],
                        state=state,
                        reason=(
                            f"结果不再是当前稿的结论: {note or '审稿对象已改变'}"
                            if stale and state in DONE
                            else reason or state
                        ),
                    )
                )
            roles.append(
                RoleView(
                    key=role["key"],
                    kind=role["kind"],
                    label=role["label"],
                    stage=KNOWN_KINDS.get(role["kind"], ("", ""))[1],
                    available=available,
                    depends_on=list(role["depends_on"]),
                    profile_id=role["profile_id"],
                    model=_model_view(role["model"]),
                    state=state,
                    reason=reason,
                    sendable=self._sendable(task, role, attempts),
                    attempts=[self._attempt_view(task, row, currency) for row in mine],
                    result_ref=None if result_ref is None else str(result_ref),
                    result_summary=str(done[-1].payload.get("summary") or "") if done else None,
                    result_stale=stale,
                    result_note=note,
                    output_target_id=output,
                    reusable=reusable,
                    sent_attempts=sum(row.status in SENT for row in mine),
                )
            )
        total = len(roles)
        if task.status == "cancelled":
            progress, note = (
                "cancelled",
                f"任务已取消: {len(unfinished)} 个岗位未完成，已有结果保留",
            )
        elif not unfinished:
            progress = "completed"
            note = (
                f"全部 {total} 个岗位已有结果。这只表示各岗位都已完成，不代表稿件通过; "
                "意见与候选仍需作者决定。"
            )
        else:
            progress = "incomplete"
            note = f"{len(unfinished)}/{total} 个岗位未完成" + (
                "; 部分结果对应的审稿对象已改变" if stale_any else ""
            )
        target_view = None
        if task.payload.get("target_id"):
            try:
                target = self._target(task.chapter_id, task.payload["target_id"])
                target_view = TargetStateView(
                    id=target.id,
                    kind=target.kind,
                    label=f"{KIND_LABELS[target.kind]}: {target.label}",
                    status=target.status,
                    reasons=list(target.reasons),
                    fingerprint=target.fingerprint,
                )
            except DomainError:
                target_view = TargetStateView(
                    id=task.payload["target_id"],
                    kind="unknown",
                    label="审稿对象无法读取",
                    status="changed",
                    reasons=["审稿对象无法读取，需重新核对"],
                    fingerprint=task.payload.get("target_fingerprint") or "",
                )
        uses: dict[tuple[str, str, str], list[str]] = {}
        names: dict[tuple[str, str, str], str] = {}
        for role in self._roles(task):
            model = role["model"]
            identity = (str(model["kind"]), str(model["base_url"]), str(model["model"]))
            uses.setdefault(identity, []).append(role["label"])
            names[identity] = str(model["name"])
        shared = [(identity, labels) for identity, labels in uses.items() if len(labels) > 1]
        if shared:
            independence = (
                "; ".join(
                    f"{'、'.join(labels)}使用同一模型({names[identity]} · {identity[2]})的独立请求"
                    for identity, labels in shared
                )
                + "。同一模型的多次回答不是独立专家共识。"
            )
        elif total > 1:
            independence = "各岗位使用不同的模型配置，每岗一次独立请求; 仍不等同于独立专家共识。"
        else:
            independence = "单一岗位，一次请求。"
        sendable = [role.key for role in roles if role.sendable]
        return TeamTaskView(
            id=task.id,
            project_id=task.project_id,
            chapter_id=task.chapter_id,
            mode=task.mode,  # type: ignore[arg-type]
            mode_label=MODE_LABELS[task.mode],
            check_kind=task.payload.get("check_kind"),
            status=task.status,  # type: ignore[arg-type]
            version=task.version,
            progress=progress,  # type: ignore[arg-type]
            progress_note=note,
            target=target_view,
            writing_job_id=task.payload.get("writing_job_id"),
            roles=roles,
            sendable=sendable,
            unfinished=unfinished,
            planned_requests=total,
            requests_sent=sum(row.status in SENT for row in attempts),
            cost=self._cost(task, attempts),
            models=[
                ModelUseView(
                    name=names[identity], kind=identity[0], model=identity[2], roles=labels
                )
                for identity, labels in uses.items()
            ],
            independence_note=independence,
            events=list(task.payload.get("events", []))[-50:],
            created_at=task.created_at,
            updated_at=task.updated_at,
            drafter=task.payload.get("drafter"),
        )

    # ------------------------------------------------------------------ reads

    def options(self, chapter_id: str) -> TeamOptions:
        chapter = self._chapter(chapter_id)

        def role_option(planned: PlannedRole) -> ModeRoleOption:
            return ModeRoleOption(
                key=planned.key,
                kind=planned.kind,
                label=self.registry.label(planned.kind),
                stage=KNOWN_KINDS[planned.kind][1],
                available=self.registry.has(planned.kind),
                depends_on=list(planned.depends_on),
            )

        modes = []
        for mode, needs_target in (
            ("quick_draft", False),
            ("single_check", True),
            ("full_team", False),
        ):
            planned = plan_roles(mode, None, mode == "single_check")
            options = [role_option(item) for item in planned]
            checks = (
                [role_option(PlannedRole("check", kind)) for kind in SINGLE_CHECK_KINDS]
                if mode == "single_check"
                else []
            )
            missing = [item.label for item in options if not item.available]
            modes.append(
                ModeOption(
                    mode=mode,  # type: ignore[arg-type]
                    label=MODE_LABELS[mode],
                    description=MODE_DESCRIPTIONS[mode],
                    available=not missing,
                    needs_target=needs_target,
                    check_kinds=checks,
                    roles=options,
                    missing=missing,
                    planned_requests=len(planned),
                    cost_example=COST_EXAMPLE if mode == "full_team" else "",
                )
            )
        return TeamOptions(
            chapter_id=chapter.chapter_id,
            modes=modes,
            note="未接入的岗位不能用其他岗位代替; 模式缺岗时不能创建，不会减少岗位后标成完成。",
        )

    def get(self, chapter_id: str, task_id: str) -> TeamTaskView:
        task, attempts = self._store.get(chapter_id, task_id)
        return self._view(task, attempts)

    def list_tasks(self, chapter_id: str) -> TeamTaskList:
        chapter = self._chapter(chapter_id)
        return TeamTaskList(
            chapter_id=chapter.chapter_id,
            items=[
                self._view(task, attempts)
                for task, attempts in self._store.list_recent(
                    chapter.project_id, chapter.chapter_id, LIST_LIMIT
                )
            ],
        )

    # ------------------------------------------------------------------ create

    def create(self, chapter_id: str, request: CreateTeamTask) -> tuple[TeamTaskView, bool]:
        chapter = self._chapter(chapter_id)
        digest = hashlib.sha256(
            json.dumps(request.model_dump(exclude={"idempotency_key"}), sort_keys=True).encode()
        ).hexdigest()
        if request.mode == "single_check":
            if (
                request.target_id is None
                or (request.check_kind or "consistency") not in SINGLE_CHECK_KINDS
            ):
                raise TeamTaskInvalid
        elif request.check_kind is not None or (
            request.mode == "quick_draft" and request.target_id is not None
        ):
            raise TeamTaskInvalid
        if (request.cost_limit is None) != (request.currency is None):
            raise TeamTaskInvalid
        drafter = request.drafter
        if drafter is not None and (
            (drafter.scene_id is None) != (drafter.scene_version is None)
            or request.mode == "single_check"
            or (request.mode == "full_team" and request.target_id is not None)
        ):
            # Only a plan with the drafter takes drafter settings; nothing is dropped silently.
            raise TeamTaskInvalid
        try:
            limit = _micros(request.cost_limit)
        except BudgetInputInvalid:
            raise TeamTaskInvalid from None
        target = None
        if request.target_id is not None:
            target = self._target(chapter.chapter_id, request.target_id)
            if target.status != "current":
                raise TeamTaskConflict(("审稿对象已改变，不再是当前稿", *target.reasons))
        planned = plan_roles(
            request.mode,
            (request.check_kind or "consistency") if request.mode == "single_check" else None,
            target is not None,
        )
        missing = tuple(
            f"{KNOWN_KINDS[item.kind][0]}({KNOWN_KINDS[item.kind][1]})"
            for item in planned
            if not self.registry.has(item.kind)
        )
        if missing:
            raise TeamRolesMissing(missing)
        if not set(request.role_profiles) <= {item.key for item in planned}:
            raise TeamTaskInvalid
        roles = []
        for item in planned:
            profile = request.role_profiles.get(item.key, request.profile_id)
            try:
                model = snapshot_model(self._model(profile))
            except DomainError:
                raise TeamTaskInvalid from None
            roles.append(
                {
                    "key": item.key,
                    "kind": item.kind,
                    "label": self.registry.label(item.kind),
                    "depends_on": list(item.depends_on),
                    "profile_id": profile,
                    "model": model,
                }
            )
        now = _now()
        task = TaskRow(
            id=str(uuid4()),
            project_id=chapter.project_id,
            chapter_id=chapter.chapter_id,
            mode=request.mode,
            status="active",
            version=1,
            idempotency_key=request.idempotency_key,
            created_at=now,
            updated_at=now,
            payload={
                "request_digest": digest,
                "check_kind": request.check_kind
                or ("consistency" if request.mode == "single_check" else None),
                "target_id": None if target is None else target.id,
                "target_fingerprint": None if target is None else target.fingerprint,
                "baseline_revision_id": None if target is None else target.baseline_revision_id,
                "roles": roles,
                "cost_limit_micros": limit,
                "currency": request.currency,
                "writing_job_id": request.writing_job_id,
                "drafter": None if drafter is None else drafter.model_dump(),
                "events": [{"at": now, "action": "created", "role": None, "note": ""}],
            },
        )

        def check_job(jobs: JobReader) -> None:
            if request.writing_job_id is None:
                return
            job = jobs(request.writing_job_id)
            if (
                job is None
                or job.project_id != chapter.project_id
                or chapter.chapter_id not in job.chapter_ids
                or job.status not in ("planned", "paused")
            ):
                raise TeamTaskInvalid

        stored, created = self._store.create(task, check_job)
        return self.get(chapter.chapter_id, stored.id), created

    # ------------------------------------------------------------------ task actions

    def change(self, chapter_id: str, task_id: str, action: str, version: int) -> TeamTaskView:
        def apply(task: TaskRow, attempts: list[AttemptRow], _: JobReader) -> None:
            if task.version != version:
                raise TeamTaskConflict(("团队任务已变化，请刷新后再操作",))
            transitions = {
                ("pause", "active"): "paused",
                ("resume", "paused"): "active",
                ("cancel", "active"): "cancelled",
                ("cancel", "paused"): "cancelled",
            }
            target = transitions.get((action, task.status))
            if target is None:
                raise TeamTaskConflict((f"当前状态不能执行此操作: {task.status}",))
            task.status = target
            task.version += 1
            task.updated_at = _now()
            note = ""
            if action == "cancel":
                for row in attempts:
                    if row.status == "prepared":
                        row.status = "cancelled"
                        row.version += 1
                        row.updated_at = task.updated_at
                running = [row.role_key for row in attempts if row.status == "running"]
                if running:
                    note = "进行中的请求无法中途撤回，结果返回后仅记录"
            self._event(
                task,
                {"pause": "paused", "resume": "resumed", "cancel": "cancelled"}[action],
                note=note,
            )

        _, task, attempts = self._store.mutate(chapter_id, task_id, apply)
        return self._view(task, attempts)

    # ------------------------------------------------------------------ prepare

    def prepare(
        self, chapter_id: str, task_id: str, role_key: str, version: int, request: PrepareRole
    ) -> TeamTaskView:
        task, attempts = self._store.get(chapter_id, task_id)
        role = self._role(task, role_key)
        if task.version != version:
            raise TeamTaskConflict(("团队任务已变化，请刷新后再操作",))
        self._require_ready(task, role, attempts)
        state, reason = self._state(task, role, attempts)
        if state == "waiting":
            raise TeamTaskConflict((reason or "依赖岗位未完成",))
        handler = self.registry.get(role["kind"])
        self._require_target(task)
        profile = request.profile_id or role["profile_id"]
        current = self._snapshot(profile)
        change = None
        if profile != role["profile_id"] or current != role["model"]:
            if not request.accept_model_change:
                raise TeamModelChanged(dict(role["model"]), dict(current))
            change = {"from": dict(role["model"]), "to": dict(current), "at": _now()}
        ctx = self._context(task, {**role, "profile_id": profile}, attempts)
        # The handler freezes its own record (no model call) outside our writer lock.
        prepared = handler.prepare(ctx)
        if dict(prepared.model) != current:
            raise TeamModelChanged(dict(current), dict(prepared.model))
        estimate = self._estimate(task, ctx, prepared.ref, profile)

        def apply(task: TaskRow, attempts: list[AttemptRow], _: JobReader) -> None:
            if task.version != version:
                raise TeamTaskConflict(("团队任务已变化，请刷新后再操作",))
            role_now = self._role(task, role_key)
            self._require_ready(task, role_now, attempts)
            mine = self._of(attempts, role_key)
            if len(mine) >= MAX_ATTEMPTS_PER_ROLE:
                raise TeamTaskConflict(("该岗位的尝试次数已达上限",))
            now = _now()
            for row in mine:
                if row.status == "prepared":
                    row.status = "discarded"
                    row.version += 1
                    row.updated_at = now
            if change is not None:
                role_now["profile_id"] = profile
                role_now["model"] = dict(current)
                self._event(task, "model_changed", role_key, "作者明确确认换用模型")
            attempts.append(
                AttemptRow(
                    id=str(uuid4()),
                    task_id=task.id,
                    role_key=role_key,
                    sequence=(mine[-1].sequence + 1) if mine else 1,
                    status="prepared",
                    version=1,
                    send_key=None,
                    created_at=now,
                    updated_at=now,
                    payload={
                        "ref": prepared.ref,
                        "profile_id": profile,
                        "model": dict(prepared.model),
                        "model_change": change,
                        "estimate": _estimate_payload(estimate),
                    },
                )
            )
            task.version += 1
            task.updated_at = now
            self._event(task, "prepared", role_key)

        _, task, attempts = self._store.mutate(chapter_id, task_id, apply)
        return self._view(task, attempts)

    # ------------------------------------------------------------------ reuse

    def reuse(
        self, chapter_id: str, task_id: str, role_key: str, version: int, request: ReuseRole
    ) -> TeamTaskView:
        task, attempts = self._store.get(chapter_id, task_id)
        role = self._role(task, role_key)
        handler = self.registry.get(role["kind"])
        self._require_target(task)
        ctx = self._context(task, role, attempts)
        found = next(
            (
                item
                for item in handler.reusable(ctx, role["model"])
                if item.ref == request.source_ref
            ),
            None,
        )
        if found is None:
            raise TeamTaskConflict(
                ("该结果不能复用: 须是同一审稿对象、同一模型且仍为当前稿的已完成结果",)
            )

        def apply(task: TaskRow, attempts: list[AttemptRow], _: JobReader) -> None:
            if task.version != version:
                raise TeamTaskConflict(("团队任务已变化，请刷新后再操作",))
            role_now = self._role(task, role_key)
            self._require_ready(task, role_now, attempts)
            if self._state(task, role_now, attempts)[0] == "waiting":
                raise TeamTaskConflict(("依赖岗位未完成",))
            if any(row.payload.get("ref") == found.ref and row.status in DONE for row in attempts):
                raise TeamTaskConflict(("该结果已用于本任务的其他岗位",))
            mine = self._of(attempts, role_key)
            now = _now()
            for row in mine:
                if row.status == "prepared":
                    row.status = "discarded"
                    row.version += 1
                    row.updated_at = now
            attempts.append(
                AttemptRow(
                    id=str(uuid4()),
                    task_id=task.id,
                    role_key=role_key,
                    sequence=(mine[-1].sequence + 1) if mine else 1,
                    status="reused",
                    version=1,
                    send_key=None,
                    created_at=now,
                    updated_at=now,
                    payload={
                        "ref": found.ref,
                        "profile_id": role_now["profile_id"],
                        "model": dict(role_now["model"]),
                        "reused_from": found.ref,
                        "summary": found.summary,
                        "findings": found.findings,
                        "output_target_id": found.output_target_id,
                        "note": "复用既有结果，本任务未发送请求，费用记在原请求",
                    },
                )
            )
            task.version += 1
            task.updated_at = now
            self._event(task, "reused", role_key)

        _, task, attempts = self._store.mutate(chapter_id, task_id, apply)
        return self._view(task, attempts)

    # ------------------------------------------------------------------ send

    def send(self, chapter_id: str, task_id: str, role_key: str, request: SendRole) -> TeamTaskView:
        task, attempts = self._store.get(chapter_id, task_id)
        role = self._role(task, role_key)
        keyed = next((row for row in attempts if row.send_key == request.idempotency_key), None)
        if keyed is not None:
            if keyed.id != request.attempt_id or keyed.role_key != role_key:
                raise TeamTaskConflict(("同一幂等键已用于另一次发送",))
            # The same permission again: report the original outcome, never resend.
            return self._view(task, attempts)
        attempt = next(
            (row for row in attempts if row.id == request.attempt_id and row.role_key == role_key),
            None,
        )
        if attempt is None:
            raise TeamTaskInvalid
        if attempt.status != "prepared" or attempt.version != request.expected_version:
            raise TeamTaskConflict(("这次准备已发送、已作废或已变化，请刷新后再操作",))
        self._require_ready(task, role, attempts)
        if self._state(task, role, attempts)[0] == "waiting":
            raise TeamTaskConflict(("依赖岗位未完成",))
        model = attempt.payload["model"]
        if model["kind"] == "cloud" and not request.cloud_consent:
            raise TeamConsentRequired
        current = self._snapshot(attempt.payload["profile_id"])
        if current != model:
            # Never swap models: the author must prepare again and confirm the new one.
            raise TeamModelChanged(dict(model), dict(current))
        handler = self.registry.get(role["kind"])
        ref = str(attempt.payload["ref"])
        ctx = self._context(task, {**role, "profile_id": attempt.payload["profile_id"]}, attempts)
        self._require_target(task)
        read = handler.read(ctx, ref)
        if read.stale or read.state not in ("ready", "failed"):
            raise TeamTaskConflict(("这次准备的审稿内容已改变或已发送，请重新准备",))
        estimate = self._estimate(task, ctx, ref, attempt.payload["profile_id"])
        cost = _micros(estimate.estimated_cost_upper)
        approved = _micros(request.approved_cost_upper)
        if cost is not None and (approved is None or cost > approved):
            raise TeamEstimateChanged(
                {
                    "estimated_cost_upper": estimate.estimated_cost_upper,
                    "approved_cost_upper": request.approved_cost_upper,
                    "currency": estimate.currency,
                }
            )

        def refuse(note: str) -> Callable[[TaskRow, list[AttemptRow], JobReader], None]:
            def apply(task: TaskRow, attempts: list[AttemptRow], _: JobReader) -> None:
                row = next(item for item in attempts if item.id == attempt.id)
                if row.status == "prepared":
                    row.payload["refusal"] = note
                    row.payload["estimate"] = _estimate_payload(estimate)
                    row.updated_at = _now()

            return apply

        if estimate.decision == "refused":
            self._store.mutate(
                chapter_id,
                task_id,
                refuse("项目严格预算拒绝(" + "、".join(estimate.reasons) + ")"),
            )
            raise BudgetRefused

        def claim(
            task: TaskRow, attempts: list[AttemptRow], jobs: JobReader
        ) -> TeamBudgetInsufficient | None:
            row = next(item for item in attempts if item.id == attempt.id)
            if row.status != "prepared" or row.version != request.expected_version:
                raise TeamTaskConflict(("这次准备已发送、已作废或已变化，请刷新后再操作",))
            role_now = self._role(task, role_key)
            self._require_ready(task, role_now, attempts)
            if self._state(task, role_now, attempts)[0] == "waiting":
                raise TeamTaskConflict(("依赖岗位未完成",))
            self._require_job(task, jobs)
            limit = task.payload.get("cost_limit_micros")
            if limit is not None:
                currency = task.payload["currency"]
                committed, unknown, _ = self._committed(task, attempts, currency)
                reason = None
                if cost is None:
                    reason = "PRICE_MISSING"
                elif estimate.currency != currency:
                    reason = "CURRENCY_MISMATCH"
                elif unknown:
                    reason = "UNPRICED_HISTORY"
                elif committed + cost > int(limit):
                    reason = "TEAM_LIMIT_EXCEEDED"
                if reason is not None:
                    note = {
                        "PRICE_MISSING": "未设置单价，无法证明不超过团队费用上限",
                        "CURRENCY_MISMATCH": "单价币种与团队费用上限不同",
                        "UNPRICED_HISTORY": "已有费用未明的请求，无法证明不超过团队费用上限",
                        "TEAM_LIMIT_EXCEEDED": "团队费用上限不足",
                    }[reason]
                    row.payload["refusal"] = note
                    row.updated_at = _now()
                    return TeamBudgetInsufficient(
                        {
                            "reason": reason,
                            "limit": format_amount(int(limit)),
                            "committed_upper": format_amount(committed),
                            "estimated_cost_upper": estimate.estimated_cost_upper,
                            "currency": currency,
                            "unfinished": [
                                item["key"]
                                for item in task.payload["roles"]
                                if self._state(task, item, attempts)[0] not in DONE
                            ],
                        }
                    )
            now = _now()
            row.status = "running"
            row.version += 1
            row.send_key = request.idempotency_key
            row.updated_at = now
            row.payload.pop("refusal", None)
            row.payload["estimate"] = _estimate_payload(estimate)
            row.payload["permit"] = {
                "at": now,
                "cloud_consent": request.cloud_consent,
                "approved_cost_upper": request.approved_cost_upper,
            }
            row.payload["reserved_micros"] = cost
            row.payload["reserved_currency"] = estimate.currency
            return None

        refused, _, _ = self._store.mutate(chapter_id, task_id, claim)
        if refused is not None:
            raise refused
        error: str | None = None
        status = "failed"
        try:
            handler.send(ctx, ref, request.cloud_consent)
        except BudgetRefused:
            status, error = "budget_refused", "BudgetRefused"
        except AIProviderTimeout:
            status, error = "timeout", "AIProviderTimeout"
        except DomainError as failure:
            error = type(failure).__name__
        except Exception:  # noqa: BLE001 - a provider failure is recorded, never retried.
            error = AIProviderUnavailable.__name__
        outcome = handler.read(ctx, ref)
        if outcome.state == "completed":
            status, error = "completed", None
        elif error is None:
            # A handler may record a failure without raising (e.g. a malformed reply).
            error = outcome.error

        def finish(task: TaskRow, attempts: list[AttemptRow], _: JobReader) -> None:
            row = next(item for item in attempts if item.id == attempt.id)
            if row.status != "running":
                return
            row.status = status
            row.version += 1
            row.updated_at = _now()
            row.payload["error"] = error
            row.payload["summary"] = outcome.summary
            row.payload["findings"] = outcome.findings
            row.payload["output_target_id"] = outcome.output_target_id
            if task.status == "cancelled":
                row.payload["note"] = "任务已在请求进行中取消; 结果仅作记录"

        _, task, attempts = self._store.mutate(chapter_id, task_id, finish)
        return self._view(task, attempts)

    # ------------------------------------------------------------------ P2-06 revision

    def snapshot(self, chapter_id: str, task_id: str) -> tuple[TaskRow, list[AttemptRow]]:
        """The stored task and attempts (read only) for the revision cycle view."""
        return self._store.get(chapter_id, task_id)

    def done_ref(self, attempts: list[AttemptRow], key: str) -> str | None:
        done = [row for row in self._of(attempts, key) if row.status in DONE]
        return None if not done else str(done[-1].payload.get("ref"))

    def ruling_role(self, task: TaskRow) -> str:
        """The role whose ruling the next revision round starts from."""
        used = len(task.payload.get("revision_rounds", []))
        return "chief_editor" if used == 0 else f"rerule_{used}"

    def revision_blockers(
        self, task: TaskRow, attempts: list[AttemptRow], read: bool = True
    ) -> list[str]:
        """Why a new revision round cannot start now (empty when it can)."""
        reasons: list[str] = []
        if task.mode != "full_team":
            return ["只有完整团队在总编裁决后可以定向返修"]
        if task.status != "active":
            reasons.append("团队任务已暂停或取消")
        used = len(task.payload.get("revision_rounds", []))
        if used >= MAX_REVISION_ROUNDS:
            reasons.append(f"已用满 {MAX_REVISION_ROUNDS} 轮返修; 各版本保留供作者选择")
            return reasons
        key = self.ruling_role(task)
        if self.done_ref(attempts, key) is None:
            reasons.append(
                "等待总编裁决完成" if key == "chief_editor" else f"等待第 {used} 轮再裁决完成"
            )
            return reasons
        role = self._role(task, key)
        if read and self.registry.has(role["kind"]):
            ctx = self._context(task, role, attempts)
            outcome = self.registry.get(role["kind"]).read(ctx, str(self.done_ref(attempts, key)))
            if outcome.stale:
                reasons.append(f"裁决对应的稿件已改变: {outcome.stale_note or '审稿对象已改变'}")
        return reasons

    def revision_missing(self, task: TaskRow) -> tuple[str, ...]:
        """Round roles not registered: the round is refused, never shrunk."""
        used = len(task.payload.get("revision_rounds", []))
        if used >= MAX_REVISION_ROUNDS:
            return ()
        return tuple(
            f"{KNOWN_KINDS[item.kind][0]}({KNOWN_KINDS[item.kind][1]})"
            for item in plan_revision_round(used + 1)
            if not self.registry.has(item.kind)
        )

    def add_revision_round(
        self,
        chapter_id: str,
        task_id: str,
        version: int,
        entry: dict[str, Any],
        profile_id: str | None,
        check: Callable[[TaskRow, list[AttemptRow]], None],
    ) -> TeamTaskView:
        """Append one revision round (revision, recheck, re-ruling) to a full team.

        The plan is fixed: a missing role refuses the round (never shrinks it) and every
        appended role still needs its own preparation and permission for its one request.
        """

        def apply(task: TaskRow, attempts: list[AttemptRow], _: JobReader) -> None:
            if task.version != version:
                raise TeamTaskConflict(("团队任务已变化，请刷新后再操作",))
            used = len(task.payload.get("revision_rounds", []))
            planned = plan_revision_round(used + 1) if used < MAX_REVISION_ROUNDS else ()
            missing = tuple(
                f"{KNOWN_KINDS[item.kind][0]}({KNOWN_KINDS[item.kind][1]})"
                for item in planned
                if not self.registry.has(item.kind)
            )
            if missing:
                raise TeamRolesMissing(missing)
            blockers = self.revision_blockers(task, attempts, read=False)
            if blockers:
                raise TeamTaskConflict(tuple(blockers))
            check(task, attempts)
            prior = self._role(task, self.ruling_role(task))
            profile = profile_id or prior["profile_id"]
            model = self._snapshot(profile)
            number = used + 1
            for item in planned:
                task.payload["roles"].append(
                    {
                        "key": item.key,
                        "kind": item.kind,
                        "label": f"{self.registry.label(item.kind)}(第 {number} 轮)",
                        "depends_on": list(item.depends_on),
                        "profile_id": profile,
                        "model": dict(model),
                        "round": number,
                    }
                )
            now = _now()
            task.payload.setdefault("revision_rounds", []).append(
                {
                    **entry,
                    "round": number,
                    "ruling_role": prior["key"],
                    "ruling_ref": self.done_ref(attempts, prior["key"]),
                    "started_at": now,
                }
            )
            task.version += 1
            task.updated_at = now
            self._event(
                task,
                "revision_round_started",
                note=f"第 {number} 轮返修: {len(entry['issue_ids'])} 个问题"
                + ("(按许可返修硬伤)" if entry.get("auto_hard") else ""),
            )

        _, task, attempts = self._store.mutate(chapter_id, task_id, apply)
        return self._view(task, attempts)

    def add_revision_decision(
        self,
        chapter_id: str,
        task_id: str,
        version: int,
        decision: dict[str, Any],
        check: Callable[[TaskRow, list[AttemptRow]], None],
    ) -> TeamTaskView:
        """Record an author decision on the revision cycle (no model call, no text change)."""

        def apply(task: TaskRow, attempts: list[AttemptRow], _: JobReader) -> None:
            if task.version != version:
                raise TeamTaskConflict(("团队任务已变化，请刷新后再操作",))
            check(task, attempts)
            now = _now()
            task.payload.setdefault("revision_decisions", []).append({**decision, "at": now})
            task.version += 1
            task.updated_at = now
            self._event(task, f"revision_{decision['action']}", note=decision.get("note", "")[:200])

        _, task, attempts = self._store.mutate(chapter_id, task_id, apply)
        return self._view(task, attempts)

    # ------------------------------------------------------------------ recovery

    def recover_interrupted(self) -> int:
        """Reconcile requests marked in flight by an earlier process; never resends."""
        recovered = 0
        for chapter_id, task_id in self._store.running():
            task, attempts = self._store.get(chapter_id, task_id)
            outcomes: dict[str, RoleResult] = {}
            for row in attempts:
                if row.status != "running":
                    continue
                role = self._role(task, row.role_key)
                if not self.registry.has(role["kind"]):
                    continue
                ctx = self._context(task, role, attempts)
                try:
                    outcomes[row.id] = self.registry.get(role["kind"]).read(
                        ctx, str(row.payload.get("ref"))
                    )
                except DomainError:
                    continue

            def apply(
                task: TaskRow,
                attempts: list[AttemptRow],
                _: JobReader,
                outcomes: dict[str, RoleResult] = outcomes,
            ) -> int:
                changed = 0
                for row in attempts:
                    outcome = outcomes.get(row.id)
                    if row.status != "running" or outcome is None:
                        continue
                    row.version += 1
                    row.updated_at = _now()
                    if outcome.state == "completed":
                        row.status = "completed"
                        row.payload["summary"] = outcome.summary
                        row.payload["findings"] = outcome.findings
                        row.payload["output_target_id"] = outcome.output_target_id
                        row.payload["note"] = "重启后核对: 结果已保存，直接使用，未重发"
                    else:
                        row.status = "interrupted"
                        row.payload["error"] = "Interrupted"
                        row.payload["note"] = (
                            "进程中断: 请求可能已发出，费用未明需对账; 未自动重发，可人工重试"
                        )
                    changed += 1
                if changed:
                    self._event(task, "recovered", note=f"{changed} 个进行中的请求已核对")
                return changed

            count, _, _ = self._store.mutate(chapter_id, task_id, apply)
            recovered += count
        return recovered


__all__ = ["TeamTaskService"]
