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
OPERATIONS: dict[str, Literal["character_review", "continuity_review", "language_review"]] = {
    "character_causality": "character_review",
    "continuity": "continuity_review",
    "language_narrative": "language_review",
}
LABELS = {
    "character_causality": "人物与因果",
    "continuity": "连续性",
    "language_narrative": "语言叙事",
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
}
ROLE_FACTS = {"character_causality": True, "continuity": True, "language_narrative": False}
SOURCE_LABELS = {
    "character_situation": "处境",
    "character_knowledge": "认知与信息传播",
    "story_causes": "前因",
    "open_actions": "未完行动",
    "story_terms": "名物",
    "previous_chapter": "上文",
    "due_threads": "到期伏笔",
    "story_memory": "已确认事实",
}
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
    error: str | None
    raw_reply: str | None
    raw_reply_truncated: bool
    independence_note: str
    note: str
    created_at: str
    updated_at: str
