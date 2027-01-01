"""P3-06 personal experience persistence: identities, versions, uses and project profiles."""

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from aiwebnovel.project.application.queries import GetProjectQuery
from aiwebnovel.project.application.services import ProjectQueryService
from aiwebnovel.project.identifiers import ProjectId
from aiwebnovel.writing_studio.application.experiences import CROSS_SCOPES, content_hash
from aiwebnovel.writing_studio.application.models import WritingConflict, WritingNotFound
from aiwebnovel.writing_studio.persistence.experience_models import (
    PersonalExperienceProfileRecord,
    PersonalExperienceRecord,
    PersonalExperienceUseRecord,
    PersonalExperienceVersionRecord,
)

Payload = dict[str, Any]


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _version(record: PersonalExperienceVersionRecord) -> Payload:
    return {
        "id": record.id,
        "number": record.number,
        "created_at": record.created_at,
        "content_sha256": record.content_sha256,
        "content": None if record.content is None else dict(record.content),
    }


class ExperienceRepository:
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

    def project(self, project_id: str) -> ProjectId:
        identifier = ProjectId.parse(project_id)
        if self._projects.get_project(GetProjectQuery(project_id)) is None:
            raise WritingNotFound
        return identifier

    @staticmethod
    def _view(session: Session, record: PersonalExperienceRecord) -> Payload:
        versions = session.scalars(
            select(PersonalExperienceVersionRecord)
            .where(PersonalExperienceVersionRecord.experience_id == record.id)
            .order_by(PersonalExperienceVersionRecord.number)
        ).all()
        return {
            "id": record.id,
            "owner_project_id": str(record.owner_project_id),
            "source_kind": record.source_kind,
            "source_id": record.source_id,
            "scope_kind": record.scope_kind,
            "status": record.status,
            "current_number": record.current_number,
            "version": record.version,
            "created_at": record.created_at,
            "updated_at": record.updated_at,
            "payload": dict(record.payload),
            "versions": [_version(item) for item in versions],
        }

    # ------------------------------------------------------------------ reads

    def visible(self, project_id: str) -> list[Payload]:
        """Own experiences (any status) plus other books' cross-book or genre ones."""
        identifier = self.project(project_id)
        with self._transaction() as session:
            rows = session.scalars(
                select(PersonalExperienceRecord)
                .where(
                    or_(
                        PersonalExperienceRecord.owner_project_id == identifier,
                        PersonalExperienceRecord.scope_kind.in_(sorted(CROSS_SCOPES)),
                    )
                )
                .order_by(PersonalExperienceRecord.created_at, PersonalExperienceRecord.id)
            ).all()
            return [self._view(session, row) for row in rows]

    def get(self, experience_id: str) -> Payload:
        with self._transaction() as session:
            record = session.get(PersonalExperienceRecord, experience_id)
            if record is None:
                raise WritingNotFound
            return self._view(session, record)

    def uses(
        self,
        project_id: str,
        chapter_id: str | None = None,
        experience_id: str | None = None,
    ) -> list[Payload]:
        identifier = self.project(project_id)
        with self._transaction() as session:
            query = select(PersonalExperienceUseRecord).where(
                PersonalExperienceUseRecord.project_id == identifier
            )
            if chapter_id is not None:
                query = query.where(PersonalExperienceUseRecord.chapter_id == chapter_id)
            if experience_id is not None:
                query = query.where(PersonalExperienceUseRecord.experience_id == experience_id)
            rows = session.scalars(
                query.order_by(
                    PersonalExperienceUseRecord.created_at.desc(),
                    PersonalExperienceUseRecord.id,
                )
            ).all()
            return [
                {
                    "id": row.id,
                    "chapter_id": row.chapter_id,
                    "experience_id": row.experience_id,
                    "version_id": row.version_id,
                    "version_number": row.version_number,
                    "request_fingerprint": row.request_fingerprint,
                    "created_at": row.created_at,
                    "detail": dict(row.detail),
                }
                for row in rows
            ]

    def profile(self, project_id: str) -> Payload:
        identifier = self.project(project_id)
        with self._transaction() as session:
            record = session.get(PersonalExperienceProfileRecord, identifier)
            if record is None:
                return {"version": 0, "genres": [], "resolutions": {}, "updated_at": None}
            return {
                "version": record.version,
                "updated_at": record.updated_at,
                "genres": [],
                "resolutions": {},
                **dict(record.payload),
            }

    # ------------------------------------------------------------------ writes

    def create(
        self, project_id: str, source_kind: str, source_id: str, content: Payload
    ) -> Payload:
        identifier = self.project(project_id)
        now = _now()
        with self._transaction(write=True) as session:
            record = PersonalExperienceRecord(
                id=str(uuid4()),
                owner_project_id=identifier,
                source_kind=source_kind,
                source_id=source_id,
                scope_kind=content["scope_kind"],
                status="active",
                current_number=1,
                version=1,
                created_at=now,
                updated_at=now,
                payload={"history": [{"at": now, "action": "create", "number": 1}]},
            )
            session.add(record)
            session.flush()
            session.add(
                PersonalExperienceVersionRecord(
                    id=str(uuid4()),
                    experience_id=record.id,
                    number=1,
                    created_at=now,
                    content_sha256=content_hash(content),
                    content=content,
                )
            )
            session.flush()
            return self._view(session, record)

    def _locked(
        self, session: Session, experience_id: str, expected_version: int
    ) -> PersonalExperienceRecord:
        record = session.get(PersonalExperienceRecord, experience_id)
        if record is None:
            raise WritingNotFound
        if record.version != expected_version or record.status == "deleted":
            raise WritingConflict
        return record

    @staticmethod
    def _touch(record: PersonalExperienceRecord, action: str, now: str, **extra: Any) -> None:
        payload = dict(record.payload)
        history = list(payload.get("history") or [])[-29:]
        history.append({"at": now, "action": action, **extra})
        record.payload = {**payload, "history": history}
        record.version += 1
        record.updated_at = now

    def add_version(
        self,
        experience_id: str,
        expected_version: int,
        content: Payload,
        action: str,
        **extra: Any,
    ) -> Payload:
        now = _now()
        with self._transaction(write=True) as session:
            record = self._locked(session, experience_id, expected_version)
            number = record.current_number + 1
            session.add(
                PersonalExperienceVersionRecord(
                    id=str(uuid4()),
                    experience_id=record.id,
                    number=number,
                    created_at=now,
                    content_sha256=content_hash(content),
                    content=content,
                )
            )
            record.current_number = number
            record.scope_kind = content["scope_kind"]
            if record.status == "spent":
                record.status = "active"  # A new version of a one-off is a new one-off.
            self._touch(record, action, now, number=number, **extra)
            session.flush()
            return self._view(session, record)

    def set_status(self, experience_id: str, expected_version: int, status: str) -> Payload:
        now = _now()
        with self._transaction(write=True) as session:
            record = self._locked(session, experience_id, expected_version)
            if record.status == status or (status == "active" and record.status == "spent"):
                raise WritingConflict
            record.status = status
            self._touch(record, "disable" if status == "disabled" else "enable", now)
            session.flush()
            return self._view(session, record)

    def delete(self, experience_id: str, expected_version: int) -> Payload:
        """Clear every version's content; keep numbers, times and hashes, and the uses."""
        now = _now()
        with self._transaction(write=True) as session:
            record = self._locked(session, experience_id, expected_version)
            versions = session.scalars(
                select(PersonalExperienceVersionRecord).where(
                    PersonalExperienceVersionRecord.experience_id == record.id
                )
            ).all()
            for version in versions:
                version.content = None
            record.status = "deleted"
            record.payload = {
                "history": [{"at": now, "action": "delete", "versions": len(versions)}],
                "deleted_at": now,
            }
            record.version += 1
            record.updated_at = now
            session.flush()
            return self._view(session, record)

    def record_uses(
        self,
        project_id: str,
        chapter_id: str,
        fingerprint: str,
        items: Sequence[tuple[str, str, int, Payload]],
        spend: Sequence[str],
    ) -> None:
        identifier = ProjectId.parse(project_id)
        now = _now()
        with self._transaction(write=True) as session:
            for experience_id, version_id, number, detail in items:
                session.add(
                    PersonalExperienceUseRecord(
                        id=str(uuid4()),
                        project_id=identifier,
                        chapter_id=chapter_id,
                        experience_id=experience_id,
                        version_id=version_id,
                        version_number=number,
                        request_fingerprint=fingerprint,
                        created_at=now,
                        detail=detail,
                    )
                )
            for experience_id in spend:
                record = session.get(PersonalExperienceRecord, experience_id)
                if record is not None and record.status == "active":
                    record.status = "spent"
                    self._touch(record, "spent", now, chapter_id=chapter_id)
            session.flush()

    def save_profile(self, project_id: str, expected_version: int, payload: Payload) -> Payload:
        identifier = self.project(project_id)
        now = _now()
        with self._transaction(write=True) as session:
            record = session.get(PersonalExperienceProfileRecord, identifier)
            current = 0 if record is None else record.version
            if current != expected_version:
                raise WritingConflict
            if record is None:
                record = PersonalExperienceProfileRecord(
                    project_id=identifier, version=1, updated_at=now, payload=payload
                )
                session.add(record)
            else:
                record.payload = {**record.payload, **payload}
                record.version += 1
                record.updated_at = now
            session.flush()
            return {"version": record.version, "updated_at": now, **payload}
