"""P2-04 storage: one record per reviewer request (人物与因果、连续性、语言叙事).

Writes run under ``BEGIN IMMEDIATE`` with a version check; model requests never run inside
them. Rows are never deleted and their identity never changes (database triggers).
"""

import copy
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import JSON, CheckConstraint, ForeignKey, Index, Integer, String, func, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from aiwebnovel.db.base import Base
from aiwebnovel.db.types import PrefixedUlidType
from aiwebnovel.novel_structure.identifiers import ChapterId
from aiwebnovel.project.application.queries import GetProjectQuery
from aiwebnovel.project.application.services import ProjectQueryService
from aiwebnovel.project.errors import ProjectNotFound
from aiwebnovel.project.identifiers import ProjectId
from aiwebnovel.team_review.reviewer_models import (
    MAX_REVIEWS_PER_CHAPTER,
    TeamReviewConflict,
    TeamReviewNotFound,
)


class TeamReviewRecord(Base):
    __tablename__ = "team_reviews"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('character_causality','continuity','language_narrative',"
            "'chief_editor','chapter_review','volume_review',"
            "'revision','revision_recheck','revision_rerule')",
            name="ck_team_review_kind",
        ),
        CheckConstraint("version > 0", name="ck_team_review_version"),
        Index("ix_team_review_chapter", "chapter_id", "kind"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[ProjectId] = mapped_column(
        PrefixedUlidType(ProjectId), ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    chapter_id: Mapped[ChapterId] = mapped_column(
        PrefixedUlidType(ChapterId), ForeignKey("chapters.id", ondelete="RESTRICT"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(30), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(40), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


@dataclass
class ReviewRow:
    id: str
    project_id: str
    chapter_id: str
    kind: str
    version: int
    created_at: str
    updated_at: str
    payload: dict[str, Any]


def _row(record: TeamReviewRecord) -> ReviewRow:
    return ReviewRow(
        record.id,
        str(record.project_id),
        str(record.chapter_id),
        record.kind,
        record.version,
        record.created_at,
        record.updated_at,
        copy.deepcopy(record.payload),
    )


class SqlAlchemyTeamReviewStore:
    def __init__(self, sessions: Callable[[], Session], projects: ProjectQueryService) -> None:
        self._sessions = sessions
        self._projects = projects

    def _require_project(self, project_id: str) -> None:
        if self._projects.get_project(GetProjectQuery(project_id)) is None:
            raise ProjectNotFound(ProjectId.parse(project_id))

    def get(self, chapter_id: str, review_id: str) -> ReviewRow:
        with self._sessions() as session:
            record = session.get(TeamReviewRecord, review_id)
            if record is None or str(record.chapter_id) != chapter_id:
                raise TeamReviewNotFound
            self._require_project(str(record.project_id))
            return _row(record)

    def list_kind(self, chapter_id: str, kind: str) -> list[ReviewRow]:
        with self._sessions() as session:
            records = session.scalars(
                select(TeamReviewRecord)
                .where(
                    TeamReviewRecord.chapter_id == ChapterId.parse(chapter_id),
                    TeamReviewRecord.kind == kind,
                )
                .order_by(TeamReviewRecord.created_at.desc())
                .limit(MAX_REVIEWS_PER_CHAPTER)
            ).all()
            return [_row(record) for record in records]

    def add(self, row: ReviewRow) -> ReviewRow:
        with self._sessions() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            self._require_project(row.project_id)
            chapter = ChapterId.parse(row.chapter_id)
            total = session.scalar(
                select(func.count())
                .select_from(TeamReviewRecord)
                .where(TeamReviewRecord.chapter_id == chapter)
            )
            if (total or 0) >= MAX_REVIEWS_PER_CHAPTER:
                raise TeamReviewConflict(("本章审阅记录已达上限",))
            session.add(
                TeamReviewRecord(
                    id=row.id,
                    project_id=ProjectId.parse(row.project_id),
                    chapter_id=chapter,
                    kind=row.kind,
                    version=row.version,
                    created_at=row.created_at,
                    updated_at=row.updated_at,
                    payload=row.payload,
                )
            )
            session.commit()
        return row

    def save(
        self,
        row: ReviewRow,
        expected_version: int,
        check: Callable[[ReviewRow], None] | None = None,
    ) -> ReviewRow:
        """Write ``row`` if the stored version is still ``expected_version``."""
        with self._sessions() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            record = session.get(TeamReviewRecord, row.id)
            if record is None:
                raise TeamReviewNotFound
            if record.version != expected_version:
                raise TeamReviewConflict(("审阅记录已变化",))
            if check is not None:
                check(_row(record))
            record.version = row.version
            record.updated_at = row.updated_at
            record.payload = row.payload
            session.commit()
        return row

    def running(self) -> list[ReviewRow]:
        with self._sessions() as session:
            records = session.scalars(
                select(TeamReviewRecord).where(
                    func.json_extract(TeamReviewRecord.payload, "$.status") == "running"
                )
            ).all()
            return [_row(record) for record in records]
