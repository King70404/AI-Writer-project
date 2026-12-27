"""P3-06 personal experience: scopes, local exceptions, conflicts and the request block.

A personal experience is something the author already confirmed (a P3-05 candidate
preference or a P3-03 method) and then chose to put into effect within one scope:

* ``once``: one chapter's next request only (then it is spent);
* ``character``: chapters where that character appears, written for that character;
* ``book``: every chapter of the owning book;
* ``genre``: books that declare that genre;
* ``cross_book``: every book (explicitly chosen by the author).

Rules applied to every request, all local and deterministic (no model):

1. Facts and the request's own instructions come first; the block says so.
2. A local exception beats a broad preference: a chapter exception drops the experience
   for that chapter; a character exception keeps it but says it does not apply to that
   character; a narrower experience with the opposite stance on the same topic overrides
   a broader one (a character-level habit only for that character); a whole-chapter
   scope, even "once", never overrides a character's own habit for that character.
3. Two experiences at the same scope level with opposite stances on the same topic are a
   conflict: neither is used until the author chooses which to keep (never decided
   automatically). The decision is tied to the exact versions it was made for.
"""

import hashlib
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from aiwebnovel.domain.errors import DomainError

Payload = dict[str, Any]

SCOPES: tuple[str, ...] = ("once", "character", "book", "genre", "cross_book")
SCOPE_LABELS = {
    "once": "一次",
    "character": "角色",
    "book": "本书",
    "genre": "题材",
    "cross_book": "跨书",
}
SPECIFICITY = {"once": 4, "character": 3, "book": 2, "genre": 1, "cross_book": 0}
STANCES = ("prefer", "avoid")
STANCE_LABELS = {"prefer": "遵循", "avoid": "避免"}
CROSS_SCOPES = frozenset({"genre", "cross_book"})
MAX_DESCRIPTION = 300
MAX_EXCEPTIONS = 20
MAX_NOTE = 120
MAX_GENRES = 8
SOURCE_OVERLAP_CHARS = 8

BLOCK_HEADER = (
    "以下是作者确认的个人写作习惯。优先级:已确认的事实与人物设定、本次写作要求 > "
    "作者写下的局部例外 > 这些习惯，若与事实边界或本次要求冲突，以事实与本次要求为准，"
    "不要为遵守习惯改动事实。全书或更宽范围的习惯不覆盖角色级习惯与角色自身的说话方式。"
    "这些只是抽象习惯，不要据此引用或复写任何已有原文。"
)


class ExperienceInputInvalid(DomainError):
    message = "The personal experience input is invalid or exceeds its bounded limits."

    def __init__(self, reason: str = "") -> None:
        super().__init__()
        self.reason = reason


class ExperienceCarriesText(DomainError):
    message = "A cross-book experience may carry only an abstract description, not text."

    def __init__(self, reasons: Sequence[str]) -> None:
        super().__init__()
        self.reasons = list(reasons)


def _clean(value: object, limit: int) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if len(text) > limit:
        raise ExperienceInputInvalid(f"超过 {limit} 字")
    return text


def clean_exceptions(raw: object) -> list[Payload]:
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_EXCEPTIONS:
        raise ExperienceInputInvalid("例外最多 20 条")
    seen: set[tuple[str, str]] = set()
    result = []
    for item in raw:
        if not isinstance(item, Mapping) or set(item) - {"kind", "value", "note"}:
            raise ExperienceInputInvalid("例外格式不正确")
        kind = item.get("kind")
        if kind not in ("chapter", "character"):
            raise ExperienceInputInvalid("例外只能针对章节或角色")
        value = _clean(item.get("value"), 60)
        if not value or (kind, value) in seen:
            raise ExperienceInputInvalid("例外缺少对象或重复")
        seen.add((kind, value))
        result.append({"kind": kind, "value": value, "note": _clean(item.get("note"), MAX_NOTE)})
    return result


def clean_scope(kind: object, value: object) -> tuple[str, str]:
    if kind not in SCOPES:
        raise ExperienceInputInvalid("未知范围")
    text = _clean(value, 60)
    if kind in ("once", "character", "genre") and not text:
        raise ExperienceInputInvalid("该范围需要指定章节、角色或题材")
    if kind in ("book", "cross_book") and text:
        raise ExperienceInputInvalid("本书与跨书范围不带对象")
    return str(kind), text


def clean_genres(raw: object) -> list[str]:
    if not isinstance(raw, list) or len(raw) > MAX_GENRES:
        raise ExperienceInputInvalid("题材最多 8 个")
    result: list[str] = []
    for item in raw:
        text = _clean(item, 20)
        if not text or text in result:
            raise ExperienceInputInvalid("题材为空或重复")
        result.append(text)
    return result


def content_hash(content: Mapping[str, Any]) -> str:
    raw = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def _flat(text: str) -> str:
    return re.sub(
        r"[\s，。\uff01\uff1f、\uff1b\uff1a“”\u2018\u2019\uff08\uff09《》…—,.!?;:'\"()\-]", "", text
    )


def source_overlaps(description: str, sources: Iterable[str]) -> list[str]:
    """Pieces of author manuscript (or evidence) text found inside the description.

    Any run of ``SOURCE_OVERLAP_CHARS`` characters (punctuation and spaces removed) shared
    with a source text counts. Only the source's position is reported, never the text.
    """
    flat = _flat(description)
    if len(flat) < SOURCE_OVERLAP_CHARS:
        return []
    grams = {
        flat[i : i + SOURCE_OVERLAP_CHARS] for i in range(len(flat) - SOURCE_OVERLAP_CHARS + 1)
    }
    found = []
    for index, source in enumerate(sources):
        other = _flat(source)
        if any(
            other[i : i + SOURCE_OVERLAP_CHARS] in grams
            for i in range(len(other) - SOURCE_OVERLAP_CHARS + 1)
        ):
            found.append(f"source:{index}")
    return found


# ---------------------------------------------------------------------- applicability


@dataclass(frozen=True, slots=True)
class Live:
    """One experience with its current version, as read for a request."""

    id: str
    owner_project_id: str
    status: str
    number: int
    version_id: str
    content: Mapping[str, Any]

    @property
    def scope_kind(self) -> str:
        return str(self.content["scope_kind"])

    @property
    def scope_value(self) -> str:
        return str(self.content["scope_value"])

    @property
    def topic(self) -> str:
        return str(self.content["topic"])

    @property
    def stance(self) -> str:
        return str(self.content["stance"])

    @property
    def label(self) -> str:
        return str(self.content["label"])


@dataclass(frozen=True, slots=True)
class RequestScope:
    project_id: str
    chapter_id: str
    genres: tuple[str, ...]
    characters: frozenset[str]
    resolutions: Mapping[str, str]  # conflict key -> kept experience id


@dataclass(slots=True)
class Decision:
    item: Live
    notes: list[str] = field(default_factory=list)
    excluded: str | None = None
    applies_to: str | None = None  # character scope: the character it is written for


@dataclass(frozen=True, slots=True)
class Applied:
    included: list[Decision]
    excluded: list[Decision]
    conflicts: list[Payload]
    block: str

    @property
    def references(self) -> tuple[tuple[str, str], ...]:
        return tuple((d.item.id, d.item.version_id) for d in self.included)


def scope_label(kind: str, value: str) -> str:
    if kind == "once":
        return f"一次(章节 {value})"
    if kind == "character":
        return f"角色:{value}"
    if kind == "genre":
        return f"题材:{value}"
    return SCOPE_LABELS[kind]


def in_scope(item: Live, scope: RequestScope) -> tuple[bool, str]:
    kind, value = item.scope_kind, item.scope_value
    own = item.owner_project_id == scope.project_id
    if kind == "once":
        if own and value == scope.chapter_id:
            return True, ""
        return False, "一次范围指定的是其他章节"
    if kind == "character":
        if not own:
            return False, "角色范围只在本书生效"
        if value in scope.characters:
            return True, ""
        return False, f"本章未出现角色「{value}」"
    if kind == "book":
        return (True, "") if own else (False, "本书范围只在原书生效")
    if kind == "genre":
        if value in scope.genres:
            return True, ""
        return False, f"本书未声明题材「{value}」"
    return True, ""  # cross_book: the author explicitly carried it to every book.


def conflict_key(items: Sequence[Live]) -> str:
    raw = "|".join(sorted(f"{item.id}:{item.number}" for item in items))
    return hashlib.sha256(raw.encode()).hexdigest()


def _same_level(a: Live, b: Live) -> bool:
    if SPECIFICITY[a.scope_kind] != SPECIFICITY[b.scope_kind]:
        return False
    # Two character-level habits only clash for the same character.
    return a.scope_kind != "character" or a.scope_value == b.scope_value


def apply(experiences: Sequence[Live], scope: RequestScope) -> Applied:
    decisions: list[Decision] = []
    excluded: list[Decision] = []
    for item in experiences:
        if item.status != "active":
            continue
        ok, why = in_scope(item, scope)
        if not ok:
            if item.owner_project_id == scope.project_id:
                excluded.append(Decision(item, excluded=why))
            continue
        decision = Decision(item)
        if item.scope_kind == "character":
            decision.applies_to = item.scope_value
        for rule in item.content.get("exceptions") or ():
            note = f"({rule['note']})" if rule.get("note") else ""
            if rule["kind"] == "chapter" and rule["value"] == scope.chapter_id:
                decision.excluded = f"作者例外:本章不适用{note}"
            elif rule["kind"] == "character" and rule["value"] in scope.characters:
                decision.notes.append(f"不适用于角色「{rule['value']}」(作者例外{note})")
        if decision.excluded:
            excluded.append(decision)
        else:
            decisions.append(decision)

    # Narrower opposite habits override broader ones (局部优先).
    for broad in decisions:
        for narrow in decisions:
            if (
                narrow is broad
                or narrow.item.topic != broad.item.topic
                or narrow.item.stance == broad.item.stance
                or SPECIFICITY[narrow.item.scope_kind] <= SPECIFICITY[broad.item.scope_kind]
            ):
                continue
            if broad.item.scope_kind == "character":
                # A character's own habit is never overridden by a whole-chapter scope:
                # the chapter-wide one does not apply to that character instead.
                narrow.notes.append(
                    f"不适用于角色「{broad.item.scope_value}」(角色级「{broad.item.label}」优先)"
                )
                continue
            if narrow.item.scope_kind == "character":
                broad.notes.append(
                    f"不适用于角色「{narrow.item.scope_value}」(角色级「{narrow.item.label}」优先)"
                )
            elif broad.excluded is None:
                broad.excluded = (
                    f"被更局部的「{narrow.item.label}」"
                    f"({scope_label(narrow.item.scope_kind, narrow.item.scope_value)})覆盖"
                )

    # Same-level opposite habits: the author decides; nothing is chosen automatically.
    conflicts: list[Payload] = []
    seen: set[str] = set()
    active = [d for d in decisions if d.excluded is None]
    for a in active:
        group = [
            b
            for b in active
            if b.item.topic == a.item.topic
            and _same_level(a.item, b.item)
            and b.item.stance != a.item.stance
        ]
        if not group:
            continue
        members = [a, *group]
        key = conflict_key([m.item for m in members])
        if key in seen:
            continue
        seen.add(key)
        kept = scope.resolutions.get(key)
        names = "、".join(f"「{m.item.label}」({STANCE_LABELS[m.item.stance]})" for m in members)
        if kept in {m.item.id for m in members}:
            for member in members:
                if member.item.id != kept:
                    member.excluded = "作者取舍:此冲突保留另一条"
            continue
        for member in members:
            member.excluded = f"与其他习惯冲突，需作者取舍:{names}"
        conflicts.append(
            {
                "key": key,
                "topic": a.item.topic,
                "level": SCOPE_LABELS[a.item.scope_kind],
                "items": [
                    {
                        "id": m.item.id,
                        "number": m.item.number,
                        "label": m.item.label,
                        "stance": m.item.stance,
                        "stance_label": STANCE_LABELS[m.item.stance],
                        "scope_label": scope_label(m.item.scope_kind, m.item.scope_value),
                    }
                    for m in members
                ],
                "message": f"{names} 在同一范围内方向相反，请选择保留哪一条，系统不会自动裁决。",
            }
        )
    included = [d for d in decisions if d.excluded is None]
    excluded.extend(d for d in decisions if d.excluded is not None)
    return Applied(included, excluded, conflicts, request_block(included))


def request_block(included: Sequence[Decision]) -> str:
    if not included:
        return ""
    ordered = sorted(included, key=lambda d: -SPECIFICITY[d.item.scope_kind])
    lines = [BLOCK_HEADER]
    for decision in ordered:
        item = decision.item
        line = (
            f"- 「{item.label}」(范围:{scope_label(item.scope_kind, item.scope_value)};"
            f"{STANCE_LABELS[item.stance]}): {item.content['description']}"
        )
        if decision.applies_to:
            line += f";只在写角色「{decision.applies_to}」的对白与视角段落时遵守"
        if decision.notes:
            line += ";" + ";".join(dict.fromkeys(decision.notes))
        lines.append(line)
    return "\n".join(lines)


def decision_view(decision: Decision) -> Payload:
    item = decision.item
    return {
        "id": item.id,
        "number": item.number,
        "version_id": item.version_id,
        "label": item.label,
        "stance": item.stance,
        "stance_label": STANCE_LABELS[item.stance],
        "scope_kind": item.scope_kind,
        "scope_label": scope_label(item.scope_kind, item.scope_value),
        "notes": list(dict.fromkeys(decision.notes)),
        "excluded": decision.excluded,
        "applies_to": decision.applies_to,
        "carried_in": False,
    }
