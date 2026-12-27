"""P2-02 team task (团队任务) contracts: modes, roles, permissions, cost caps and recovery.

A team task never stores manuscript text, facts or money of its own. Spending is read
from the usage ledger by each attempt's request id; the task only keeps the author's cap,
the conservative reservation of a request in flight and the estimate the author approved.
"""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from aiwebnovel.domain.errors import DomainError

TeamMode = Literal["quick_draft", "single_check", "full_team"]
TaskStatus = Literal["active", "paused", "cancelled"]
AttemptStatus = Literal[
    "prepared",
    "running",
    "completed",
    "failed",
    "timeout",
    "interrupted",
    "budget_refused",
    "cancelled",
    "discarded",
    "reused",
]
RoleState = Literal[
    "unavailable",
    "waiting",
    "blocked",
    "pending",
    "prepared",
    "running",
    "completed",
    "reused",
    "failed",
    "timeout",
    "interrupted",
    "budget_refused",
    "cancelled",
]
# Sent attempts per role (an author retry is a new attempt and a new permission).
MAX_SENT_ATTEMPTS = 3
MAX_ATTEMPTS_PER_ROLE = 6
MAX_TASKS_PER_CHAPTER = 200
MAX_EVENTS = 200

KEY_PATTERN = r"^[A-Za-z0-9_-]+$"
AMOUNT_PATTERN = r"^(?:0|[1-9][0-9]{0,8})(?:\.[0-9]{1,6})?$"


class TeamTaskInvalid(DomainError):
    message = "The team task request is invalid."


class TeamTaskNotFound(DomainError):
    message = "The team task was not found."


class TeamTaskConflict(DomainError):
    message = "The team task changed or does not allow this step now."

    def __init__(self, reasons: tuple[str, ...] = ()) -> None:
        super().__init__()
        self.reasons = reasons


class TeamRolesMissing(DomainError):
    message = "Some roles of this mode are not available yet; nothing was created."

    def __init__(self, missing: tuple[str, ...]) -> None:
        super().__init__()
        self.missing = missing


class TeamModelChanged(DomainError):
    message = "The role's model configuration changed. Confirm the new model explicitly."

    def __init__(self, before: dict[str, Any], after: dict[str, Any]) -> None:
        super().__init__()
        self.before = before
        self.after = after


class TeamBudgetInsufficient(DomainError):
    message = "The team task's cost cap cannot cover this request; nothing was sent."

    def __init__(self, details: dict[str, Any]) -> None:
        super().__init__()
        self.details = details


class TeamConsentRequired(DomainError):
    message = "This role uses a cloud model; explicit consent is required for this request."


class TeamEstimateChanged(DomainError):
    message = "The pre-send estimate is higher than the one approved; review it again."

    def __init__(self, details: dict[str, Any]) -> None:
        super().__init__()
        self.details = details


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class DrafterSettings(Strict):
    """P2-03: optional settings for the drafter role (主笔), stored on the task."""

    mode: Literal["unit", "chapter"] = "unit"
    instruction: str = Field(default="", max_length=4000)
    scene_id: str | None = Field(
        default=None, min_length=1, max_length=60, pattern=r"^[A-Za-z0-9_-]+$"
    )
    scene_version: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    length_min: int | None = Field(default=None, ge=1, le=8000)
    length_max: int | None = Field(default=None, ge=1, le=8000)
    length_cap: int | None = Field(default=None, ge=1, le=8000)
    chapter_min: int | None = Field(default=None, ge=1, le=20000)
    chapter_max: int | None = Field(default=None, ge=1, le=20000)


class CreateTeamTask(Strict):
    mode: TeamMode
    target_id: str | None = Field(default=None, min_length=1, max_length=36)
    check_kind: str | None = Field(default=None, max_length=30)
    profile_id: str = Field(default="default-local", min_length=1, max_length=40)
    # Per-role model choice; roles not named use ``profile_id``.
    role_profiles: dict[str, str] = Field(default_factory=dict, max_length=10)
    cost_limit: str | None = Field(default=None, pattern=AMOUNT_PATTERN)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    writing_job_id: str | None = Field(default=None, min_length=36, max_length=36)
    # P2-03: only for modes whose plan has the drafter (quick draft, full team without target).
    drafter: DrafterSettings | None = None
    idempotency_key: str = Field(min_length=8, max_length=100, pattern=KEY_PATTERN)


class PrepareRole(Strict):
    # Only an explicit choice changes a role's model; the change is recorded.
    profile_id: str | None = Field(default=None, min_length=1, max_length=40)
    accept_model_change: bool = False


class SendRole(Strict):
    attempt_id: str = Field(min_length=36, max_length=36)
    expected_version: int = Field(ge=1)
    cloud_consent: bool = False
    # The conservative estimate the author saw; a higher estimate at send time refuses.
    approved_cost_upper: str | None = Field(default=None, pattern=AMOUNT_PATTERN)
    idempotency_key: str = Field(min_length=8, max_length=100, pattern=KEY_PATTERN)


class ReuseRole(Strict):
    source_ref: str = Field(min_length=1, max_length=60)


class ModelView(Strict):
    id: str
    name: str
    kind: str
    base_url: str
    model: str
    max_output_tokens: int


class EstimateView(Strict):
    cost_upper: str | None
    currency: str | None
    decision: str
    reasons: list[str]
    input_tokens_upper: int
    output_tokens_upper: int


class CostView(Strict):
    currency: str | None
    attempts: int
    settled: str
    upper: str
    # Requests sent without any price, or whose cost is not known yet.
    unpriced_attempts: int
    pending_attempts: int


class AttemptView(Strict):
    id: str
    sequence: int
    status: AttemptStatus
    version: int
    ref: str | None
    model: ModelView | None
    model_change: dict[str, Any] | None
    estimate: EstimateView | None
    cloud_consent: bool | None
    approved_cost_upper: str | None
    permitted_at: str | None
    reserved: str | None
    error: str | None
    summary: str
    findings: int | None
    reused_from: str | None
    note: str | None
    cost: CostView | None
    created_at: str
    updated_at: str


class ReusableView(Strict):
    ref: str
    summary: str
    created_at: str | None


class RoleView(Strict):
    key: str
    kind: str
    label: str
    stage: str
    available: bool
    depends_on: list[str]
    profile_id: str
    model: ModelView | None
    state: RoleState
    reason: str | None
    sendable: bool
    attempts: list[AttemptView]
    result_ref: str | None
    result_summary: str | None
    result_stale: bool
    result_note: str | None
    output_target_id: str | None
    reusable: list[ReusableView]
    sent_attempts: int


class UnfinishedView(Strict):
    key: str
    label: str
    state: RoleState
    reason: str


class ModelUseView(Strict):
    name: str
    kind: str
    model: str
    roles: list[str]


class TaskCostView(Strict):
    currency: str | None
    limit: str | None
    settled: str
    upper: str
    reserved: str
    remaining: str | None
    unpriced_attempts: int
    pending_attempts: int
    note: str


class TargetStateView(Strict):
    id: str
    kind: str
    label: str
    status: str
    reasons: list[str]
    fingerprint: str


class TeamTaskView(Strict):
    id: str
    project_id: str
    chapter_id: str
    mode: TeamMode
    mode_label: str
    check_kind: str | None
    status: TaskStatus
    version: int
    progress: Literal["completed", "incomplete", "cancelled"]
    progress_note: str
    target: TargetStateView | None
    writing_job_id: str | None
    roles: list[RoleView]
    sendable: list[str]
    unfinished: list[UnfinishedView]
    planned_requests: int
    requests_sent: int
    cost: TaskCostView
    models: list[ModelUseView]
    independence_note: str
    events: list[dict[str, Any]]
    created_at: str
    updated_at: str
    # P2-03: the drafter settings the author gave at creation (None when not given).
    drafter: dict[str, Any] | None = None


class TeamTaskList(Strict):
    chapter_id: str
    items: list[TeamTaskView]


class ModeRoleOption(Strict):
    key: str
    kind: str
    label: str
    stage: str
    available: bool
    depends_on: list[str]


class ModeOption(Strict):
    mode: TeamMode
    label: str
    description: str
    available: bool
    needs_target: bool
    check_kinds: list[ModeRoleOption]
    roles: list[ModeRoleOption]
    missing: list[str]
    planned_requests: int
    cost_example: str


class TeamOptions(Strict):
    chapter_id: str
    modes: list[ModeOption]
    note: str
