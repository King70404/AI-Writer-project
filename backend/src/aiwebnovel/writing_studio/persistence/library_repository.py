"""P3-01 reference library persistence: atomic, versioned, project-scoped."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from aiwebnovel.project.application.queries import GetProjectQuery
from aiwebnovel.project.application.services import ProjectQueryService
from aiwebnovel.project.identifiers import ProjectId
from aiwebnovel.writing_studio.application.library import (
    LibraryConflict,
    LibraryNotFound,
    Paragraph,
    Segment,
)
from aiwebnovel.writing_studio.persistence.library_models import (
    ReferenceFindingRecord,
    ReferenceMaterialChunkRecord,
    ReferenceSegmentRecord,
    ReferenceStudyRecord,
    ReferenceWorkRecord,
)

Payload = dict[str, Any]


def _now() -> str:
    return datetime.now(UTC).isoformat()


def segment_payload(segment: Segment) -> Payload:
    return {
        "volume_index": segment.volume_index,
        "volume_title": segment.volume_title,
        "chapter_index": segment.chapter_index,
        "chapter_title": segment.chapter_title,
        "scene_index": segment.scene_index,
        "part": segment.part,
        "start": segment.start,
        "end": segment.end,
        "text": segment.text,
        "paragraphs": [
            [p.local, p.index, p.start, p.end, [list(s) for s in p.sentences]]
            for p in segment.paragraphs
        ],
    }


def segment_from(ordinal: int, content_hash: str, payload: Payload) -> Segment:
    return Segment(
        ordinal,
        payload["volume_index"],
        payload["volume_title"],
        payload["chapter_index"],
        payload["chapter_title"],
        payload["scene_index"],
        payload["part"],
        payload["start"],
        payload["end"],
        tuple(
            Paragraph(local, index, start, end, tuple((s[0], s[1]) for s in sentences))
            for local, index, start, end, sentences in payload["paragraphs"]
        ),
        payload["text"],
        content_hash,
    )


class SqlAlchemyReferenceLibraryRepository:
    def __init__(
        self, session_factory: Callable[[], Session], projects: ProjectQueryService
    ) -> None:
        self._sessions = session_factory
        self._projects = projects
        self._segment_cache = lru_cache(maxsize=8)(self._load_segments)
        self.generation = 0  # bumps when material or protected terms change (guard cache)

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

    def _work(self, session: Session, project_id: str, work_id: str) -> ReferenceWorkRecord:
        identifier = self._project(project_id)
        record = session.scalar(
            select(ReferenceWorkRecord).where(
                ReferenceWorkRecord.id == work_id, ReferenceWorkRecord.project_id == identifier
            )
        )
        if record is None:
            raise LibraryNotFound
        return record

    @staticmethod
    def _work_view(record: ReferenceWorkRecord) -> Payload:
        return {
            **record.payload,
            "id": record.id,
            "project_id": str(record.project_id),
            "version": record.version,
            "created_at": record.created_at,
            "updated_at": record.updated_at,
        }

    # ------------------------------------------------------------------ works
    def create_work(self, project_id: str, payload: Payload) -> Payload:
        with self._transaction(write=True) as session:
            identifier = self._project(project_id)
            now = _now()
            record = ReferenceWorkRecord(
                id=str(uuid4()),
                project_id=identifier,
                version=1,
                created_at=now,
                updated_at=now,
                payload=payload,
            )
            session.add(record)
            session.flush()
            view = self._work_view(record)
        self.generation += 1
        return view

    def get_work(self, project_id: str, work_id: str) -> Payload:
        with self._transaction() as session:
            return self._work_view(self._work(session, project_id, work_id))

    def list_works(self, project_id: str) -> tuple[Payload, ...]:
        with self._transaction() as session:
            identifier = self._project(project_id)
            return tuple(
                self._work_view(record)
                for record in session.scalars(
                    select(ReferenceWorkRecord)
                    .where(ReferenceWorkRecord.project_id == identifier)
                    .order_by(ReferenceWorkRecord.created_at, ReferenceWorkRecord.id)
                )
            )

    def mutate_work(
        self,
        project_id: str,
        work_id: str,
        expected_version: int,
        change: Callable[[Payload], Payload],
    ) -> Payload:
        with self._transaction(write=True) as session:
            record = self._work(session, project_id, work_id)
            if record.version != expected_version:
                raise LibraryConflict
            record.payload = change(dict(record.payload))
            record.version += 1
            record.updated_at = _now()
            session.flush()
            view = self._work_view(record)
        self.generation += 1
        return view

    # ------------------------------------------------------------------ material
    def put_chunk(
        self,
        project_id: str,
        work_id: str,
        material: int,
        ordinal: int,
        sha256: str,
        text: str,
        accept: Callable[[Payload], None],
    ) -> bool:
        """Store one chunk once; the same chunk again is a no-op, a different one conflicts."""
        with self._transaction(write=True) as session:
            accept(self._work(session, project_id, work_id).payload)
            existing = session.scalar(
                select(ReferenceMaterialChunkRecord).where(
                    ReferenceMaterialChunkRecord.work_id == work_id,
                    ReferenceMaterialChunkRecord.material_number == material,
                    ReferenceMaterialChunkRecord.ordinal == ordinal,
                )
            )
            if existing is not None:
                if existing.sha256 != sha256:
                    raise LibraryConflict
                return False
            session.add(
                ReferenceMaterialChunkRecord(
                    id=str(uuid4()),
                    work_id=work_id,
                    material_number=material,
                    ordinal=ordinal,
                    sha256=sha256,
                    text=text,
                )
            )
            return True

    def received_chunks(self, work_id: str, material: int) -> tuple[int, ...]:
        with self._transaction() as session:
            return tuple(
                session.scalars(
                    select(ReferenceMaterialChunkRecord.ordinal)
                    .where(
                        ReferenceMaterialChunkRecord.work_id == work_id,
                        ReferenceMaterialChunkRecord.material_number == material,
                    )
                    .order_by(ReferenceMaterialChunkRecord.ordinal)
                )
            )

    def material_text(self, work_id: str, material: int) -> str:
        with self._transaction() as session:
            return "".join(
                session.scalars(
                    select(ReferenceMaterialChunkRecord.text)
                    .where(
                        ReferenceMaterialChunkRecord.work_id == work_id,
                        ReferenceMaterialChunkRecord.material_number == material,
                    )
                    .order_by(ReferenceMaterialChunkRecord.ordinal)
                )
            )

    def finalize(
        self,
        project_id: str,
        work_id: str,
        expected_version: int,
        material: int,
        segments: tuple[Segment, ...],
        change: Callable[[Payload], Payload],
    ) -> Payload:
        with self._transaction(write=True) as session:
            record = self._work(session, project_id, work_id)
            if record.version != expected_version:
                raise LibraryConflict
            for segment in segments:
                session.add(
                    ReferenceSegmentRecord(
                        id=str(uuid4()),
                        work_id=work_id,
                        material_number=material,
                        ordinal=segment.ordinal,
                        content_hash=segment.content_hash,
                        payload=segment_payload(segment),
                    )
                )
            record.payload = change(dict(record.payload))
            record.version += 1
            record.updated_at = _now()
            try:
                session.flush()
            except IntegrityError:
                raise LibraryConflict from None
            view = self._work_view(record)
        self.generation += 1
        return view

    def _load_segments(self, work_id: str, material: int) -> tuple[tuple[str, Segment], ...]:
        with self._transaction() as session:
            return tuple(
                (record.id, segment_from(record.ordinal, record.content_hash, record.payload))
                for record in session.scalars(
                    select(ReferenceSegmentRecord)
                    .where(
                        ReferenceSegmentRecord.work_id == work_id,
                        ReferenceSegmentRecord.material_number == material,
                    )
                    .order_by(ReferenceSegmentRecord.ordinal)
                )
            )

    def segments(self, work_id: str, material: int) -> tuple[tuple[str, Segment], ...]:
        loaded = self._segment_cache(work_id, material)
        if not loaded:
            self._segment_cache.cache_clear()
        return loaded

    def segment_count(self, work_id: str, material: int) -> int:
        with self._transaction() as session:
            return int(
                session.scalar(
                    select(func.count())
                    .select_from(ReferenceSegmentRecord)
                    .where(
                        ReferenceSegmentRecord.work_id == work_id,
                        ReferenceSegmentRecord.material_number == material,
                    )
                )
                or 0
            )

    # ------------------------------------------------------------------ studies
    @staticmethod
    def _study_view(record: ReferenceStudyRecord) -> Payload:
        return {
            **record.payload,
            "id": record.id,
            "project_id": str(record.project_id),
            "work_id": record.work_id,
            "version": record.version,
            "created_at": record.created_at,
            "updated_at": record.updated_at,
        }

    def _study(self, session: Session, project_id: str, study_id: str) -> ReferenceStudyRecord:
        identifier = self._project(project_id)
        record = session.scalar(
            select(ReferenceStudyRecord).where(
                ReferenceStudyRecord.id == study_id, ReferenceStudyRecord.project_id == identifier
            )
        )
        if record is None:
            raise LibraryNotFound
        return record

    def create_study(self, project_id: str, work_id: str, payload: Payload) -> Payload:
        with self._transaction(write=True) as session:
            self._work(session, project_id, work_id)
            now = _now()
            record = ReferenceStudyRecord(
                id=str(uuid4()),
                project_id=ProjectId.parse(project_id),
                work_id=work_id,
                version=1,
                created_at=now,
                updated_at=now,
                payload=payload,
            )
            session.add(record)
            session.flush()
            return self._study_view(record)

    def get_study(self, project_id: str, study_id: str) -> Payload:
        with self._transaction() as session:
            return self._study_view(self._study(session, project_id, study_id))

    def list_studies(self, project_id: str, work_id: str) -> tuple[Payload, ...]:
        with self._transaction() as session:
            self._work(session, project_id, work_id)
            return tuple(
                self._study_view(record)
                for record in session.scalars(
                    select(ReferenceStudyRecord)
                    .where(ReferenceStudyRecord.work_id == work_id)
                    .order_by(ReferenceStudyRecord.created_at, ReferenceStudyRecord.id)
                )
            )

    def mutate_study(
        self,
        project_id: str,
        study_id: str,
        expected_version: int | None,
        change: Callable[[Payload], Payload],
        finding: Payload | None = None,
    ) -> Payload:
        """Change a study, optionally recording one immutable finding in the same commit."""
        with self._transaction(write=True) as session:
            record = self._study(session, project_id, study_id)
            if expected_version is not None and record.version != expected_version:
                raise LibraryConflict
            record.payload = change(dict(record.payload))
            record.version += 1
            record.updated_at = _now()
            if finding is not None:
                session.add(
                    ReferenceFindingRecord(
                        id=finding["id"],
                        study_id=study_id,
                        content_hash=finding["content_hash"],
                        attempt=finding["attempt"],
                        status=finding["status"],
                        created_at=_now(),
                        payload=finding["payload"],
                    )
                )
            try:
                session.flush()
            except IntegrityError:
                raise LibraryConflict from None
            return self._study_view(record)

    def findings(self, study_id: str) -> tuple[Payload, ...]:
        with self._transaction() as session:
            return tuple(
                {
                    "id": record.id,
                    "content_hash": record.content_hash,
                    "attempt": record.attempt,
                    "status": record.status,
                    "created_at": record.created_at,
                    **record.payload,
                }
                for record in session.scalars(
                    select(ReferenceFindingRecord)
                    .where(ReferenceFindingRecord.study_id == study_id)
                    .order_by(ReferenceFindingRecord.created_at, ReferenceFindingRecord.id)
                )
            )

    def interrupted_studies(self) -> tuple[tuple[str, str], ...]:
        with self._transaction() as session:
            return tuple(
                (str(record.project_id), record.id)
                for record in session.scalars(select(ReferenceStudyRecord))
                if record.payload.get("in_flight")
            )

    # ------------------------------------------------------------------ boundary
    def fingerprint_sources(self) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Every retained reference sentence and every confirmed protected term."""
        with self._transaction() as session:
            terms = tuple(
                term
                for payload in session.scalars(select(ReferenceWorkRecord.payload))
                for term in payload.get("protected_terms", ())
            )
            sentences: list[str] = []
            for record in session.scalars(select(ReferenceSegmentRecord)):
                segment = segment_from(record.ordinal, record.content_hash, record.payload)
                sentences.extend(text for _, text in segment.keyed_sentences())
            return tuple(sentences), terms
