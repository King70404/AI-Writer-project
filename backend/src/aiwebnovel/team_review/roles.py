"""P2-02 role registry: the interface every model role (岗位) plugs into.

The coordinator (``TeamTaskService``) owns modes, dependencies, permissions, cost caps,
pause/cancel, recovery and retries. A role handler owns only its own request: what it
freezes before sending (its own record, e.g. a consistency review), the exact messages,
the single gateway request and how its stored result reads back. The coordinator never
builds prompts or parses model output, and a handler never decides whether it may send.

Contract for a handler (P2-03 drafter, P2-04 reviewers, P2-05 chief editor, P2-06 revision):

* ``prepare`` freezes everything the request needs in the handler's own store and returns
  a ``PreparedCall``. It must not call a model. ``ref`` is the handler's record id; it is
  also the usage-ledger ``task_id`` of the request, so the coordinator can read the cost.
* ``messages`` returns the exact messages ``send`` would send for ``ref`` (pre-send
  estimate, B-2). It must not call a model.
* ``send`` makes exactly one request through the composed, metered model gateway, under a
  ``usage_attribution`` whose ``task_id`` is ``ref``, with the frozen model snapshot as the
  gateway's expected configuration (so a changed model is refused, never swapped). It must
  never retry, resend, change model or drop work by itself. It may raise; the coordinator
  reads the outcome back with ``read``.
* ``read`` reports the stored state of ``ref`` without calling a model; ``reusable`` lists
  already completed results for the same target and model that the author may reuse.

Candidates and opinions stay candidates: no handler adopts text or confirms facts.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from aiwebnovel.ai_writing.application.models import GenerationMessage
from aiwebnovel.domain.errors import DomainError

ResultState = Literal["ready", "running", "completed", "failed", "missing"]


class TeamRoleUnavailable(DomainError):
    message = "This role is not available yet."


@dataclass(frozen=True, slots=True)
class RoleSpec:
    """Stable description of one role kind."""

    kind: str
    label: str
    description: str
    # Whether the role reads a frozen review target (P2-01) or produces a new draft.
    needs_target: bool = True


@dataclass(frozen=True, slots=True)
class RoleResult:
    """A handler's stored outcome, as far as the coordinator needs it (no text)."""

    ref: str
    state: ResultState
    # Short, text-free summary (counts only), e.g. "3 条意见".
    summary: str = ""
    findings: int | None = None
    error: str | None = None
    # The handler's record no longer matches the current draft (kept for tracing).
    stale: bool = False
    stale_note: str | None = None
    # A role that produces a draft (P2-03/P2-06) names the review target it froze for it,
    # so dependent roles review exactly that draft.
    output_target_id: str | None = None
    model: Mapping[str, str | int] = field(default_factory=dict)
    created_at: str | None = None


@dataclass(frozen=True, slots=True)
class PreparedCall:
    ref: str
    # Snapshot frozen by the handler for this request: id, name, kind, base_url, model,
    # max_output_tokens (the same shape as ``snapshot_model``).
    model: Mapping[str, str | int]


@dataclass(frozen=True, slots=True)
class RoleContext:
    project_id: str
    chapter_id: str
    team_task_id: str
    role_key: str
    profile_id: str
    # The review target this role reads (the task's target or a dependency's output).
    target_id: str | None
    # Completed results of this role's dependencies, by role key.
    dependencies: Mapping[str, RoleResult] = field(default_factory=dict)
    # P2-03: role settings stored on the task (the drafter's mode, request and lengths).
    settings: Mapping[str, Any] = field(default_factory=dict)


class RoleHandler(Protocol):
    spec: RoleSpec

    def prepare(self, context: RoleContext) -> PreparedCall: ...

    def messages(self, context: RoleContext, ref: str) -> tuple[GenerationMessage, ...]: ...

    def send(self, context: RoleContext, ref: str, cloud_consent: bool) -> RoleResult: ...

    def read(self, context: RoleContext, ref: str) -> RoleResult: ...

    def reusable(
        self, context: RoleContext, model: Mapping[str, str | int]
    ) -> tuple[RoleResult, ...]: ...


@dataclass(frozen=True, slots=True)
class PlannedRole:
    key: str
    kind: str
    depends_on: tuple[str, ...] = ()


# Every known role kind, registered or not, so a mode can say which role is still missing.
KNOWN_KINDS: dict[str, tuple[str, str]] = {
    "drafter": ("主笔", "P2-03"),
    "consistency": ("一致性评审", "P2-02"),
    "character_causality": ("人物与因果", "P2-04"),
    "continuity": ("连续性", "P2-04"),
    "language_narrative": ("语言叙事", "P2-04"),
    "chief_editor": ("总编裁决", "P2-05"),
    "chapter_review": ("章末评审", "P2-05"),
    "volume_review": ("卷末评审", "P2-05"),
    "revision": ("定向返修", "P2-06"),
    "revision_recheck": ("返修复核", "P2-06"),
    "revision_rerule": ("总编再裁决", "P2-06"),
}

# P2-06: at most three revision rounds after the chief editor's ruling; each round is one
# revision, one independent recheck and one re-ruling (three requests, three permissions).
MAX_REVISION_ROUNDS = 3
REVISION_ROUND_KINDS = ("revision", "revision_recheck", "revision_rerule")

MODE_LABELS = {"quick_draft": "快速起草", "single_check": "单项检查", "full_team": "完整团队"}
SINGLE_CHECK_KINDS = (
    "consistency",
    "character_causality",
    "continuity",
    "language_narrative",
    "chapter_review",
    "volume_review",
)


def plan_roles(mode: str, check_kind: str | None, has_target: bool) -> tuple[PlannedRole, ...]:
    """The fixed role plan of a mode. Returning fewer roles is never a silent fallback."""
    if mode == "quick_draft":
        return (PlannedRole("drafter", "drafter"),)
    if mode == "single_check":
        return (PlannedRole("check", check_kind or "consistency"),)
    reviewers = ("character_causality", "continuity", "language_narrative")
    lead = () if has_target else (PlannedRole("drafter", "drafter"),)
    upstream = () if has_target else ("drafter",)
    return (
        *lead,
        *(PlannedRole(kind, kind, upstream) for kind in reviewers),
        PlannedRole("chief_editor", "chief_editor", reviewers),
    )


def plan_revision_round(number: int) -> tuple[PlannedRole, ...]:
    """The roles one revision round appends to a full team (P2-06).

    Round ``n`` revises what the previous ruling (the chief editor, or round ``n-1``'s
    re-ruling) left open, then an independent recheck reads the new version and the chief
    editor rules again. The plan is fixed: a missing kind refuses the round, never shrinks it.
    """
    if not 1 <= number <= MAX_REVISION_ROUNDS:
        raise ValueError("revision rounds are numbered 1..3")
    upstream = "chief_editor" if number == 1 else f"rerule_{number - 1}"
    return (
        PlannedRole(f"revision_{number}", "revision", (upstream,)),
        PlannedRole(f"recheck_{number}", "revision_recheck", (f"revision_{number}",)),
        PlannedRole(f"rerule_{number}", "revision_rerule", (f"recheck_{number}",)),
    )


class RoleRegistry:
    """Role kinds available in this process; later tasks register their handlers here."""

    def __init__(self) -> None:
        self._handlers: dict[str, RoleHandler] = {}

    def register(self, handler: RoleHandler) -> None:
        kind = handler.spec.kind
        if kind not in KNOWN_KINDS or kind in self._handlers:
            raise ValueError(f"cannot register role kind {kind!r}")
        self._handlers[kind] = handler

    def get(self, kind: str) -> RoleHandler:
        handler = self._handlers.get(kind)
        if handler is None:
            raise TeamRoleUnavailable
        return handler

    def has(self, kind: str) -> bool:
        return kind in self._handlers

    def label(self, kind: str) -> str:
        handler = self._handlers.get(kind)
        return handler.spec.label if handler else KNOWN_KINDS.get(kind, (kind, ""))[0]
