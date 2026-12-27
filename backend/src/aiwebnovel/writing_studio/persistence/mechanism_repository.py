"""P3-02 mechanism analysis persistence: atomic, versioned, project-scoped."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from aiwebnovel.project.application.queries import GetProjectQuery
from aiwebnovel.project.application.services import ProjectQueryService
from aiwebnovel.project.identifiers import ProjectId
from aiwebnovel.writing_studio.application.library import LibraryConflict, LibraryNotFound
from aiwebnovel.writing_studio.persistence.mechanism_models import (
    ReferenceMechanismAnalysisRecord,
    ReferenceMechanismConclusionRecord,
    ReferenceMechanismLinkRecord,
)

Payload = dict[str, Any]
_CONCLUSION_COLUMNS = (
    "ordinal",
    "chain_key",
    "scopes",
    "text_observation",
    "interpretive_hypothesis",
    "alternative_explanation",
    "counterexample",
    "expected_reader_response",
    "evidence",
    "counter_evidence",
)


def _now() -> str:
    return datetime.now(UTC).isoformat()


class SqlAlchemyMechanismRepository:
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
            raise LibraryNotFound
        return identifier

    @staticmethod
    def _view(record: ReferenceMechanismAnalysisRecord) -> Payload:
        return {
            **record.payload,
            "id": record.id,
            "project_id": str(record.project_id),
            "version": record.version,
            "created_at": record.created_at,
            "updated_at": record.updated_at,
        }

    def _record(
        self, session: Session, project_id: str, analysis_id: str
    ) -> ReferenceMechanismAnalysisRecord:
        identifier = self._project(project_id)
        record = session.scalar(
            select(ReferenceMechanismAnalysisRecord).where(
                ReferenceMechanismAnalysisRecord.id == analysis_id,
                ReferenceMechanismAnalysisRecord.project_id == identifier,
            )
        )
        if record is None:
            raise LibraryNotFound
        return record

    def create(self, project_id: str, payload: Payload) -> Payload:
        with self._transaction(write=True) as session:
            identifier = self._project(project_id)
            now = _now()
            record = ReferenceMechanismAnalysisRecord(
                id=str(uuid4()),
                project_id=identifier,
                version=1,
                created_at=now,
                updated_at=now,
                payload=payload,
            )
            session.add(record)
            session.flush()
            return self._view(record)

    def get(self, project_id: str, analysis_id: str) -> Payload:
        with self._transaction() as session:
            return self._view(self._record(session, project_id, analysis_id))

    def list_all(self, project_id: str) -> tuple[Payload, ...]:
        with self._transaction() as session:
            identifier = self._project(project_id)
            return tuple(
                self._view(record)
                for record in session.scalars(
                    select(ReferenceMechanismAnalysisRecord)
                    .where(ReferenceMechanismAnalysisRecord.project_id == identifier)
                    .order_by(
                        ReferenceMechanismAnalysisRecord.created_at,
                        ReferenceMechanismAnalysisRecord.id,
                    )
                )
            )

    def mutate(
        self,
        project_id: str,
        analysis_id: str,
        expected_version: int | None,
        change: Callable[[Payload], Payload],
        *,
        attempt: int | None = None,
        links: list[Payload] | None = None,
        conclusions: list[Payload] | None = None,
    ) -> Payload:
        """Change an analysis, writing one run's links and conclusions in the same commit."""
        with self._transaction(write=True) as session:
            record = self._record(session, project_id, analysis_id)
            if expected_version is not None and record.version != expected_version:
                raise LibraryConflict
            record.payload = change(dict(record.payload))
            record.version += 1
            now = _now()
            record.updated_at = now
            for link in links or ():
                session.add(
                    ReferenceMechanismLinkRecord(
                        id=str(uuid4()),
                        analysis_id=analysis_id,
                        attempt=attempt,
                        created_at=now,
                        **link,
                    )
                )
            for conclusion in conclusions or ():
                session.add(
                    ReferenceMechanismConclusionRecord(
                        id=str(uuid4()),
                        analysis_id=analysis_id,
                        attempt=attempt,
                        created_at=now,
                        **{k: conclusion[k] for k in _CONCLUSION_COLUMNS},
                    )
                )
            try:
                session.flush()
            except IntegrityError:
                raise LibraryConflict from None
            return self._view(record)

    def links(self, analysis_id: str, attempt: int) -> tuple[Payload, ...]:
        with self._transaction() as session:
            return tuple(
                {
                    "id": r.id,
                    "chain_key": r.chain_key,
                    "ordinal": r.ordinal,
                    "stage": r.stage,
                    "scope_key": r.scope_key,
                    "chapter_index": r.chapter_index,
                    "evidence": r.evidence,
                }
                for r in session.scalars(
                    select(ReferenceMechanismLinkRecord)
                    .where(
                        ReferenceMechanismLinkRecord.analysis_id == analysis_id,
                        ReferenceMechanismLinkRecord.attempt == attempt,
                    )
                    .order_by(
                        ReferenceMechanismLinkRecord.chain_key, ReferenceMechanismLinkRecord.ordinal
                    )
                )
            )

    def conclusions(self, analysis_id: str, attempt: int) -> tuple[Payload, ...]:
        with self._transaction() as session:
            return tuple(
                {"id": r.id, **{k: getattr(r, k) for k in _CONCLUSION_COLUMNS}}
                for r in session.scalars(
                    select(ReferenceMechanismConclusionRecord)
                    .where(
                        ReferenceMechanismConclusionRecord.analysis_id == analysis_id,
                        ReferenceMechanismConclusionRecord.attempt == attempt,
                    )
                    .order_by(ReferenceMechanismConclusionRecord.ordinal)
                )
            )

    def interrupted(self) -> tuple[tuple[str, str], ...]:
        with self._transaction() as session:
            return tuple(
                (str(record.project_id), record.id)
                for record in session.scalars(select(ReferenceMechanismAnalysisRecord))
                if record.payload.get("in_flight")
            )
