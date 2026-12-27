"""P2-04 contracts for the three independent reviewer roles (三岗独立审阅).

Each reviewer (人物与因果、连续性、语言叙事) answers one frozen review target with one
strictly parsed JSON reply: an overall verdict (issues / no issues / insufficient evidence)
and opinions. Every opinion quotes the reviewed text verbatim, names its aspect, separates
the nature of the problem (fact conflict, deliberate lie, character misbelief, author gap,
craft, undecidable) from how sure the reviewer is (certain conflict, possible risk,
aesthetic suggestion), cites evidence, impact, a suggestion, a disposition (revise, keep
on purpose, needs evidence) and its uncertainty. No opinion passes or vetoes a draft.
"""

from collections.abc import Sequence
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from aiwebnovel.domain.errors import DomainError
from aiwebnovel.team_review.target_models import TargetLocation

ReviewerKind = Literal["character_causality", "continuity", "language_narrative"]
REVIEWER_KINDS: tuple[ReviewerKind, ...] = (
    "character_causality",
    "continuity",
    "language_narrative",
)
# P2-05: chapter-end and volume-end reviews (章末/卷末评审) reuse the reviewer record,
# request and strict parse, with their own aspects, plan/summary material and rules.
ARC_KINDS: tuple[str, ...] = ("chapter_review", "volume_review")
ReviewOperation = Literal[
    "character_review",
    "continuity_review",
    "language_review",
    "chapter_review",
    "volume_review",
    "chief_editor_review",
    "revision",
    "revision_recheck",
    "revision_rerule",
]
OPERATIONS: dict[str, ReviewOperation] = {
    "character_causality": "character_review",
    "continuity": "continuity_review",
    "language_narrative": "language_review",
    "chapter_review": "chapter_review",
    "volume_review": "volume_review",
    "chief_editor": "chief_editor_review",
    # P2-06 revision rounds (定向返修、返修复核、总编再裁决).
    "revision": "revision",
    "revision_recheck": "revision_recheck",
    "revision_rerule": "revision_rerule",
}
LABELS = {
    "character_causality": "人物与因果",
    "continuity": "连续性",
    "language_narrative": "语言叙事",
    "chapter_review": "章末评审",
    "volume_review": "卷末评审",
    "chief_editor": "总编裁决",
    "revision": "定向返修",
    "revision_recheck": "返修复核",
    "revision_rerule": "总编再裁决",
}
ASPECTS: dict[str, tuple[str, ...]] = {
    "character_causality": ("动机", "利益", "选择", "代价", "因果"),
    "continuity": ("时间", "位置", "资源", "关系", "认知", "信息传播"),
    "language_narrative": (
        "口吻",
        "节奏",
        "视角",
        "套话",
        "解释过度",
        "重复动作",
        "重复句",
        "跨章句式",
    ),
    "chapter_review": (
        "开篇承诺",
        "有效推进",
        "紧张与舒缓",
        "高潮代价",
        "伏笔兑现",
        "追读理由",
        "套路重复",
    ),
    "volume_review": (
        "开篇承诺",
        "有效推进",
        "紧张与舒缓",
        "高潮代价",
        "伏笔兑现",
        "追读理由",
        "套路重复",
    ),
}
# Which material sources each role receives (names from the P1-04 selection).
ROLE_SOURCES: dict[str, tuple[str, ...]] = {
    "character_causality": (
        "character_situation",
        "character_knowledge",
        "story_causes",
        "open_actions",
    ),
    "continuity": (
        "character_knowledge",
        "character_situation",
        "story_causes",
        "story_terms",
        "previous_chapter",
        "due_threads",
    ),
    "language_narrative": ("character_situation", "previous_chapter"),
    "chapter_review": ("previous_chapter", "due_threads", "open_actions"),
    "volume_review": ("due_threads", "open_actions"),
}
ROLE_FACTS = {
    "character_causality": True,
    "continuity": True,
    "language_narrative": False,
    "chapter_review": False,
    "volume_review": False,
}
SOURCE_LABELS = {
    "character_situation": "处境",
    "character_knowledge": "认知与信息传播",
    "story_causes": "前因",
    "open_actions": "未完行动",
    "story_terms": "名物",
    "previous_chapter": "上文",
    "due_threads": "到期伏笔",
    "story_memory": "已确认事实",
    "volume_outline": "本卷章节与卷纲",
    "book_plan": "全书分卷计划(主线、阶段与伏笔)",
    "layered_summaries": "分层摘要",
    "transferable_methods": "作者选用的可迁移方法(只用于判断操作是否落实，不要求借用范文)",
}
PACING_LABELS = {
    "quiet": "安静/收束",
    "transition": "过渡",
    "rising": "推进/升级",
    "climax": "高潮",
    "unknown": "难以判断",
}
QUIET_PACING = ("quiet", "transition")
# Aspects a quiet chapter may legitimately leave low: never a certain conflict there.
QUIET_ASPECTS = ("紧张与舒缓", "追读理由", "高潮代价")
QUIET_DEMANDS = ("反转", "爆点", "高潮", "钩子", "悬念", "打脸")
QUIET_NOTE = "安静或过渡章节可以合理收束，不要求每章反转或高潮; 已改为审美建议"
# Reader expectation and commercial effect are hypotheses, never established facts.
ASSUMPTION_WORDS = (
    "读者期待",
    "读者会",
    "读者可能",
    "读者反应",
    "读者想",
    "追读",
    "留存",
    "订阅",
    "商业",
    "市场",
    "爽感",
    "爽点",
    "期待感",
    "流量",
    "付费",
    "弃书",
)
ASSUMPTION_NOTE = "涉及读者期待或商业效果，只能作为假设(服务端标注)"
ASSUMPTION_DOWNGRADE_NOTE = "假设不能定为确定冲突，已降为可能风险"
NATURE_LABELS = {
    "fact_conflict": "事实冲突",
    "deliberate_lie": "故意谎言",
    "character_misbelief": "角色误信",
    "author_gap": "作者留白",
    "craft": "写法问题",
    "uncertain": "难以判断",
}
JUDGEMENT_LABELS = {
    "certain_conflict": "确定冲突",
    "possible_risk": "可能风险",
    "aesthetic": "审美建议",
}
DISPOSITION_LABELS = {"revise": "修改", "keep": "建议保留", "needs_evidence": "需补证"}
VERDICT_LABELS = {
    "issues": "有问题",
    "no_issues": "无问题",
    "insufficient_evidence": "证据不足",
}
STATS_DOWNGRADE_NOTE = "仅以结构统计为证据，已由确定冲突降为可能风险(结构统计只作线索)"

MAX_REVIEWS_PER_CHAPTER = 300
MAX_OPINIONS = 50
MAX_REPLY_CHARACTERS = 40_000
MAX_RAW_REPLY = 8_000
MAX_OUTPUT = 24_000


class TeamReviewNotFound(DomainError):
    message = "The team review record is unavailable."


class TeamReviewConflict(DomainError):
    message = "The team review cannot be prepared or sent in its current state."

    def __init__(self, reasons: Sequence[str] = ()) -> None:
        super().__init__()
        self.reasons = tuple(reasons)


class TeamReviewOutputInvalid(DomainError):
    """The reply was not the required JSON or quoted text that is not in the target."""

    message = "The reviewer reply failed strict validation; the raw reply is kept."


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


# ---------------------------------------------------------------------- model reply


class EvidenceOut(Strict):
    # text: the reviewed text; material: the role's frozen material; fact: a confirmed fact;
    # stats: the local structure statistics (language role only, clues only).
    kind: Literal["text", "material", "fact", "stats"]
    quote: str | None = Field(default=None, max_length=500)
    fact_id: str | None = Field(default=None, max_length=60)


class OpinionOut(Strict):
    quote: str = Field(min_length=1, max_length=500)
    occurrence: int | None = Field(default=None, ge=1)
    aspect: str = Field(min_length=1, max_length=20)
    nature: Literal[
        "fact_conflict", "deliberate_lie", "character_misbelief", "author_gap", "craft", "uncertain"
    ]
    judgement: Literal["certain_conflict", "possible_risk", "aesthetic"]
    evidence: list[EvidenceOut] = Field(min_length=1, max_length=10)
    impact: str = Field(max_length=1000)
    suggestion: str = Field(max_length=1000)
    disposition: Literal["revise", "keep", "needs_evidence"]
    uncertainty: Literal["low", "medium", "high"]
    uncertainty_note: str = Field(default="", max_length=500)


class ReviewReply(Strict):
    verdict: Literal["issues", "no_issues", "insufficient_evidence"]
    summary: str = Field(max_length=1000)
    opinions: list[OpinionOut] = Field(max_length=MAX_OPINIONS)


class ArcOpinionOut(OpinionOut):
    # Reader expectation / commercial effect: a hypothesis, not a finding.
    assumption: bool = False
    assumption_note: str = Field(default="", max_length=500)


class ArcReviewReply(Strict):
    verdict: Literal["issues", "no_issues", "insufficient_evidence"]
    summary: str = Field(max_length=1000)
    # What this chapter/volume ending is for; a quiet ending is legitimate.
    pacing: Literal["quiet", "transition", "rising", "climax", "unknown"]
    opinions: list[ArcOpinionOut] = Field(max_length=MAX_OPINIONS)


# ---------------------------------------------------------------------- views


class EvidenceView(Strict):
    kind: str
    quote: str | None
    fact_id: str | None


class OpinionView(Strict):
    quote: str
    occurrence: int | None
    aspect: str
    nature: str
    nature_label: str
    judgement: str
    judgement_label: str
    evidence: list[EvidenceView]
    impact: str
    suggestion: str
    disposition: str
    disposition_label: str
    uncertainty: str
    uncertainty_note: str
    downgraded: bool
    downgrade_note: str | None
    locations: list[TargetLocation]
    # P2-05 chapter/volume reviews only.
    assumption: bool = False
    assumption_note: str = ""
    notes: list[str] = Field(default_factory=list)


class MaterialSummary(Strict):
    source: str
    label: str
    characters: int
    references: int


class StatsLine(Strict):
    kind: str
    text: str
    count: int
    # Repeated sentences only: every occurrence in the target.
    locations: list[TargetLocation] = Field(default_factory=list)


class TargetSummary(Strict):
    id: str
    kind: str
    label: str
    fingerprint: str
    characters: int
    pieces: int
    stale: bool
    stale_note: str | None


class TeamReviewView(Strict):
    id: str
    chapter_id: str
    kind: str
    label: str
    operation: str
    status: Literal["ready", "running", "completed", "failed", "interrupted"]
    version: int
    model: dict[str, Any]
    target: TargetSummary
    material: list[MaterialSummary]
    fact_ids: list[str]
    stats: list[StatsLine]
    stats_note: str | None
    verdict: str | None
    verdict_label: str | None
    summary: str | None
    opinions: list[OpinionView]
    # P2-05 chapter/volume reviews: the reviewer's reading of the ending's pacing.
    pacing: str | None = None
    pacing_label: str | None = None
    error: str | None
    raw_reply: str | None
    raw_reply_truncated: bool
    independence_note: str
    note: str
    created_at: str
    updated_at: str
