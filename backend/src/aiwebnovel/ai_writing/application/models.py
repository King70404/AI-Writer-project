"""Immutable internal messages, candidates, and transparent context metadata."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from aiwebnovel.ai_writing.errors import AIProviderInvalidResponse, InvalidAIInput
from aiwebnovel.novel_structure.errors import InvalidManuscriptContent
from aiwebnovel.novel_structure.values import ManuscriptContent

MAX_INSTRUCTION_CHARACTERS = 4_000
MAX_REWRITE_CHARACTERS = 50_000
MAX_GENERATED_CHARACTERS = 50_000
MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}\Z")


def validate_text(value: object, *, limit: int, allow_empty: bool = False) -> str:
    if type(value) is not str or len(value) > limit:
        raise InvalidAIInput
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise InvalidAIInput
    try:
        normalized = str(ManuscriptContent(value))
    except InvalidManuscriptContent:
        raise InvalidAIInput from None
    if not allow_empty and not normalized.strip():
        raise InvalidAIInput
    return normalized


@dataclass(frozen=True, slots=True)
class GenerationMessage:
    role: Literal["system", "user"]
    content: str


MAX_REPORTED_TOKENS = 1_000_000_000


@dataclass(frozen=True, slots=True)
class ProviderUsage:
    """Token counts exactly as the provider reported them; ``None`` means not reported."""

    input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None
    cached_input_tokens: int | None = None
    cache_write_tokens: int | None = None
    cache_details_status: Literal["not_reported", "reported", "invalid"] = "not_reported"


def _reported_count(value: object) -> int | None:
    if type(value) is int and 0 <= value <= MAX_REPORTED_TOKENS:
        return value
    return None


def parse_provider_usage(data: object) -> ProviderUsage | None:
    """Read an OpenAI-compatible ``usage`` object without guessing missing values.

    Malformed or absent usage is reported as ``None`` (unknown), never as zero, and
    never fails an otherwise valid response.
    """
    if type(data) is not dict:
        return None
    usage = data.get("usage")
    if type(usage) is not dict:
        return None
    input_tokens = _reported_count(usage.get("prompt_tokens", usage.get("input_tokens")))
    output_tokens = _reported_count(usage.get("completion_tokens", usage.get("output_tokens")))
    total_tokens = _reported_count(usage.get("total_tokens"))
    if input_tokens is None and output_tokens is None and total_tokens is None:
        return None
    details = usage.get("prompt_tokens_details", usage.get("input_tokens_details"))
    status: Literal["not_reported", "reported", "invalid"] = "not_reported"
    cached = written = None
    details_present = "prompt_tokens_details" in usage or "input_tokens_details" in usage
    if details_present:
        if type(details) is not dict:
            status = "invalid"
        elif any(
            key in details
            for key in ("cached_tokens", "cache_creation_tokens", "cache_write_tokens")
        ):
            status = "reported"
            cached = _reported_count(details.get("cached_tokens"))
            written = _reported_count(
                details.get("cache_creation_tokens", details.get("cache_write_tokens"))
            )
            if ("cached_tokens" in details and cached is None) or (
                any(key in details for key in ("cache_creation_tokens", "cache_write_tokens"))
                and written is None
            ):
                status = "invalid"
            if (cached or 0) + (written or 0) > (
                input_tokens if input_tokens is not None else MAX_REPORTED_TOKENS
            ):
                status = "invalid"
            if (
                "cache_creation_tokens" in details
                and "cache_write_tokens" in details
                and details["cache_creation_tokens"] != details["cache_write_tokens"]
            ):
                status = "invalid"
    if (
        "prompt_tokens_details" in usage
        and "input_tokens_details" in usage
        and usage["prompt_tokens_details"] != usage["input_tokens_details"]
    ):
        status = "invalid"
    if any(key in usage for key in ("cache_read_input_tokens", "cache_creation_input_tokens")):
        # These providers can exclude cache from input_tokens; do not guess inclusive semantics.
        status = "invalid"
    return ProviderUsage(input_tokens, output_tokens, total_tokens, cached, written, status)


@dataclass(frozen=True, slots=True)
class GeneratedText:
    text: str
    model: str
    usage: ProviderUsage | None = None

    def __post_init__(self) -> None:
        try:
            normalized = validate_text(self.text, limit=MAX_GENERATED_CHARACTERS)
        except InvalidAIInput:
            raise AIProviderInvalidResponse from None
        if type(self.model) is not str or not MODEL_NAME.fullmatch(self.model):
            raise AIProviderInvalidResponse
        if self.usage is not None and type(self.usage) is not ProviderUsage:
            raise AIProviderInvalidResponse
        object.__setattr__(self, "text", normalized)


class TextGenerationProvider(Protocol):
    def generate(self, messages: tuple[GenerationMessage, ...]) -> GeneratedText: ...


@dataclass(frozen=True, slots=True)
class ContextSource:
    source: str
    references: tuple[tuple[str, str], ...]
    text: str
    reason: str
    omitted_reason: str | None
    truncated: bool


@dataclass(frozen=True, slots=True)
class MethodSource(ContextSource):
    """A group of whole methods, used only while constructing a frozen context."""

    required: bool


@dataclass(frozen=True, slots=True)
class SelectionItem:
    """P1-04: one candidate material and what happened to it in this request.

    ``key`` is ``kind:id`` (``fact:…``, ``event:…``, ``stance:…``, ``state:…``,
    ``thread:…``, ``goal:…``, ``entity:…``, ``chapter:…``, ``source:…``). ``references``
    are the exact source versions the included text was read from. ``visibility`` says
    whose view the text is written for: ``narrative`` (already in the manuscript),
    ``character`` (one character's belief, not objective fact), ``reader_known`` (the
    reader knows, the characters do not), ``truth`` (reviewer only, marked as truth),
    ``plan`` (author plan).
    """

    key: str
    kind: str
    title: str
    decision: str  # "included" | "omitted"
    reason: str
    source: str
    required: bool = False
    pinned: bool = False
    characters: int = 0
    visibility: str = "narrative"
    references: tuple[tuple[str, str], ...] = ()
    matched_terms: tuple[str, ...] = ()

    @classmethod
    def from_payload(cls, data: Mapping[str, Any]) -> "SelectionItem":
        return cls(
            **{
                **data,
                "references": tuple(tuple(item) for item in data.get("references") or ()),
                "matched_terms": tuple(data.get("matched_terms") or ()),
            }
        )


@dataclass(frozen=True, slots=True)
class SelectionManifest:
    """P1-04: the material selection frozen with one prepared request.

    It records the request's filters (purpose, branch, story time point, viewpoint), the
    retrieval mode actually used, the author's pin/exclude policy version and every
    included and omitted item with its reason, so the preview can explain the request and
    the send can re-check each included source version.
    """

    purpose: str  # "writer" | "reviewer"
    branch_id: str | None
    at_event_id: str | None
    at_event_title: str | None
    time_note: str
    viewpoint_character_id: str | None
    viewpoint_name: str | None
    policy_version: int
    retrieval_mode: str
    retrieval_note: str | None
    items: tuple[SelectionItem, ...] = ()
    notes: tuple[str, ...] = ()
    checked: tuple[str, ...] = ()

    @classmethod
    def from_payload(cls, data: Mapping[str, Any]) -> "SelectionManifest":
        return cls(
            **{
                **data,
                "items": tuple(
                    SelectionItem.from_payload(item) for item in data.get("items") or ()
                ),
                "notes": tuple(data.get("notes") or ()),
                "checked": tuple(data.get("checked") or ()),
            }
        )


@dataclass(frozen=True, slots=True)
class ContextManifest:
    included_sources: tuple[str, ...]
    omitted_sources: tuple[str, ...]
    truncated: bool
    character_count: int
    sources: tuple[ContextSource, ...] = ()
    # P1-04: the material selection; None for requests prepared before it existed.
    selection: SelectionManifest | None = None


@dataclass(frozen=True, slots=True)
class ChapterWritingContext:
    text: str
    manifest: ContextManifest
    scene_target: "SceneTarget | None" = None


@dataclass(frozen=True, slots=True)
class GenerationCandidate:
    operation: Literal["continue", "rewrite"]
    text: str
    model: str
    context: ContextManifest


@dataclass(frozen=True, slots=True)
class SceneTarget:
    """P1-03: the frozen "本步目标" one request was prepared for.

    ``scene_version`` is the content version of the scene (its beats and goal) in the plan
    revision named here. Adoptions from a run or draft prepared for a scene count as that
    scene's evidence only while the version matches. ``goal_recorded`` is False for scenes
    saved before goals existed: the fields are then unknown, not empty decisions.
    """

    scene_id: str
    title: str
    plan_revision_id: str
    plan_version: int
    scene_version: str
    goal_recorded: bool
    pov_character_id: str | None = None
    pov_character_name: str | None = None
    opening_situation: str = ""
    action_purpose: str = ""
    open_questions: str = ""
    end_condition: str = ""
    forbidden_reveals: tuple[str, ...] = ()

    @classmethod
    def from_payload(cls, data: Mapping[str, Any]) -> "SceneTarget":
        """Rebuild from stored JSON, where the reveal list is a list."""
        return cls(**{**data, "forbidden_reveals": tuple(data.get("forbidden_reveals") or ())})

    def prompt_text(self) -> str:
        """The labelled goal sent to the writer or reviewer; unknown fields stay unknown."""
        unknown = "未记录(作者尚未填写，不得自行补设)"

        def line(label: str, value: str) -> str:
            return f"{label}: {value or ('未填写' if self.goal_recorded else unknown)}"

        pov = self.pov_character_name or (
            "未指定" if self.goal_recorded and self.pov_character_id is None else unknown
        )
        reveals = ";".join(self.forbidden_reveals) or ("无" if self.goal_recorded else unknown)
        return "\n".join(
            (
                f"本步目标场景: {self.title or self.scene_id}(规划第 {self.plan_version} 版)",
                f"视角人物: {pov}",
                line("开场局面", self.opening_situation),
                line("行动目的", self.action_purpose),
                line("未决问题", self.open_questions),
                line("结束条件", self.end_condition),
                f"禁露事项(本场不得揭示或暗示): {reveals}",
            )
        )
