"""P3-05 author-edit persistence: adoption evidence and suggestion decisions.

``record_adoption`` runs inside the chapter-draft adoption transaction (same session),
so an edit is recorded exactly when, and only when, the author adopts it.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from aiwebnovel.project.application.queries import GetProjectQuery
from aiwebnovel.project.application.services import ProjectQueryService
from aiwebnovel.project.identifiers import ProjectId
from aiwebnovel.writing_studio.application.author_edits import analyze, text_hash
from aiwebnovel.writing_studio.application.models import WritingConflict, WritingNotFound
from aiwebnovel.writing_studio.persistence.author_edit_models import (
    AuthorEditPreferenceRecord,
    AuthorEditRecord,
)

Payload = dict[str, Any]
UNRECORDED = "未记录"


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _scene(adoption: Payload) -> tuple[str, Payload]:
    scene = adoption.get("scene") or {}
    scene_id = str(scene.get("scene_id") or "").strip()
    pov = str(scene.get("pov") or "").strip()
    info = {
        "scene_id": scene_id or None,
        "scene_title": str(scene.get("scene_title") or "").strip() or None,
        "scene_version": scene.get("scene_version"),
        "pov": None if not pov or pov == UNRECORDED else pov,
        "recorded": bool(scene_id),
    }
    key = f"scene:{scene_id}" if scene_id else f"chapter:{adoption['chapter_id']}"
    return key, info


def evidence_for(adoption: Payload, segment: Payload) -> Payload:
    candidate, adopted = str(segment["candidate"]), str(segment["adopted"])
    result = analyze(candidate, adopted)
    _, scene = _scene(adoption)
    return {
        "location": {
            "chapter_id": adoption["chapter_id"],
            "draft_id": adoption["draft_id"],
            "segment_index": segment["index"],
            "revision_id": adoption["revision_id"],
            "offset": segment["offset"],
            "adopted_characters": len(adopted),
        },
        "scene": scene,
        "mode": adoption.get("mode") or "segment",
        "model": segment.get("model"),
        "candidate_sha256": text_hash(candidate),
        "adopted_sha256": text_hash(adopted),
        "candidate_characters": len(candidate),
        "hunks": [hunk.payload() for hunk in result.hunks],
        "hunk_count": result.hunk_count,
        "changed_characters": result.changed_characters,
        "similarity": result.similarity,
        "features": list(result.features),
        "plot_like": result.plot_like,
        "proposed_category": result.proposed_category,
        "proposal_reason": result.proposal_reason,
        "analysis": "local_rules_v1",
    }


class AuthorEditRepository:
    def __init__(
        self, session_factory: Callable[[], Session], projects: ProjectQueryService
    ) -> None:
        self._sessions = session_factory
        self._projects = projects

    @contextmanager
    def _transaction(self, *, write: bool = False) -> Iterator[Session]:
        with self._sessions() as session:
            try:
                if write:
                    session.connection().exec_driver_sql("BEGIN IMMEDIATE")
                yield session
                if write:
                    session.commit()
            except BaseException:
                session.rollback()
                raise

    def _project(self, project_id: str) -> ProjectId:
        identifier = ProjectId.parse(project_id)
        if self._projects.get_project(GetProjectQuery(project_id)) is None:
            raise WritingNotFound
        return identifier

    # ------------------------------------------------------------------ recording

    @staticmethod
    def record_adoption(session: Session, adoption: Payload) -> None:
        """Adoption listener: one evidence row per adopted edited segment (atomic)."""
        key, _ = _scene(adoption)
        now = _now()
        for segment in adoption["segments"]:
            session.add(
                AuthorEditRecord(
                    id=str(uuid4()),
                    project_id=ProjectId.parse(str(adoption["project_id"])),
                    chapter_id=str(adoption["chapter_id"]),
                    draft_id=str(adoption["draft_id"]),
                    segment_index=int(segment["index"]),
                    revision_id=str(adoption["revision_id"]),
                    scene_key=key,
                    version=1,
                    created_at=now,
                    updated_at=now,
                    evidence=evidence_for(adoption, segment),
                    classification={"category": None, "character_name": None, "history": []},
                )
            )
        session.flush()

    # ------------------------------------------------------------------ records

    @staticmethod
    def _row(record: AuthorEditRecord) -> Payload:
        return {
            "id": record.id,
            "project_id": str(record.project_id),
            "chapter_id": record.chapter_id,
            "draft_id": record.draft_id,
            "segment_index": record.segment_index,
            "revision_id": record.revision_id,
            "scene_key": record.scene_key,
            "version": record.version,
            "created_at": record.created_at,
            "updated_at": record.updated_at,
            "evidence": dict(record.evidence),
            "classification": dict(record.classification),
        }

    def list_records(self, project_id: str, chapter_id: str | None = None) -> list[Payload]:
        identifier = self._project(project_id)
        with self._transaction() as session:
            query = select(AuthorEditRecord).where(AuthorEditRecord.project_id == identifier)
            if chapter_id is not None:
                query = query.where(AuthorEditRecord.chapter_id == chapter_id)
            rows = session.scalars(
                query.order_by(AuthorEditRecord.created_at, AuthorEditRecord.segment_index)
            ).all()
            return [self._row(row) for row in rows]

    def classify(
        self,
        project_id: str,
        record_id: str,
        expected_version: int,
        category: str,
        character_name: str | None,
    ) -> Payload:
        identifier = self._project(project_id)
        with self._transaction(write=True) as session:
            record = session.scalar(
                select(AuthorEditRecord).where(
                    AuthorEditRecord.id == record_id, AuthorEditRecord.project_id == identifier
                )
            )
            if record is None:
                raise WritingNotFound
            if record.version != expected_version:
                raise WritingConflict
            now = _now()
            current = dict(record.classification)
            history = list(current.get("history") or [])
            history.append(
                {
                    "category": current.get("category"),
                    "character_name": current.get("character_name"),
                    "replaced_at": now,
                }
            )
            record.classification = {
                "category": category,
                "character_name": character_name,
                "classified_at": now,
                "history": history[-20:],
            }
            record.version += 1
            record.updated_at = now
            session.flush()
            return self._row(record)

    # ------------------------------------------------------------------ decisions

    @staticmethod
    def _decision(record: AuthorEditPreferenceRecord) -> Payload:
        return {
            "id": record.id,
            "pattern": record.pattern,
            "scope_kind": record.scope_kind,
            "scope_value": record.scope_value,
            "status": record.status,
            "active": bool(record.active),
            "idempotency_key": record.idempotency_key,
            "version": record.version,
            "created_at": record.created_at,
            "updated_at": record.updated_at,
            **dict(record.payload),
        }

    def list_decisions(self, project_id: str) -> list[Payload]:
        identifier = self._project(project_id)
        with self._transaction() as session:
            rows = session.scalars(
                select(AuthorEditPreferenceRecord)
                .where(AuthorEditPreferenceRecord.project_id == identifier)
                .order_by(AuthorEditPreferenceRecord.created_at)
            ).all()
            return [self._decision(row) for row in rows]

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
    ) -> tuple[Payload, bool]:
        """Insert a decision. ``check`` re-validates the suggestion against the records read
        inside the write lock and returns the evidence snapshot; replays return the
        original row."""
        identifier = self._project(project_id)
        with self._transaction(write=True) as session:
            replay = session.scalar(
                select(AuthorEditPreferenceRecord).where(
                    AuthorEditPreferenceRecord.project_id == identifier,
                    AuthorEditPreferenceRecord.idempotency_key == idempotency_key,
                )
            )
            if replay is not None:
                if (replay.pattern, replay.scope_kind, replay.scope_value, replay.status) != (
                    pattern,
                    scope_kind,
                    scope_value,
                    status,
                ):
                    raise WritingConflict
                return self._decision(replay), True
            active = session.scalar(
                select(AuthorEditPreferenceRecord).where(
                    AuthorEditPreferenceRecord.project_id == identifier,
                    AuthorEditPreferenceRecord.pattern == pattern,
                    AuthorEditPreferenceRecord.scope_kind == scope_kind,
                    AuthorEditPreferenceRecord.scope_value == scope_value,
                    AuthorEditPreferenceRecord.active.is_(True),
                )
            )
            if active is not None:
                raise WritingConflict
            rows = session.scalars(
                select(AuthorEditRecord).where(AuthorEditRecord.project_id == identifier)
            ).all()
            snapshot = check([self._row(row) for row in rows])
            now = _now()
            record = AuthorEditPreferenceRecord(
                id=str(uuid4()),
                project_id=identifier,
                pattern=pattern,
                scope_kind=scope_kind,
                scope_value=scope_value,
                status=status,
                active=True,
                idempotency_key=idempotency_key,
                version=1,
                created_at=now,
                updated_at=now,
                payload={"snapshot": snapshot, "revoked_at": None},
            )
            session.add(record)
            session.flush()
            return self._decision(record), False

    def revoke(self, project_id: str, decision_id: str, expected_version: int) -> Payload:
        identifier = self._project(project_id)
        with self._transaction(write=True) as session:
            record = session.scalar(
                select(AuthorEditPreferenceRecord).where(
                    AuthorEditPreferenceRecord.id == decision_id,
                    AuthorEditPreferenceRecord.project_id == identifier,
                )
            )
            if record is None:
                raise WritingNotFound
            if record.version != expected_version or not record.active:
                raise WritingConflict
            now = _now()
            record.active = False
            record.payload = {**dict(record.payload), "revoked_at": now}
            record.version += 1
            record.updated_at = now
            session.flush()
            return self._decision(record)
