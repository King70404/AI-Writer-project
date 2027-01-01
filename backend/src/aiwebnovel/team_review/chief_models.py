"""P2-05 contracts for the chief editor (总编裁决).

The chief editor reads only what its dependencies produced (the three reviewer records)
plus the frozen review target and the reviewers' frozen material. It merges duplicate
opinions and rules on every reviewer opinion exactly once: accept (采信), reject (驳回),
leave to the author (留给作者) or ask for evidence (要求补证). It separates certain
conflicts, possible risks and aesthetic suggestions, decides by evidence rather than by
how many reviewers agree, marks reader expectation and commercial effect as assumptions,
and never gives a pass. A problem no reviewer raised can only be a chief-editor addition
that asks for evidence; it can never be a certain conflict.
"""

from typing import Any, Literal

from pydantic import Field

from aiwebnovel.team_review.reviewer_models import Strict, TargetSummary
from aiwebnovel.team_review.target_models import TargetLocation

CHIEF_KIND = "chief_editor"
CHIEF_DEPENDENCIES = ("character_causality", "continuity", "language_narrative")
MAX_RULINGS = 150
MAX_ADDITIONS = 10
MAX_CHIEF_MATERIAL = 40_000

DECISION_LABELS = {
    "accept": "采信",
    "reject": "驳回",
    "author": "留给作者",
    "needs_evidence": "要求补证",
}
CATEGORY_LABELS = {
    "certain_conflict": "确定冲突",
    "possible_risk": "可能风险",
    "aesthetic": "审美建议",
}
# How a reviewer opinion is supported, judged by the server from its validated evidence.
STRENGTH_LABELS = {
    "fact": "有事实或资料证据",
    "text": "有正文证据",
    "none": "无独立证据(只有原句本身或结构统计)",
}
UNSUPPORTED_NOTE = "合并的岗位意见都没有独立证据，票数不能代替证据; 已由确定冲突降为可能风险"
NOT_ACCEPTED_NOTE = "未采信的意见不能定为确定冲突，已改为可能风险"
ADDITION_NOTE = "总编新增，未出现在岗位意见中; 只能要求补证，不能定为确定冲突"
ADDITION_DOWNGRADE_NOTE = "总编新增不能定为确定冲突，已降为可能风险"
CHIEF_NOTE = (
    "总编裁决只是建议，不是通过结论; 是否修改正文或事实由作者决定。裁决按证据而不是按岗位票数。"
)


class RulingOut(Strict):
    opinion_ids: list[str] = Field(min_length=1, max_length=20)
    decision: Literal["accept", "reject", "author", "needs_evidence"]
    category: Literal["certain_conflict", "possible_risk", "aesthetic"]
    reason: str = Field(min_length=1, max_length=1500)
    evidence_request: str = Field(default="", max_length=1000)
    assumption: bool = False
    assumption_note: str = Field(default="", max_length=500)


class AdditionOut(Strict):
    quote: str = Field(min_length=1, max_length=500)
    occurrence: int | None = Field(default=None, ge=1)
    concern: str = Field(min_length=1, max_length=1000)
    category: Literal["certain_conflict", "possible_risk", "aesthetic"]
    evidence_request: str = Field(min_length=1, max_length=1000)


class ChiefReply(Strict):
    summary: str = Field(max_length=1500)
    rulings: list[RulingOut] = Field(max_length=MAX_RULINGS)
    additions: list[AdditionOut] = Field(default_factory=list, max_length=MAX_ADDITIONS)


# ---------------------------------------------------------------------- views


class RuledOpinion(Strict):
    id: str
    role: str
    role_label: str
    review_id: str
    quote: str
    aspect: str
    nature_label: str
    judgement_label: str
    disposition_label: str
    strength: str
    strength_label: str
    evidence: list[dict[str, Any]]
    suggestion: str


class RulingView(Strict):
    opinions: list[RuledOpinion]
    merged: bool
    roles: list[str]
    decision: str
    decision_label: str
    category: str
    category_label: str
    model_category: str
    reason: str
    evidence_request: str
    assumption: bool
    assumption_note: str
    evidenced: int
    unsupported: int
    notes: list[str]


class AdditionView(Strict):
    quote: str
    occurrence: int | None
    concern: str
    category: str
    category_label: str
    decision: Literal["needs_evidence"]
    decision_label: str
    evidence_request: str
    notes: list[str]
    locations: list[TargetLocation]


class ReviewerInput(Strict):
    role: str
    role_label: str
    review_id: str
    verdict_label: str
    summary: str
    opinions: int
    model: dict[str, Any]


class ChiefRulingView(Strict):
    target_text: str
    id: str
    chapter_id: str
    kind: Literal["chief_editor"]
    label: str
    operation: str
    status: Literal["ready", "running", "completed", "failed", "interrupted"]
    version: int
    model: dict[str, Any]
    target: TargetSummary
    reviewers: list[ReviewerInput]
    opinions: list[RuledOpinion]
    summary: str | None
    rulings: list[RulingView]
    additions: list[AdditionView]
    counts: dict[str, int]
    error: str | None
    raw_reply: str | None
    raw_reply_truncated: bool
    model_note: str
    note: str
    created_at: str
    updated_at: str
