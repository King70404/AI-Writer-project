"""P2-01 storage: append-only review target snapshots.

Rows are immutable (database triggers refuse updates and deletes). An identical snapshot
of the same chapter (same fingerprint) is stored once, so every reviewer of the same draft
shares one target id. Writes re-check the source under ``BEGIN IMMEDIATE``.
"""

from collections.abc import Callable

from sqlalchemy import (
    JSON,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    func,
    literal_column,
    select,
)
from sqlalchemy.orm import Mapped, Session, mapped_column

from aiwebnovel.db.base import Base
from aiwebnovel.db.types import PrefixedUlidType
from aiwebnovel.novel_structure.identifiers import ChapterId
from aiwebnovel.project.application.queries import GetProjectQuery
from aiwebnovel.project.application.services import ProjectQueryService
from aiwebnovel.project.errors import ProjectNotFound
from aiwebnovel.project.identifiers import ProjectId
from aiwebnovel.team_review.target_models import (
    MAX_TARGETS_PER_CHAPTER,
    ReviewTarget,
    ReviewTargetInvalid,
    ReviewTargetNotFound,
)


class ReviewTargetRecord(Base):
    __tablename__ = "review_targets"
    __table_args__ = (
        UniqueConstraint("chapter_id", "fingerprint", name="uq_review_target_fingerprint"),
        Index("ix_review_target_chapter", "chapter_id", "created_at"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[ProjectId] = mapped_column(
        PrefixedUlidType(ProjectId), ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    chapter_id: Mapped[ChapterId] = mapped_column(
        PrefixedUlidType(ChapterId), ForeignKey("chapters.id", ondelete="RESTRICT"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(30), nullable=False)
    source_id: Mapped[str | None] = mapped_column(String(60), nullable=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    payload: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)


class SqlAlchemyReviewTargetRepository:
    def __init__(self, sessions: Callable[[], Session], projects: ProjectQueryService) -> None:
        self._sessions = sessions
        self._projects = projects

    def _require_project(self, project_id: str) -> None:
        if self._projects.get_project(GetProjectQuery(project_id)) is None:
            raise ProjectNotFound(ProjectId.parse(project_id))

    def get(self, project_id: str, chapter_id: str, target_id: str) -> ReviewTarget:
        self._require_project(project_id)
        with self._sessions() as session:
            record = session.get(ReviewTargetRecord, target_id)
            if (
                record is None
                or str(record.chapter_id) != chapter_id
                or str(record.project_id) != project_id
            ):
                raise ReviewTargetNotFound
            return ReviewTarget.model_validate(record.payload)

    def list(self, project_id: str, chapter_id: str, limit: int) -> list[ReviewTarget]:
        self._require_project(project_id)
        record = ReviewTargetRecord
        with self._sessions() as session:
            rows = session.scalars(
                select(record)
                .where(
                    record.chapter_id == ChapterId.parse(chapter_id),
                    record.project_id == ProjectId.parse(project_id),
                )
                # Insertion order: snapshots are append-only.
                .order_by(literal_column("rowid").desc())
                .limit(limit)
            ).all()
            return [ReviewTarget.model_validate(row.payload) for row in rows]

    def add(self, target: ReviewTarget, validate: Callable[[], None]) -> tuple[ReviewTarget, bool]:
        """Store ``target`` unless the same snapshot exists; returns (stored, created)."""
        record = ReviewTargetRecord
        with self._sessions() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            self._require_project(target.project_id)
            validate()
            chapter = ChapterId.parse(target.chapter_id)
            existing = session.scalar(
                select(record).where(
                    record.chapter_id == chapter, record.fingerprint == target.fingerprint
                )
            )
            if existing is not None:
                session.rollback()
                return ReviewTarget.model_validate(existing.payload), False
            total = session.scalar(
                select(func.count()).select_from(record).where(record.chapter_id == chapter)
            )
            if (total or 0) >= MAX_TARGETS_PER_CHAPTER:
                raise ReviewTargetInvalid
            session.add(
                record(
                    id=target.id,
                    project_id=ProjectId.parse(target.project_id),
                    chapter_id=chapter,
                    kind=target.kind,
                    source_id=target.source_id,
                    fingerprint=target.fingerprint,
                    created_at=target.created_at,
                    payload=target.model_dump(mode="json"),
                )
            )
            session.commit()
        return target, True
