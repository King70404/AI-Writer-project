"""P3-03 transferable methods: field completeness, matching and the abstract request block.

A transferable method extends the existing single method (``WritingRule``) with the
fields a finding needs before it can move to another story: purpose, preconditions,
operation, cost, disable conditions, positive and negative examples, sources (P3-02
conclusions and their original sentences) and the layers it may be used in (plot
planning, drafting, review). Only the author's confirmation turns a candidate into a
usable version; versions are immutable and a method can be disabled.

Matching is deterministic and local: the author describes the target situation as
features (for example "读者知情", "角色误信"); a method matches only when every
precondition is among them, no disable condition is, and the layer fits. Anything else
is reported with its reason, and choosing none is always valid.

The request block carries only abstract fields (name, purpose, preconditions, operation,
cost, disable conditions and the match reason). Examples and sources, which hold the
reference's own sentences and names, never enter a request.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from aiwebnovel.domain.errors import DomainError
from aiwebnovel.writing_studio.application.models import WritingRule

Layer = Literal["planning", "drafting", "review"]
LAYERS: tuple[Layer, ...] = ("planning", "drafting", "review")
LAYER_LABELS: Mapping[str, str] = {"planning": "情节规划", "drafting": "主笔", "review": "评审"}
STATUSES = ("candidate", "active", "disabled")

FIELD_LABELS: Mapping[str, str] = {
    "name": "名称",
    "purpose": "目的",
    "preconditions": "前提",
    "operation": "操作",
    "cost": "代价",
    "disable_conditions": "禁用条件",
    "positive_example": "正例",
    "negative_example": "反例",
    "sources": "来源",
    "layers": "适用层级",
}
TEXT_LIMITS: Mapping[str, int] = {
    "name": 40,
    "purpose": 300,
    "operation": 600,
    "cost": 300,
    "positive_example": 600,
    "negative_example": 600,
}
CONDITION_KEY_LIMIT = 20
CONDITION_NOTE_LIMIT = 200
MAX_CONDITIONS = 6
MAX_SOURCES = 6
MAX_FEATURES = 20
MAX_CHOSEN = 8
ABSTRACT_FIELDS = ("name", "purpose", "preconditions", "operation", "cost", "disable_conditions")
USAGE = (
    "以下是作者确认的可迁移方法。只迁移其中的操作，用本书自己的人物、事件与表达实现; "
    "不借用任何范文的句子、人名、独有意象或情节。遇到禁用条件或前提不成立时跳过该方法。"
)

Payload = dict[str, Any]


class MethodInputInvalid(DomainError):
    message = "The method fields are invalid or exceed their limits."


class MethodIncomplete(DomainError):
    message = "Every method field must be filled before the author can confirm it."

    def __init__(self, missing: Sequence[str] = ()) -> None:
        super().__init__()
        self.missing = list(missing)


class MethodNotFound(DomainError):
    message = "The method, conclusion or chapter was not found in this project."


class MethodConflict(DomainError):
    message = "The method changed; refresh before continuing."


class MethodNotApplicable(DomainError):
    message = "A chosen method does not match this situation; it cannot be used here."

    def __init__(self, reasons: Sequence[Payload] = ()) -> None:
        super().__init__()
        self.reasons = list(reasons)


def _text(value: object, field: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise MethodInputInvalid
    value = value.strip()
    if len(value) > TEXT_LIMITS[field]:
        raise MethodInputInvalid
    return value


def normalize_key(value: str) -> str:
    return "".join(value.split()).casefold()


def _conditions(value: object) -> list[Payload]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_CONDITIONS:
        raise MethodInputInvalid
    result: list[Payload] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, Mapping) or set(item) - {"key", "note"}:
            raise MethodInputInvalid
        key = item.get("key")
        note = item.get("note", "")
        if not isinstance(key, str) or not isinstance(note, str):
            raise MethodInputInvalid
        key, note = key.strip(), note.strip()
        if not key or len(key) > CONDITION_KEY_LIMIT or len(note) > CONDITION_NOTE_LIMIT:
            raise MethodInputInvalid
        if normalize_key(key) in seen:
            raise MethodInputInvalid
        seen.add(normalize_key(key))
        result.append({"key": key, "note": note})
    return result


def _layers(value: object) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or any(item not in LAYERS for item in value):
        raise MethodInputInvalid
    return [layer for layer in LAYERS if layer in value]


def _sources(value: object) -> list[Payload]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_SOURCES:
        raise MethodInputInvalid
    result: list[Payload] = []
    for item in value:
        if not isinstance(item, Mapping):
            raise MethodInputInvalid
        kind = item.get("kind")
        if kind == "mechanism":
            conclusion = item.get("conclusion_id")
            if set(item) - {"kind", "conclusion_id"} or not isinstance(conclusion, str):
                raise MethodInputInvalid
            if not 1 <= len(conclusion) <= 36:
                raise MethodInputInvalid
            result.append({"kind": "mechanism", "conclusion_id": conclusion})
        elif kind == "author":
            note = item.get("note")
            if set(item) - {"kind", "note"} or not isinstance(note, str):
                raise MethodInputInvalid
            note = note.strip()
            if not 2 <= len(note) <= 300:
                raise MethodInputInvalid
            result.append({"kind": "author", "note": note})
        else:
            raise MethodInputInvalid
    return result


def clean_fields(raw: Mapping[str, Any]) -> Payload:
    """Validate shape and limits of a (possibly incomplete) draft; no completeness check."""
    if set(raw) - set(FIELD_LABELS):
        raise MethodInputInvalid
    fields: Payload = {name: _text(raw.get(name), name) for name in TEXT_LIMITS}
    fields["preconditions"] = _conditions(raw.get("preconditions"))
    fields["disable_conditions"] = _conditions(raw.get("disable_conditions"))
    fields["sources"] = _sources(raw.get("sources"))
    fields["layers"] = _layers(raw.get("layers"))
    overlap = {normalize_key(c["key"]) for c in fields["preconditions"]} & {
        normalize_key(c["key"]) for c in fields["disable_conditions"]
    }
    if overlap:
        # A condition cannot be both required and forbidden.
        raise MethodInputInvalid
    return fields


def missing_fields(fields: Mapping[str, Any]) -> list[str]:
    return [name for name in FIELD_LABELS if not fields.get(name)]


def require_complete(fields: Mapping[str, Any]) -> None:
    missing = missing_fields(fields)
    if missing:
        raise MethodIncomplete(missing)


def as_writing_rule(fields: Mapping[str, Any]) -> WritingRule:
    """The same method as a single ``WritingRule`` (abstract fields only)."""

    def joined(items: list[Payload]) -> str:
        return "; ".join(f"{c['key']}({c['note']})" if c["note"] else c["key"] for c in items)

    return WritingRule(
        name=fields["name"],
        instruction=fields["operation"],
        applies_to=joined(fields["preconditions"]),
        excludes=joined(fields["disable_conditions"]),
    )


# ---------------------------------------------------------------------- matching


@dataclass(frozen=True, slots=True)
class Situation:
    layer: Layer
    features: tuple[str, ...]
    note: str = ""


def clean_situation(layer: object, features: object, note: object = "") -> Situation:
    if layer not in LAYERS:
        raise MethodInputInvalid
    if not isinstance(features, list) or len(features) > MAX_FEATURES:
        raise MethodInputInvalid
    cleaned: list[str] = []
    for item in features:
        if not isinstance(item, str) or not item.strip() or len(item.strip()) > 20:
            raise MethodInputInvalid
        if item.strip() not in cleaned:
            cleaned.append(item.strip())
    if not isinstance(note, str) or len(note) > 300:
        raise MethodInputInvalid
    return Situation(layer, tuple(cleaned), note.strip())


def match(fields: Mapping[str, Any], situation: Situation) -> tuple[bool, str]:
    """Return whether the method fits and why, in the author's own condition words."""
    present = {normalize_key(item) for item in situation.features}
    layers = fields["layers"]
    if situation.layer not in layers:
        allowed = "、".join(LAYER_LABELS[layer] for layer in layers)
        return False, f"不适用于{LAYER_LABELS[situation.layer]}(适用层级: {allowed})"
    triggered = [
        c["key"] for c in fields["disable_conditions"] if normalize_key(c["key"]) in present
    ]
    if triggered:
        return False, "触发禁用条件: " + "、".join(triggered) + "，需重新判断"
    missing = [c["key"] for c in fields["preconditions"] if normalize_key(c["key"]) not in present]
    if missing:
        return False, "前提未满足或未确认: " + "、".join(missing) + "，需重新判断"
    held = "、".join(c["key"] for c in fields["preconditions"])
    avoided = "、".join(c["key"] for c in fields["disable_conditions"])
    return True, (
        f"满足前提: {held}; 未出现禁用条件: {avoided}; 适用层级: {LAYER_LABELS[situation.layer]}"
    )


def request_block(chosen: Sequence[tuple[Mapping[str, Any], str]]) -> str:
    """Serialize only abstract fields; examples and sources never leave the library."""
    methods = [
        {
            "name": fields["name"],
            "purpose": fields["purpose"],
            "preconditions": [
                {"key": c["key"], "note": c["note"]} for c in fields["preconditions"]
            ],
            "operation": fields["operation"],
            "cost": fields["cost"],
            "disable_when": [
                {"key": c["key"], "note": c["note"]} for c in fields["disable_conditions"]
            ],
            "match_reason": reason,
        }
        for fields, reason in chosen
    ]
    return json.dumps(
        {"usage": USAGE, "methods": methods}, ensure_ascii=False, separators=(",", ":")
    )


def abstract_text(fields: Mapping[str, Any]) -> str:
    """The parts of a method that may enter a request, for the reference boundary check."""
    return request_block([(fields, "")])
