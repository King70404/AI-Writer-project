"""P2-06 contracts for targeted revision rounds (定向返修和复核).

After the chief editor's ruling the author picks issues; a round then makes three single
requests, each under its own permission: the reviser (返修) proposes a minimal patch for
the chosen issues only, an independent recheck (返修复核) reads the patched version and
says whether each issue is solved and whether the patch introduced a new contradiction,
and the chief editor rules again (总编再裁决). At most three rounds; an unresolved issue
after the third stops the cycle with every version kept for the author.

What the server enforces whatever a model replies:

* A patch may only replace text inside the paragraph of a chosen issue, must match there
  exactly once, may not touch protected excerpts or the quoted sentence of an issue the
  author did not choose, and every character outside the patches stays byte-identical
  (checked again after applying). Patches cannot add or remove line breaks.
* The reviser never judges its own work: its reply has no verdict field and any extra
  field (such as ``"verdict": "pass"``) fails the whole reply. Only the recheck and the
  re-ruling say whether an issue is solved; the re-ruling cannot call an issue solved that
  the recheck did not confirm.
* A new problem the recheck finds inside a patched span is flagged as introduced by the
  revision (for example a new time conflict) and becomes a new issue for the next round.
* Revised versions are review targets (candidates). Adopting text or confirming facts
  stays with the author's existing flows.
"""

from typing import Any, Literal

from pydantic import Field

from aiwebnovel.team_review.reviewer_models import ASPECTS, Strict
from aiwebnovel.team_review.target_models import TargetLocation

REVISION_KIND = "revision"
RECHECK_KIND = "revision_recheck"
RERULE_KIND = "revision_rerule"
REVISION_KINDS = (REVISION_KIND, RECHECK_KIND, RERULE_KIND)
MAX_PATCHES = 30
MAX_REPLACEMENT = 2_000
MAX_SELECTED = 30
RECHECK_ASPECTS: tuple[str, ...] = tuple(
    dict.fromkeys(
        (
            *ASPECTS["character_causality"],
            *ASPECTS["continuity"],
            *ASPECTS["language_narrative"],
        )
    )
)

ISSUE_DECISION_LABELS = {
    "accept": "采信",
    "reject": "驳回",
    "author": "留给作者",
    "needs_evidence": "要求补证",
    "resolved": "已解决",
    "unresolved": "未解决",
    "dismissed": "新问题不成立",
}
CATEGORY_LABELS = {
    "certain_conflict": "确定冲突",
    "possible_risk": "可能风险",
    "aesthetic": "审美建议",
}
RECHECK_LABELS = {"resolved": "已解决", "unresolved": "未解决", "uncertain": "无法确认"}
AUTHOR_ACTION_LABELS = {
    "reject_version": "退回此版本",
    "keep_objection": "保留异议",
    "manual_edit": "作者手改",
    "choose_version": "选定版本去采用",
}

REVISION_NOTE = (
    "返修只产生候选版本: 返修者不判断是否解决，由独立复核与总编再裁决说明; "
    "正文采用与事实确认仍由作者分别走原有流程。"
)
SOFT_NOTE = "可能风险与审美建议默认留给作者，不会按“返修硬伤”自动选入; 作者可以手动勾选。"
INTRODUCED_NOTE = "修复旧伤时引入的新问题(位于本轮补丁处)"
RECHECK_OVERRIDE_NOTE = "独立复核未确认已解决，总编不能单独判为已解决; 已按复核结果改回"
NOT_OPEN_NOTE = "只有未解决的问题才能定为确定冲突，已改为可能风险"
STOP_NOTE = "已用满三轮仍有未解决问题，返修停止; 各版本保留供作者选择或手改。"


class RevisionOutputInvalid(Exception):
    """Internal: why a revision-round reply failed strict validation (kept on the record)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


# ---------------------------------------------------------------------- model replies


class PatchOut(Strict):
    issue_id: str = Field(min_length=1, max_length=60)
    find: str = Field(min_length=1, max_length=MAX_REPLACEMENT)
    replace: str = Field(max_length=MAX_REPLACEMENT)
    note: str = Field(default="", max_length=500)


class UnaddressedOut(Strict):
    issue_id: str = Field(min_length=1, max_length=60)
    reason: str = Field(min_length=1, max_length=500)


class RevisionReply(Strict):
    """No verdict, score or pass field exists: an extra field fails the reply."""

    summary: str = Field(max_length=1000)
    patches: list[PatchOut] = Field(min_length=1, max_length=MAX_PATCHES)
    unaddressed: list[UnaddressedOut] = Field(default_factory=list, max_length=MAX_SELECTED)


class RecheckItemOut(Strict):
    issue_id: str = Field(min_length=1, max_length=60)
    status: Literal["resolved", "unresolved", "uncertain"]
    # Where the problem still sits in the revised text (required when unresolved).
    quote: str = Field(default="", max_length=500)
    note: str = Field(max_length=1000)


class NewIssueOut(Strict):
    quote: str = Field(min_length=1, max_length=500)
    aspect: str = Field(min_length=1, max_length=20)
    problem: str = Field(min_length=1, max_length=1000)
    evidence_quote: str = Field(min_length=1, max_length=500)
    category: Literal["certain_conflict", "possible_risk", "aesthetic"]


class RecheckReply(Strict):
    summary: str = Field(max_length=1000)
    items: list[RecheckItemOut] = Field(min_length=1, max_length=MAX_SELECTED)
    new_issues: list[NewIssueOut] = Field(default_factory=list, max_length=10)


class ReruleOut(Strict):
    issue_id: str = Field(min_length=1, max_length=60)
    decision: Literal["resolved", "unresolved", "author", "needs_evidence", "dismissed"]
    category: Literal["certain_conflict", "possible_risk", "aesthetic"]
    reason: str = Field(min_length=1, max_length=1500)
    evidence_request: str = Field(default="", max_length=1000)


class ReruleReply(Strict):
    summary: str = Field(max_length=1000)
    rulings: list[ReruleOut] = Field(min_length=1, max_length=MAX_SELECTED + 10)


# ---------------------------------------------------------------------- requests


class StartRound(Strict):
    # Issues the author chose (ids from the issue list). Empty with ``auto_hard``.
    issue_ids: list[str] = Field(default_factory=list, max_length=MAX_SELECTED)
    # Choose every accepted certain conflict ("hard" issue) and nothing soft.
    auto_hard: bool = False
    # Model for the round's three roles; defaults to the chief editor's.
    profile_id: str | None = Field(default=None, min_length=1, max_length=80)


class AuthorDecision(Strict):
    action: Literal["reject_version", "keep_objection", "manual_edit", "choose_version"]
    # Version number for reject/choose (0 = the original reviewed draft).
    version_number: int | None = Field(default=None, ge=0, le=3)
    issue_id: str | None = Field(default=None, min_length=1, max_length=60)
    note: str = Field(default="", max_length=1000)


# ---------------------------------------------------------------------- views


class IssueView(Strict):
    id: str
    source: Literal["ruling", "addition", "carried", "new"]
    opinion_ids: list[str]
    quote: str
    aspect: str
    problem: str
    suggestion: str
    decision: str
    decision_label: str
    category: str
    category_label: str
    hard: bool
    selectable: bool
    note: str | None
    introduced_by_revision: bool
    author_action: str | None
    author_action_label: str | None


class PatchView(Strict):
    issue_id: str
    find: str
    replace: str
    note: str
    old_start: int
    old_end: int
    new_start: int
    new_end: int
    piece_label: str
    paragraph: int | None


class VersionView(Strict):
    number: int
    label: str
    target_id: str
    status: Literal["current", "changed"]
    reasons: list[str]
    text: str
    characters: int
    round: int | None
    patches: list[PatchView]
    rejected: bool
    chosen: bool


class RecheckItemView(Strict):
    issue_id: str
    status: str
    status_label: str
    quote: str
    note: str
    locations: list[TargetLocation]


class NewIssueView(Strict):
    id: str
    quote: str
    aspect: str
    problem: str
    evidence_quote: str
    category: str
    category_label: str
    introduced_by_revision: bool
    note: str | None
    locations: list[TargetLocation]


class ReruleView(Strict):
    issue_id: str
    decision: str
    decision_label: str
    category: str
    category_label: str
    model_decision: str
    reason: str
    evidence_request: str
    notes: list[str]


class RoundRoleView(Strict):
    key: str
    kind: str
    label: str
    state: str
    reason: str | None
    sendable: bool
    ref: str | None
    model: dict[str, Any] | None
    status: str | None
    error: str | None
    failure_reason: str | None
    raw_reply: str | None


class RoundView(Strict):
    round: int
    issue_ids: list[str]
    auto_hard: bool
    skipped_soft: list[str]
    started_at: str
    roles: list[RoundRoleView]
    revision_summary: str | None
    patches: list[PatchView]
    unaddressed: list[dict[str, str]]
    recheck_summary: str | None
    recheck_items: list[RecheckItemView]
    new_issues: list[NewIssueView]
    rerule_summary: str | None
    rulings: list[ReruleView]
    outcome: Literal["pending", "resolved", "unresolved"]
    outcome_note: str


class DecisionView(Strict):
    at: str
    action: str
    action_label: str
    version_number: int | None
    issue_id: str | None
    note: str


class RevisionCycleView(Strict):
    task_id: str
    chapter_id: str
    task_version: int
    status: Literal["awaiting_ruling", "open", "in_round", "resolved", "stopped", "rejected"]
    status_note: str
    max_rounds: int
    rounds_used: int
    can_start: bool
    blockers: list[str]
    issues: list[IssueView]
    versions: list[VersionView]
    rounds: list[RoundView]
    decisions: list[DecisionView]
    chosen_version: int | None
    requests_sent: int
    planned_requests: int
    cost_note: str
    model_note: str
    note: str
    soft_note: str
