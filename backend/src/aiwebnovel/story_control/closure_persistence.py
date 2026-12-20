"""P1-07 storage: closure candidates, append-only summary revisions and impact decisions.

Closures are candidate records (versioned, mutable under the writer lock). Summary
revisions and impact review decisions are append-only; database triggers refuse updates
and deletes. Every write re-reads under ``BEGIN IMMEDIATE``.
"""

import builtins
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    and_,
    func,
    literal_column,
    select,
)
from sqlalchemy.orm import Mapped, Session, mapped_column

from aiwebnovel.db.base import Base
from aiwebnovel.db.types import PrefixedUlidType
from aiwebnovel.project.application.queries import GetProjectQuery
from aiwebnovel.project.application.services import ProjectQueryService
from aiwebnovel.project.errors import ProjectNotFound
from aiwebnovel.project.identifiers import ProjectId
from aiwebnovel.story_control.closure_models import (
    MAX_IMPACT_REVIEWS_PER_PROJECT,
    MAX_SUMMARIES_PER_PROJECT,
    Closure,
    ClosureNotFound,
    ClosureVersionConflict,
    ImpactInvalid,
    ImpactReviewRecord,
    StorySummary,
    SummaryInvalid,
    SummaryNotFound,
    SummaryRevisionView,
    SummaryVersionConflict,
)


class StoryClosureRecord(Base):
    __tablename__ = "story_closures"
    __table_args__ = (
        CheckConstraint("version > 0", name="ck_story_closure_version"),
        Index("ix_story_closure_project", "project_id"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[ProjectId] = mapped_column(
        PrefixedUlidType(ProjectId), ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


class StorySummaryRevisionRecord(Base):
    __tablename__ = "story_summary_revisions"
    __table_args__ = (
        UniqueConstraint("summary_id", "version", name="uq_story_summary_version"),
        CheckConstraint("version > 0", name="ck_story_summary_version"),
        Index("ix_story_summary_project", "project_id", "summary_id", "version"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    summary_id: Mapped[str] = mapped_column(String(60), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    project_id: Mapped[ProjectId] = mapped_column(
        PrefixedUlidType(ProjectId), ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class StoryImpactReviewRecord(Base):
    __tablename__ = "story_impact_reviews"
    __table_args__ = (Index("ix_story_impact_review_project", "project_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[ProjectId] = mapped_column(
        PrefixedUlidType(ProjectId), ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class _Projects:
    def __init__(self, sessions: Callable[[], Session], projects: ProjectQueryService) -> None:
        self._sessions = sessions
        self._projects = projects

    def _active(self, project_id: str) -> ProjectId:
        identifier = ProjectId.parse(project_id)
        if self._projects.get_project(GetProjectQuery(project_id)) is None:
            raise ProjectNotFound(identifier)
        return identifier


class SqlAlchemyClosureStore(_Projects):
    @staticmethod
    def _record(session: Session, project: ProjectId, closure_id: str) -> StoryClosureRecord:
        record = session.scalar(
            select(StoryClosureRecord).where(
                StoryClosureRecord.id == closure_id, StoryClosureRecord.project_id == project
            )
        )
        if record is None:
            raise ClosureNotFound
        return record

    def recover_interrupted(self) -> None:
        """A send interrupted by a restart is failed, never resent automatically."""
        with self._sessions() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            for record in session.scalars(
                select(StoryClosureRecord).where(
                    func.json_extract(StoryClosureRecord.payload, "$.status") == "running"
                )
            ):
                closure = Closure.model_validate(record.payload)
                record.payload = Closure.model_validate(
                    {**closure.model_dump(), "status": "failed", "error": "AIProviderInterrupted"}
                ).model_dump(mode="json")
                record.version += 1
            session.commit()

    def create(self, closure: Closure) -> tuple[Closure, int]:
        with self._sessions() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            project = self._active(closure.project_id)
            session.add(
                StoryClosureRecord(
                    id=closure.id,
                    project_id=project,
                    version=1,
                    payload=closure.model_dump(mode="json"),
                )
            )
            session.commit()
        return closure, 1

    def get(self, project_id: str, closure_id: str) -> tuple[Closure, int]:
        project = self._active(project_id)
        with self._sessions() as session:
            record = self._record(session, project, closure_id)
            return Closure.model_validate(record.payload), record.version

    def list_all(self, project_id: str) -> tuple[tuple[Closure, int], ...]:
        project = self._active(project_id)
        with self._sessions() as session:
            records = session.scalars(
                select(StoryClosureRecord)
                .where(StoryClosureRecord.project_id == project)
                .order_by(literal_column("story_closures.rowid").desc())
            ).all()
            return tuple((Closure.model_validate(item.payload), item.version) for item in records)

    def count(self, project_id: str) -> int:
        project = self._active(project_id)
        with self._sessions() as session:
            return int(
                session.scalar(
                    select(func.count())
                    .select_from(StoryClosureRecord)
                    .where(StoryClosureRecord.project_id == project)
                )
                or 0
            )

    def mutate(
        self,
        project_id: str,
        closure_id: str,
        expected_version: int | None,
        transition: Callable[[Closure], Closure],
    ) -> tuple[Closure, int]:
        with self._sessions() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            project = self._active(project_id)
            record = self._record(session, project, closure_id)
            if expected_version is not None and record.version != expected_version:
                raise ClosureVersionConflict
            current = Closure.model_validate(record.payload)
            updated = transition(current)
            if updated == current:
                return current, record.version
            record.payload = updated.model_dump(mode="json")
            record.version += 1
            version = record.version
            session.commit()
        return updated, version


class SqlAlchemySummaryRepository(_Projects):
    @staticmethod
    def _latest(session: Session, project: ProjectId) -> list[StorySummary]:
        record = StorySummaryRevisionRecord
        latest = (
            select(
                record.summary_id,
                func.max(record.version).label("version"),
                func.min(literal_column("story_summary_revisions.rowid")).label("first"),
            )
            .where(record.project_id == project)
            .group_by(record.summary_id)
            .subquery()
        )
        rows = session.scalars(
            select(record)
            .join(
                latest,
                and_(
                    record.summary_id == latest.c.summary_id,
                    record.version == latest.c.version,
                ),
            )
            .order_by(latest.c.first)
        )
        return [StorySummary.model_validate(row.payload) for row in rows]

    def list(self, project_id: str) -> list[StorySummary]:
        project = self._active(project_id)
        with self._sessions() as session:
            return self._latest(session, project)

    def history(self, project_id: str, summary_id: str) -> builtins.list[SummaryRevisionView]:
        project = self._active(project_id)
        with self._sessions() as session:
            rows = session.scalars(
                select(StorySummaryRevisionRecord)
                .where(
                    StorySummaryRevisionRecord.project_id == project,
                    StorySummaryRevisionRecord.summary_id == summary_id,
                )
                .order_by(StorySummaryRevisionRecord.version)
            ).all()
            if not rows:
                raise SummaryNotFound
            return [
                SummaryRevisionView(
                    version=row.version,
                    revision_id=row.id,
                    created_at=row.created_at.isoformat(),
                    item=StorySummary.model_validate(row.payload),
                )
                for row in rows
            ]

    def save(
        self,
        summary: StorySummary,
        expected_version: int,
        validate: Callable[[builtins.list[StorySummary]], None],
    ) -> StorySummary:
        with self._sessions() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            project = self._active(summary.project_id)
            current_items = self._latest(session, project)
            current = next((item for item in current_items if item.id == summary.id), None)
            if (0 if current is None else current.version) != expected_version:
                raise SummaryVersionConflict
            if current is None and len(current_items) >= MAX_SUMMARIES_PER_PROJECT:
                raise SummaryInvalid
            validate(current_items)
            session.add(
                StorySummaryRevisionRecord(
                    id=summary.revision_id,
                    summary_id=summary.id,
                    version=summary.version,
                    project_id=project,
                    payload=summary.model_dump(mode="json"),
                    created_at=datetime.now(UTC),
                )
            )
            session.commit()
        return summary


class SqlAlchemyImpactReviewRepository(_Projects):
    def list(self, project_id: str) -> list[ImpactReviewRecord]:
        project = self._active(project_id)
        with self._sessions() as session:
            rows = session.scalars(
                select(StoryImpactReviewRecord)
                .where(StoryImpactReviewRecord.project_id == project)
                .order_by(literal_column("story_impact_reviews.rowid"))
            ).all()
            return [ImpactReviewRecord.model_validate(row.payload) for row in rows]

    def add(self, review: ImpactReviewRecord) -> ImpactReviewRecord:
        with self._sessions() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            project = self._active(review.project_id)
            total = session.scalar(
                select(func.count())
                .select_from(StoryImpactReviewRecord)
                .where(StoryImpactReviewRecord.project_id == project)
            )
            if int(total or 0) >= MAX_IMPACT_REVIEWS_PER_PROJECT:
                raise ImpactInvalid
            session.add(
                StoryImpactReviewRecord(
                    id=review.id,
                    project_id=project,
                    payload=review.model_dump(mode="json"),
                    created_at=datetime.now(UTC),
                )
            )
            session.commit()
        return review
