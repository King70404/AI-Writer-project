"""P3-03 transferable method persistence: atomic, versioned, project-scoped."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import literal_column, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from aiwebnovel.project.application.queries import GetProjectQuery
from aiwebnovel.project.application.services import ProjectQueryService
from aiwebnovel.project.identifiers import ProjectId
from aiwebnovel.writing_studio.application.transfer import MethodConflict, MethodNotFound
from aiwebnovel.writing_studio.persistence.mechanism_models import (
    ReferenceMechanismAnalysisRecord,
    ReferenceMechanismConclusionRecord,
)
from aiwebnovel.writing_studio.persistence.transfer_models import (
    WritingMethodApplicationRecord,
    WritingMethodRecord,
    WritingMethodVersionRecord,
)

Payload = dict[str, Any]


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _version(record: WritingMethodVersionRecord) -> Payload:
    return {
        "id": record.id,
        "method_id": record.method_id,
        "number": record.number,
        "confirmed_at": record.confirmed_at,
        "fields": record.fields,
    }


def _application(record: WritingMethodApplicationRecord) -> Payload:
    return {
        "id": record.id,
        "layer": record.layer,
        "chapter_id": record.chapter_id,
        "created_at": record.created_at,
        "situation": record.situation,
        "result": record.result,
        "block": record.block,
    }


class SqlAlchemyTransferRepository:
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
        try:
            identifier = ProjectId.parse(project_id)
        except ValueError:
            raise MethodNotFound from None
        if self._projects.get_project(GetProjectQuery(project_id)) is None:
            raise MethodNotFound
        return identifier

    def _view(self, session: Session, record: WritingMethodRecord) -> Payload:
        versions = session.scalars(
            select(WritingMethodVersionRecord)
            .where(WritingMethodVersionRecord.method_id == record.id)
            .order_by(WritingMethodVersionRecord.number)
        )
        return {
            "id": record.id,
            "status": record.status,
            "version": record.version,
            "current_number": record.current_number,
            "created_at": record.created_at,
            "updated_at": record.updated_at,
            "draft": record.draft,
            "versions": [_version(item) for item in versions],
        }

    def _record(self, session: Session, project_id: str, method_id: str) -> WritingMethodRecord:
        identifier = self._project(project_id)
        record = session.get(WritingMethodRecord, method_id)
        if record is None or record.project_id != identifier:
            raise MethodNotFound
        return record

    # ------------------------------------------------------------------ methods

    def create(self, project_id: str, draft: Payload) -> Payload:
        identifier = self._project(project_id)
        now = _now()
        with self._transaction(write=True) as session:
            record = WritingMethodRecord(
                id=str(uuid4()),
                project_id=identifier,
                status="candidate",
                version=1,
                current_number=0,
                created_at=now,
                updated_at=now,
                draft=draft,
            )
            session.add(record)
            session.flush()
            return self._view(session, record)

    def get(self, project_id: str, method_id: str) -> Payload:
        with self._transaction() as session:
            return self._view(session, self._record(session, project_id, method_id))

    def list_all(self, project_id: str) -> tuple[Payload, ...]:
        identifier = self._project(project_id)
        with self._transaction() as session:
            return tuple(
                self._view(session, record)
                for record in session.scalars(
                    select(WritingMethodRecord)
                    .where(WritingMethodRecord.project_id == identifier)
                    .order_by(WritingMethodRecord.created_at, WritingMethodRecord.id)
                )
            )

    def change(
        self,
        project_id: str,
        method_id: str,
        expected_version: int,
        *,
        status: str | None = None,
        draft: Payload | None = None,
        new_version: Payload | None = None,
    ) -> Payload:
        with self._transaction(write=True) as session:
            record = self._record(session, project_id, method_id)
            if record.version != expected_version:
                raise MethodConflict
            now = _now()
            if new_version is not None:
                record.current_number += 1
                session.add(
                    WritingMethodVersionRecord(
                        id=str(uuid4()),
                        method_id=record.id,
                        number=record.current_number,
                        confirmed_at=now,
                        fields=new_version,
                    )
                )
            if status is not None:
                record.status = status
            if draft is not None:
                record.draft = draft
            record.version += 1
            record.updated_at = now
            try:
                session.flush()
            except IntegrityError:
                raise MethodConflict from None
            return self._view(session, record)

    def version(self, project_id: str, version_id: str) -> tuple[Payload, str]:
        """Return a confirmed version and its method's current status."""
        identifier = self._project(project_id)
        with self._transaction() as session:
            record = session.get(WritingMethodVersionRecord, version_id)
            method = None if record is None else session.get(WritingMethodRecord, record.method_id)
            if record is None or method is None or method.project_id != identifier:
                raise MethodNotFound
            return _version(record), method.status

    # ------------------------------------------------------------------ sources

    def conclusion(self, project_id: str, conclusion_id: str) -> Payload:
        identifier = self._project(project_id)
        with self._transaction() as session:
            record = session.get(ReferenceMechanismConclusionRecord, conclusion_id)
            analysis = (
                None
                if record is None
                else session.get(ReferenceMechanismAnalysisRecord, record.analysis_id)
            )
            if record is None or analysis is None or analysis.project_id != identifier:
                raise MethodNotFound
            return {
                "conclusion_id": record.id,
                "analysis_id": record.analysis_id,
                "attempt": record.attempt,
                "ordinal": record.ordinal,
                "question": analysis.payload.get("question", ""),
                "mode": analysis.payload.get("mode", ""),
                "text_observation": record.text_observation,
                "interpretive_hypothesis": record.interpretive_hypothesis,
                "alternative_explanation": record.alternative_explanation,
                "counterexample": record.counterexample,
                "expected_reader_response": record.expected_reader_response,
                "evidence": record.evidence,
                "counter_evidence": record.counter_evidence,
            }

    # ------------------------------------------------------------------ applications

    def add_application(self, project_id: str, payload: Payload) -> Payload:
        identifier = self._project(project_id)
        with self._transaction(write=True) as session:
            record = WritingMethodApplicationRecord(
                id=str(uuid4()),
                project_id=identifier,
                layer=payload["layer"],
                chapter_id=payload["chapter_id"],
                created_at=_now(),
                situation=payload["situation"],
                result=payload["result"],
                block=payload["block"],
            )
            session.add(record)
            session.flush()
            return _application(record)

    def applications(
        self, project_id: str, layer: str | None = None, chapter_id: str | None = None
    ) -> tuple[Payload, ...]:
        identifier = self._project(project_id)
        query = select(WritingMethodApplicationRecord).where(
            WritingMethodApplicationRecord.project_id == identifier
        )
        if layer is not None:
            query = query.where(WritingMethodApplicationRecord.layer == layer)
            query = query.where(
                WritingMethodApplicationRecord.chapter_id.is_(None)
                if chapter_id is None
                else WritingMethodApplicationRecord.chapter_id == chapter_id
            )
        with self._transaction() as session:
            return tuple(
                _application(record)
                for record in session.scalars(
                    query.order_by(
                        WritingMethodApplicationRecord.created_at.desc(),
                        literal_column("rowid").desc(),
                    )
                )
            )
