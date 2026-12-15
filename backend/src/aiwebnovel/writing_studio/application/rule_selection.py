"""Use the same approved method and applicability policy in a trial and in prose."""

import json
from dataclasses import dataclass

from aiwebnovel.ai_writing.application.models import ContextSource, MethodSource
from aiwebnovel.ai_writing.errors import AIRequiredMethodsOverflow
from aiwebnovel.chapter_planning.models import SelectedMethod
from aiwebnovel.writing_studio.application.models import (
    WritingInputInvalid,
    WritingRule,
    WritingRuleVersion,
)

METHOD_BUDGET = 8000


def render_method(rule: WritingRule) -> str:
    """The author selects the scope. Free-text conditions are guidance, not keyword filters."""
    return json.dumps(
        {
            "name": rule.name,
            "instruction": rule.instruction,
            "applies_to": rule.applies_to,
            "scene_tags": rule.scene_tags,
            "excludes": rule.excludes,
            "priority": rule.priority,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )


def method_text(methods: list[str]) -> str:
    return (
        '{"usage":"仅在适用场景中迁移所选方法，遇到不适用条件时跳过。结合本书原创表达。","rules":['
        + ",".join(methods)
        + "]}"
    )


@dataclass(frozen=True, slots=True)
class _Item:
    label: str
    text: str
    required: bool


def _choices(version: WritingRuleVersion, selected: tuple[SelectedMethod, ...]) -> list[_Item]:
    chosen = {
        item.method_id: item.required for item in selected if item.rule_version_id == version.id
    }
    if chosen and not set(chosen) <= {rule.method_id for rule in version.rules}:
        raise WritingInputInvalid
    return [
        _Item(
            f"第{index}条「{rule.name}」",
            render_method(rule),
            chosen.get(rule.method_id, False) if rule.method_id is not None else False,
        )
        for index, rule in enumerate(version.rules, start=1)
        if not chosen or rule.method_id in chosen
    ]


def rule_sources(
    versions: tuple[WritingRuleVersion, ...], selected: tuple[SelectedMethod, ...] = ()
) -> tuple[ContextSource, ...]:
    """Reserve whole required items first. Render retained items in immutable source order."""
    groups = [_choices(version, selected) for version in versions]
    kept: list[set[int]] = [set() for _ in groups]
    remaining = METHOD_BUDGET
    for required in (True, False):
        for group, admitted in zip(groups, kept, strict=True):
            for index, item in enumerate(group):
                if required != item.required:
                    continue
                cost = len(item.text) + (1 if admitted else len(method_text([])))
                if cost <= remaining:
                    remaining -= cost
                    admitted.add(index)
                elif required:
                    raise AIRequiredMethodsOverflow

    sources: list[ContextSource] = []
    for version, group, admitted in zip(versions, groups, kept, strict=True):
        included = [item for index, item in enumerate(group) if index in admitted]
        skipped = [item.label for index, item in enumerate(group) if index not in admitted]
        label = f"「{version.title}」第 {version.version} 版"
        if included:
            label += "，已纳入" + "、".join(
                item.label + ("(必用)" if item.required else "") for item in included
            )
        if skipped:
            label += "，方法预算不足，整条省略" + "、".join(skipped)
        sources.append(
            MethodSource(
                "writing_rules",
                ((version.rule_id, version.id),),
                method_text([item.text for item in included]) if included else "",
                label,
                None if included else label,
                bool(skipped),
                any(item.required for item in included),
            )
        )
    return tuple(sources)
