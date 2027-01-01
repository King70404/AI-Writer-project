"""P3-06 service: put confirmed personal experience into effect within an author-set scope.

Sources are only things the author already confirmed: a P3-05 candidate preference that
is still active, or a P3-03 transferable method that is confirmed and enabled. Nothing
here calls a model. Requests built from the chapter plan carry the applicable block as a
``personal_experience`` source, and every such request records which versions it used.
"""

import hashlib
from collections.abc import Callable, Sequence
from typing import Any, Protocol

from aiwebnovel.ai_writing.application.models import ContextSource, GenerationMessage
from aiwebnovel.domain.errors import DomainError
from aiwebnovel.writing_studio.application.author_edits import PATTERNS
from aiwebnovel.writing_studio.application.experiences import (
    CROSS_SCOPES,
    MAX_DESCRIPTION,
    SCOPE_LABELS,
    STANCE_LABELS,
    STANCES,
    Applied,
    ExperienceCarriesText,
    ExperienceInputInvalid,
    Live,
    RequestScope,
    apply,
    clean_exceptions,
    clean_genres,
    clean_scope,
    decision_view,
    scope_label,
    source_overlaps,
)
from aiwebnovel.writing_studio.application.homogeneity import ChapterText, observe
from aiwebnovel.writing_studio.application.models import WritingConflict, WritingNotFound

Payload = dict[str, Any]
Guard = Callable[[tuple[GenerationMessage, ...]], None]

DEFAULT_DESCRIPTIONS = {
    "action_over_explanation": "用人物动作与可见细节呈现情绪和动机，少用直接解释心理原因的分句。",
    "shorter_sentences": "叙述与对白多用短句，长句拆开，让节奏更利落。",
    "fewer_adverbs": "少用“…地”式状语修饰，把力度放在动词和细节上。",
}
STATUS_LABELS = {
    "active": "生效中",
    "disabled": "已停用(新请求不再使用)",
    "spent": "已用完(一次范围)",
    "deleted": "已删除(仅保留版本信息)",
}
EXPORT_FORMAT = "aiwebnovel.personal_experience.v1"


class ExperienceSources(Protocol):
    def author_preference(self, project_id: str, decision_id: str) -> Payload: ...

    def evidence_texts(self, project_id: str, record_ids: Sequence[str]) -> list[str]: ...

    def method(self, project_id: str, method_id: str) -> Payload: ...


class ExperienceStore(Protocol):
    def project(self, project_id: str) -> Any: ...

    def visible(self, project_id: str) -> list[Payload]: ...

    def get(self, experience_id: str) -> Payload: ...

    def uses(
        self,
        project_id: str,
        chapter_id: str | None = None,
        experience_id: str | None = None,
    ) -> list[Payload]: ...

    def profile(self, project_id: str) -> Payload: ...

    def create(
        self, project_id: str, source_kind: str, source_id: str, content: Payload
    ) -> Payload: ...

    def add_version(
        self,
        experience_id: str,
        expected_version: int,
        content: Payload,
        action: str,
        **extra: Any,
    ) -> Payload: ...

    def set_status(self, experience_id: str, expected_version: int, status: str) -> Payload: ...

    def delete(self, experience_id: str, expected_version: int) -> Payload: ...

    def record_uses(
        self,
        project_id: str,
        chapter_id: str,
        fingerprint: str,
        items: Sequence[tuple[str, str, int, Payload]],
        spend: Sequence[str],
    ) -> None: ...

    def save_profile(self, project_id: str, expected_version: int, payload: Payload) -> Payload: ...


def _current(row: Payload) -> Payload | None:
    versions: list[Payload] = row["versions"]
    for version in versions:
        if version["number"] == row["current_number"]:
            return version
    return None


class PersonalExperienceService:
    def __init__(
        self,
        store: ExperienceStore,
        sources: ExperienceSources,
        guard: Guard | None,
        chapter_characters: Callable[[str, str], frozenset[str]],
        chapter_project: Callable[[str], str],
        book_texts: Callable[[str], list[ChapterText]],
        character_names: Callable[[str], list[str]],
    ) -> None:
        self._store = store
        self._sources = sources
        self._guard = guard
        self._chapter_characters = chapter_characters
        self._chapter_project = chapter_project
        self._book_texts = book_texts
        self._character_names = character_names

    # ------------------------------------------------------------------ helpers

    def _visible(self, project_id: str, row: Payload, genres: Sequence[str]) -> bool:
        if row["owner_project_id"] == project_id:
            return True
        if row["status"] == "deleted":
            return False
        current = _current(row)
        if current is None or current["content"] is None:
            return False
        content = current["content"]
        if content["scope_kind"] == "cross_book":
            return True
        return content["scope_kind"] == "genre" and content["scope_value"] in genres

    def _row(self, project_id: str, experience_id: str) -> Payload:
        self._store.project(project_id)
        row = self._store.get(experience_id)
        genres = self._store.profile(project_id)["genres"]
        if not self._visible(project_id, row, genres):
            raise WritingNotFound
        return row

    def _view(self, project_id: str, row: Payload, uses: int | None = None) -> Payload:
        carried = row["owner_project_id"] != project_id
        current = _current(row)
        content = None if current is None else current["content"]
        view: Payload = {
            "id": row["id"],
            "version": row["version"],
            "status": row["status"],
            "status_label": STATUS_LABELS[row["status"]],
            "carried_in": carried,
            "origin": "来自其他作品(只携带抽象描述)" if carried else "本书",
            "current_number": row["current_number"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "versions": [
                {
                    "number": v["number"],
                    "created_at": v["created_at"],
                    "content_sha256": v["content_sha256"],
                    "redacted": v["content"] is None,
                    "scope_label": None
                    if v["content"] is None
                    else scope_label(v["content"]["scope_kind"], v["content"]["scope_value"]),
                    "description": None if v["content"] is None else v["content"]["description"],
                }
                for v in row["versions"]
            ],
        }
        if row["status"] == "deleted":
            view["deleted_at"] = row["payload"].get("deleted_at")
            view["current"] = None
        else:
            assert content is not None
            view["current"] = {
                **{k: content[k] for k in ("label", "topic", "stance", "description")},
                "stance_label": STANCE_LABELS[content["stance"]],
                "scope_kind": content["scope_kind"],
                "scope_value": content["scope_value"],
                "scope_label": scope_label(content["scope_kind"], content["scope_value"]),
                "exceptions": content.get("exceptions") or [],
            }
            if not carried:
                view["source"] = content.get("source")
                view["history"] = row["payload"].get("history") or []
        if uses is not None:
            view["uses"] = uses
        return view

    def _check_text(self, project_id: str, content: Payload, evidence: Sequence[str]) -> None:
        texts = [content["label"], content["description"]] + [
            rule["note"] for rule in content.get("exceptions") or () if rule.get("note")
        ]
        if self._guard is not None:
            # P3-01 boundary: no reference sentences or protected names, in any scope.
            self._guard((GenerationMessage("user", "\n".join(texts)),))
        if content["scope_kind"] not in CROSS_SCOPES:
            return
        manuscript = [chapter.content for chapter in self._book_texts(project_id)]
        found = source_overlaps("\n".join(texts), [*evidence, *manuscript])
        if found:
            reasons = [
                "描述含作者改稿证据原文"
                if int(key.split(":")[1]) < len(evidence)
                else "描述含本书正文原句"
                for key in found
            ]
            raise ExperienceCarriesText(sorted(set(reasons)))

    def _evidence(self, project_id: str, source: Payload) -> list[str]:
        if source["kind"] != "author_edit":
            return []
        try:
            decision = self._sources.author_preference(project_id, source["id"])
        except DomainError:
            return []
        snapshot = decision.get("snapshot") or {}
        ids = [
            *snapshot.get("support_ids", []),
            *snapshot.get("counter_ids", []),
            *snapshot.get("exception_ids", []),
        ]
        return self._sources.evidence_texts(project_id, ids)

    def _content(self, base: Payload, changes: Payload) -> Payload:
        scope_kind, scope_value = clean_scope(
            changes.get("scope_kind", base["scope_kind"]),
            changes.get("scope_value", base["scope_value"]),
        )
        stance = changes.get("stance", base["stance"])
        if stance not in STANCES:
            raise ExperienceInputInvalid("未知方向")
        description = " ".join(str(changes.get("description", base["description"])).split())
        if not description or len(description) > MAX_DESCRIPTION:
            raise ExperienceInputInvalid("描述为空或过长")
        return {
            "label": base["label"],
            "topic": base["topic"],
            "source": base["source"],
            "stance": stance,
            "description": description,
            "scope_kind": scope_kind,
            "scope_value": scope_value,
            "exceptions": clean_exceptions(changes.get("exceptions", base.get("exceptions"))),
        }

    # ------------------------------------------------------------------ queries

    def list(self, project_id: str) -> Payload:
        self._store.project(project_id)
        profile = self._store.profile(project_id)
        rows = [
            row
            for row in self._store.visible(project_id)
            if self._visible(project_id, row, profile["genres"])
        ]
        counts: dict[str, int] = {}
        for use in self._store.uses(project_id):
            counts[use["experience_id"]] = counts.get(use["experience_id"], 0) + 1
        return {
            "items": [self._view(project_id, row, counts.get(row["id"], 0)) for row in rows],
            "profile": self.profile(project_id),
            "scopes": [{"key": k, "label": v} for k, v in SCOPE_LABELS.items()],
        }

    def get(self, project_id: str, experience_id: str) -> Payload:
        row = self._row(project_id, experience_id)
        uses = self._store.uses(project_id, experience_id=experience_id)
        return {**self._view(project_id, row, len(uses)), "recent_uses": uses[:20]}

    def profile(self, project_id: str) -> Payload:
        profile = self._store.profile(project_id)
        return {
            "version": profile["version"],
            "genres": profile["genres"],
            "resolutions": profile["resolutions"],
        }

    def feedback(
        self, project_id: str, use_id: str, outcome: str, reason: str, expected_version: int
    ) -> Payload:
        profile = self._store.profile(project_id)
        if not any(row["id"] == use_id for row in self._store.uses(project_id)):
            raise WritingNotFound
        votes = dict(profile.get("feedback", {}))
        if outcome == "clear":
            votes.pop(use_id, None)
        else:
            votes[use_id] = {"outcome": outcome, "reason": reason}
        self._store.save_profile(
            project_id,
            expected_version,
            {"genres": profile["genres"], "resolutions": profile["resolutions"], "feedback": votes},
        )
        return self.uses(project_id)

    def uses(self, project_id: str, chapter_id: str | None = None) -> Payload:
        rows = self._store.uses(project_id, chapter_id)
        profile = self._store.profile(project_id)
        votes = profile.get("feedback", {})
        labels: dict[str, Payload] = {}
        items = []
        for use in rows:
            if use["experience_id"] not in labels:
                try:
                    row = self._store.get(use["experience_id"])
                    labels[use["experience_id"]] = {
                        "status": row["status"],
                        "versions": {
                            v["id"]: v["content"]["label"]
                            for v in row["versions"]
                            if v["content"] is not None and row["status"] != "deleted"
                        },
                    }
                except WritingNotFound:
                    labels[use["experience_id"]] = {"status": "unknown", "versions": {}}
            info = labels[use["experience_id"]]
            items.append(
                {
                    **use,
                    "feedback": votes.get(use["id"]),
                    "label": info["versions"].get(use["version_id"]) or "(已删除，仅保留版本信息)",
                    "experience_status": info["status"],
                }
            )
        return {"items": items, "total": len(items), "profile_version": profile["version"]}

    def export(self, project_id: str) -> Payload:
        data = self.list(project_id)
        items = []
        for view in data["items"]:
            if view["status"] == "deleted":
                continue
            items.append(
                {
                    "id": view["id"],
                    "status": view["status"],
                    "origin": view["origin"],
                    "current_number": view["current_number"],
                    "current": view["current"],
                    "versions": [
                        {k: v[k] for k in ("number", "created_at", "content_sha256", "description")}
                        for v in view["versions"]
                        if not v["redacted"]
                    ],
                    "uses": view["uses"],
                }
            )
        return {
            "format": EXPORT_FORMAT,
            "project_id": project_id,
            "items": items,
            "contains_manuscript_text": False,
            "note": "只含抽象描述、范围、例外与版本信息，不含正文原句、改稿证据或范文。",
        }

    # ------------------------------------------------------------------ commands

    def create(self, project_id: str, payload: Payload) -> Payload:
        self._store.project(project_id)
        kind, source_id = payload["source_kind"], payload["source_id"]
        if kind == "author_edit":
            decision = self._sources.author_preference(project_id, source_id)
            if decision["status"] != "confirmed" or not decision["active"]:
                raise ExperienceInputInvalid("只有仍有效的已确认候选偏好可以生效")
            pattern = decision["pattern"]
            base = {
                "label": PATTERNS[pattern]["label"],
                "topic": f"pattern:{pattern}",
                "source": {"kind": kind, "id": source_id, "pattern": pattern},
                "stance": "prefer",
                "description": DEFAULT_DESCRIPTIONS.get(pattern, PATTERNS[pattern]["label"]),
                "scope_kind": decision["scope_kind"],
                "scope_value": decision["scope_value"],
                "exceptions": [],
            }
        elif kind == "method":
            method = self._sources.method(project_id, source_id)
            if method["status"] != "active" or not method["current_number"]:
                raise ExperienceInputInvalid("只有已确认且启用中的方法可以生效")
            version = method["versions"][-1]
            fields = version["fields"]
            base = {
                "label": fields["name"],
                "topic": f"method:{source_id}",
                "source": {"kind": kind, "id": source_id, "number": version["number"]},
                "stance": "prefer",
                "description": fields["operation"][:MAX_DESCRIPTION],
                "scope_kind": "book",
                "scope_value": "",
                "exceptions": [],
            }
        else:
            raise ExperienceInputInvalid("未知来源")
        changes = {k: v for k, v in payload.items() if k not in ("source_kind", "source_id")}
        content = self._content(base, changes)
        self._check_text(project_id, content, self._evidence(project_id, base["source"]))
        return self._view(project_id, self._store.create(project_id, kind, source_id, content), 0)

    def revise(
        self, project_id: str, experience_id: str, expected_version: int, changes: Payload
    ) -> Payload:
        row = self._row(project_id, experience_id)
        current = _current(row)
        if row["status"] == "deleted" or current is None or current["content"] is None:
            raise WritingConflict
        content = self._content(current["content"], changes)
        if content == current["content"]:
            raise ExperienceInputInvalid("内容没有变化")
        self._check_text(
            row["owner_project_id"], content, self._evidence(project_id, content["source"])
        )
        saved = self._store.add_version(
            experience_id, expected_version, {**content}, "revise", in_project=project_id
        )
        return self._view(project_id, saved)

    def rollback(
        self, project_id: str, experience_id: str, expected_version: int, to_number: int
    ) -> Payload:
        row = self._row(project_id, experience_id)
        target = next((v for v in row["versions"] if v["number"] == to_number), None)
        if target is None:
            raise WritingNotFound
        if target["content"] is None or to_number == row["current_number"]:
            raise WritingConflict
        saved = self._store.add_version(
            experience_id, expected_version, dict(target["content"]), "rollback", to=to_number
        )
        return self._view(project_id, saved)

    def set_status(
        self, project_id: str, experience_id: str, expected_version: int, status: str
    ) -> Payload:
        self._row(project_id, experience_id)
        return self._view(
            project_id, self._store.set_status(experience_id, expected_version, status)
        )

    def delete(self, project_id: str, experience_id: str, expected_version: int) -> Payload:
        row = self._row(project_id, experience_id)
        if row["owner_project_id"] != project_id:
            raise WritingConflict  # Delete from the book that owns it.
        return self._view(project_id, self._store.delete(experience_id, expected_version))

    def save_genres(self, project_id: str, expected_version: int, genres: object) -> Payload:
        profile = self._store.profile(project_id)
        clean = clean_genres(genres)
        saved = self._store.save_profile(
            project_id, expected_version, {"genres": clean, "resolutions": profile["resolutions"]}
        )
        return {
            "version": saved["version"],
            "genres": saved["genres"],
            "resolutions": saved["resolutions"],
        }

    def resolve(
        self,
        project_id: str,
        chapter_id: str,
        conflict_key: str,
        keep_id: str,
        expected_version: int,
    ) -> Payload:
        applied = self._applied(project_id, chapter_id)
        conflict = next((c for c in applied.conflicts if c["key"] == conflict_key), None)
        if conflict is None:
            raise WritingConflict  # Already resolved or the versions changed.
        if keep_id not in {item["id"] for item in conflict["items"]}:
            raise ExperienceInputInvalid("保留项必须是冲突中的一条")
        profile = self._store.profile(project_id)
        resolutions = {**profile["resolutions"], conflict_key: keep_id}
        saved = self._store.save_profile(
            project_id, expected_version, {"genres": profile["genres"], "resolutions": resolutions}
        )
        return {
            "version": saved["version"],
            "genres": saved["genres"],
            "resolutions": saved["resolutions"],
        }

    # ------------------------------------------------------------------ requests

    def _applied(self, project_id: str, chapter_id: str) -> Applied:
        if self._chapter_project(chapter_id) != project_id:
            raise WritingNotFound
        profile = self._store.profile(project_id)
        live = []
        for row in self._store.visible(project_id):
            if not self._visible(project_id, row, profile["genres"]):
                continue
            current = _current(row)
            if current is None or current["content"] is None:
                continue
            live.append(
                Live(
                    row["id"],
                    row["owner_project_id"],
                    row["status"],
                    row["current_number"],
                    current["id"],
                    current["content"],
                )
            )
        scope = RequestScope(
            project_id,
            chapter_id,
            tuple(profile["genres"]),
            self._chapter_characters(project_id, chapter_id),
            profile["resolutions"],
        )
        return apply(live, scope)

    def applicable(self, project_id: str, chapter_id: str) -> Payload:
        """Preview for one chapter: what a new request would carry. Records nothing."""
        applied = self._applied(project_id, chapter_id)

        def view(decision: Any) -> Payload:
            item = decision_view(decision)
            item["carried_in"] = decision.item.owner_project_id != project_id
            return item

        return {
            "chapter_id": chapter_id,
            "included": [view(d) for d in applied.included],
            "excluded": [view(d) for d in applied.excluded],
            "conflicts": applied.conflicts,
            "block": applied.block,
            "characters": sorted(self._chapter_characters(project_id, chapter_id)),
        }

    def experience_source(self, project_id: str, chapter_id: str) -> ContextSource | None:
        """The chapter's ``personal_experience`` source, recording each version it uses."""
        applied = self._applied(project_id, chapter_id)
        if not applied.included:
            return None
        if self._guard is not None:
            self._guard((GenerationMessage("user", applied.block),))
        fingerprint = hashlib.sha256(
            "|".join([chapter_id, applied.block, *map(":".join, applied.references)]).encode()
        ).hexdigest()
        items = [
            (
                d.item.id,
                d.item.version_id,
                d.item.number,
                {
                    "kind": "chapter_writing_context",
                    "scope_kind": d.item.scope_kind,
                    "carried_in": d.item.owner_project_id != project_id,
                    "notes": len(d.notes),
                },
            )
            for d in applied.included
        ]
        spend = [d.item.id for d in applied.included if d.item.scope_kind == "once"]
        self._store.record_uses(project_id, chapter_id, fingerprint, items, spend)
        labels = "; ".join(
            f"「{d.item.label}」第{d.item.number}版({scope_label(d.item.scope_kind, d.item.scope_value)})"
            for d in applied.included
        )
        reason = f"作者设定范围的个人经验({labels})"
        if applied.conflicts:
            reason += f";另有 {len(applied.conflicts)} 处冲突待作者取舍，相关习惯未使用"
        return ContextSource(
            "personal_experience", applied.references, applied.block, reason, None, False
        )

    # ------------------------------------------------------------------ homogeneity

    def homogeneity(self, project_id: str) -> Payload:
        self._store.project(project_id)
        return observe(self._book_texts(project_id), self._character_names(project_id))
