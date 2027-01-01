"""P3-05 service: adopted-edit records, author classification and preference suggestions.

No model request is made here: proposals and suggestions come from local rules only.
A confirmed suggestion becomes a *candidate* preference (recorded, revocable); whether it
takes effect, and in which scope, is P3-06 and is not implemented here.
"""

from collections.abc import Callable
from typing import Any, Protocol

from aiwebnovel.writing_studio.application.author_edits import (
    CATEGORIES,
    CATEGORY_LABELS,
    MIN_SCENES,
    OPPOSITE_LABELS,
    PATTERNS,
    EditFacts,
    Suggestion,
    counts_as_style,
    mine,
)
from aiwebnovel.writing_studio.application.models import WritingConflict, WritingInputInvalid

Payload = dict[str, Any]
FEATURE_LABELS = {
    **{key: meta["label"] for key, meta in PATTERNS.items()},
    **OPPOSITE_LABELS,
}


class AuthorEditStore(Protocol):
    def list_records(self, project_id: str, chapter_id: str | None = None) -> list[Payload]: ...

    def classify(
        self,
        project_id: str,
        record_id: str,
        expected_version: int,
        category: str,
        character_name: str | None,
    ) -> Payload: ...

    def list_decisions(self, project_id: str) -> list[Payload]: ...

    def decide(
        self,
        project_id: str,
        *,
        pattern: str,
        scope_kind: str,
        scope_value: str,
        status: str,
        idempotency_key: str,
        check: Callable[[list[Payload]], Payload],
    ) -> tuple[Payload, bool]: ...

    def revoke(self, project_id: str, decision_id: str, expected_version: int) -> Payload: ...


def _character(row: Payload) -> tuple[str | None, str | None]:
    chosen = row["classification"].get("character_name")
    if chosen:
        return str(chosen), "author"
    pov = row["evidence"]["scene"].get("pov")
    return (str(pov), "scene_pov") if pov else (None, None)


def _scene_label(row: Payload) -> str:
    scene = row["evidence"]["scene"]
    if scene.get("recorded"):
        return str(scene.get("scene_title") or scene.get("scene_id"))
    return "场景未记录(按章计)"


def facts(row: Payload) -> EditFacts:
    character, _ = _character(row)
    category = row["classification"].get("category")
    return EditFacts(
        id=row["id"],
        scene_key=row["scene_key"],
        scene_label=_scene_label(row),
        character=character,
        category=None if category in (None, "unspecified") else category,
        proposed_category=row["evidence"].get("proposed_category"),
        features=tuple(row["evidence"].get("features") or ()),
        chapter_id=row["chapter_id"],
        created_at=row["created_at"],
    )


def record_view(row: Payload) -> Payload:
    evidence = row["evidence"]
    classification = row["classification"]
    category = classification.get("category")
    proposal = evidence.get("proposed_category")
    character, source = _character(row)
    counted, why = counts_as_style(facts(row))
    return {
        "id": row["id"],
        "version": row["version"],
        "created_at": row["created_at"],
        "mode": evidence.get("mode", "segment"),
        "location": evidence["location"],
        "scene": {**evidence["scene"], "key": row["scene_key"], "label": _scene_label(row)},
        "character": {"name": character, "source": source},
        "hunks": evidence["hunks"],
        "hunk_count": evidence["hunk_count"],
        "changed_characters": evidence["changed_characters"],
        "candidate_characters": evidence["candidate_characters"],
        "similarity": evidence["similarity"],
        "features": [
            {"key": key, "label": FEATURE_LABELS.get(key, key)} for key in evidence["features"]
        ],
        "category": category,
        "category_label": CATEGORY_LABELS[category] if category else "未说明",
        "explained": category not in (None, "unspecified"),
        "proposal": {
            "category": proposal,
            "label": CATEGORY_LABELS.get(proposal, "无法判断") if proposal else "无法判断",
            "reason": evidence.get("proposal_reason", ""),
            "source": "local_rules",
        },
        "counts_toward_style": counted,
        "style_exclusion": why or None,
        "classified_at": classification.get("classified_at"),
        "history": classification.get("history") or [],
    }


def _example(view: Payload) -> Payload:
    first = view["hunks"][0] if view["hunks"] else {"before": "", "after": ""}
    return {
        "record_id": view["id"],
        "chapter_id": view["location"]["chapter_id"],
        "scene": view["scene"]["label"],
        "character": view["character"]["name"],
        "category_label": view["category_label"],
        "proposal_label": view["proposal"]["label"],
        "before": first["before"],
        "after": first["after"],
    }


def _scope_label(kind: str, value: str) -> str:
    return f"角色:{value}" if kind == "character" else "全书"


def suggestion_view(item: Suggestion, views: dict[str, Payload]) -> Payload:
    return {
        "pattern": item.pattern,
        "label": item.label,
        "scope_kind": item.scope_kind,
        "scope_value": item.scope_value,
        "scope_label": _scope_label(item.scope_kind, item.scope_value),
        "category": item.category,
        "category_label": CATEGORY_LABELS[item.category],
        "reason": item.reason,
        "notes": item.notes,
        "support_scenes": item.support_scenes,
        "counter_scenes": item.counter_scenes,
        "support": [_example(views[x.id]) for x in item.support],
        "counter": [_example(views[x.id]) for x in item.counter],
        "exceptions": [{**_example(views[x.id]), "why": why} for x, why in item.exceptions],
        "fingerprint": item.fingerprint,
    }


class AuthorEditService:
    def __init__(self, store: AuthorEditStore, minimum_scenes: int = MIN_SCENES) -> None:
        self._store = store
        self.minimum_scenes = minimum_scenes

    def list_records(self, project_id: str, chapter_id: str | None = None) -> Payload:
        views = [record_view(row) for row in self._store.list_records(project_id, chapter_id)]
        by_category: dict[str, int] = {}
        for view in views:
            key = view["category"] or "none"
            by_category[key] = by_category.get(key, 0) + 1
        return {
            "items": views,
            "total": len(views),
            "unexplained": sum(not view["explained"] for view in views),
            "by_category": by_category,
            "categories": [{"key": key, "label": CATEGORY_LABELS[key]} for key in CATEGORIES],
        }

    def classify(
        self,
        project_id: str,
        record_id: str,
        expected_version: int,
        category: str,
        character_name: str | None = None,
    ) -> Payload:
        if category not in CATEGORIES:
            raise WritingInputInvalid
        name = (character_name or "").strip() or None
        return record_view(
            self._store.classify(project_id, record_id, expected_version, category, name)
        )

    def _suggestions(self, rows: list[Payload]) -> tuple[list[Suggestion], dict[str, Payload]]:
        views = {row["id"]: record_view(row) for row in rows}
        return mine([facts(row) for row in rows], self.minimum_scenes), views

    def suggestions(self, project_id: str) -> Payload:
        rows = self._store.list_records(project_id)
        decisions = self._store.list_decisions(project_id)
        found, views = self._suggestions(rows)
        decided = {
            (item["pattern"], item["scope_kind"], item["scope_value"])
            for item in decisions
            if item["active"]
        }
        return {
            "min_scenes": self.minimum_scenes,
            "records": len(rows),
            "suggestions": [
                suggestion_view(item, views)
                for item in found
                if (item.pattern, item.scope_kind, item.scope_value) not in decided
            ],
            "candidate_preferences": [
                self._decision_view(item)
                for item in decisions
                if item["active"] and item["status"] == "confirmed"
            ],
            "dismissed": [
                self._decision_view(item)
                for item in decisions
                if item["active"] and item["status"] == "dismissed"
            ],
            "revoked": [self._decision_view(item) for item in decisions if not item["active"]],
            "effective": False,  # Taking effect, scopes and conflicts are P3-06.
        }

    @staticmethod
    def _decision_view(item: Payload) -> Payload:
        snapshot = item.get("snapshot") or {}
        return {
            "id": item["id"],
            "version": item["version"],
            "pattern": item["pattern"],
            "label": PATTERNS.get(item["pattern"], {}).get("label", item["pattern"]),
            "scope_kind": item["scope_kind"],
            "scope_value": item["scope_value"],
            "scope_label": _scope_label(item["scope_kind"], item["scope_value"]),
            "status": item["status"],
            "status_label": "候选偏好(已确认，未生效)"
            if item["status"] == "confirmed"
            else "已拒绝，不再提示",
            "active": item["active"],
            "created_at": item["created_at"],
            "revoked_at": item.get("revoked_at"),
            "snapshot": snapshot,
        }

    def decide(
        self,
        project_id: str,
        *,
        pattern: str,
        scope_kind: str,
        scope_value: str,
        decision: str,
        evidence_fingerprint: str,
        idempotency_key: str,
    ) -> Payload:
        if decision not in ("confirm", "dismiss") or pattern not in PATTERNS:
            raise WritingInputInvalid
        if scope_kind not in ("character", "book") or (scope_kind == "book") != (not scope_value):
            raise WritingInputInvalid

        def check(rows: list[Payload]) -> Payload:
            found, views = self._suggestions(rows)
            match = next(
                (
                    item
                    for item in found
                    if (item.pattern, item.scope_kind, item.scope_value)
                    == (pattern, scope_kind, scope_value)
                ),
                None,
            )
            if match is None or match.fingerprint != evidence_fingerprint:
                raise WritingConflict  # The suggestion changed: show it again first.
            view = suggestion_view(match, views)
            return {
                "category": match.category,
                "reason": match.reason,
                "support_scenes": match.support_scenes,
                "counter_scenes": match.counter_scenes,
                "support_ids": [x.id for x in match.support],
                "counter_ids": [x.id for x in match.counter],
                "exception_ids": [x.id for x, _ in match.exceptions],
                "fingerprint": match.fingerprint,
                "examples": view["support"][:3],
            }

        status = "confirmed" if decision == "confirm" else "dismissed"
        record, replayed = self._store.decide(
            project_id,
            pattern=pattern,
            scope_kind=scope_kind,
            scope_value=scope_value,
            status=status,
            idempotency_key=idempotency_key,
            check=check,
        )
        return {**self._decision_view(record), "replayed": replayed}

    def revoke(self, project_id: str, decision_id: str, expected_version: int) -> Payload:
        return self._decision_view(self._store.revoke(project_id, decision_id, expected_version))
