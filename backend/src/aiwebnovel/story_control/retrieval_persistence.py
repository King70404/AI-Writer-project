"""Append-only P1-04 retrieval-term revisions, re-validated under the SQLite writer lock.

Every save appends one complete revision (a withdrawal is a revision with ``archived`` and a
reason); database triggers refuse UPDATE and DELETE, so earlier versions stay readable.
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
from aiwebnovel.story_control.retrieval_models import (
    EntityRevision,
    StoryEntity,
    StoryEntityNotFound,
    StoryEntityVersionConflict,
)


class StoryEntityRevisionRecord(Base):
    __tablename__ = "story_entity_revisions"
    __table_args__ = (
        UniqueConstraint("entity_id", "version", name="uq_story_entity_version"),
        CheckConstraint("version > 0", name="ck_story_entity_version"),
        Index("ix_story_entity_project", "project_id", "entity_id", "version"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    entity_id: Mapped[str] = mapped_column(String(60), nullable=False)
    version: Mapped[int] = mapped_column(nullable=False)
    project_id: Mapped[ProjectId] = mapped_column(
        PrefixedUlidType(ProjectId), ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SqlAlchemyStoryEntityRepository:
    def __init__(self, sessions: Callable[[], Session], projects: ProjectQueryService) -> None:
        self._sessions = sessions
        self._projects = projects

    def _require_project(self, project_id: str) -> ProjectId:
        identifier = ProjectId.parse(project_id)
        if self._projects.get_project(GetProjectQuery(project_id)) is None:
            raise ProjectNotFound(identifier)
        return identifier

    @staticmethod
    def _latest(session: Session, project_id: ProjectId) -> tuple[StoryEntity, ...]:
        record = StoryEntityRevisionRecord
        latest = (
            select(
                record.entity_id,
                func.max(record.version).label("version"),
                func.min(literal_column("story_entity_revisions.rowid")).label("first"),
            )
            .where(record.project_id == project_id)
            .group_by(record.entity_id)
            .subquery()
        )
        rows = session.scalars(
            select(record)
            .join(
                latest,
                and_(
                    record.entity_id == latest.c.entity_id,
                    record.version == latest.c.version,
                ),
            )
            .order_by(latest.c.first)
        )
        return tuple(StoryEntity.model_validate(row.payload) for row in rows)

    def list(self, project_id: str) -> tuple[StoryEntity, ...]:
        identifier = self._require_project(project_id)
        with self._sessions() as session:
            return self._latest(session, identifier)

    def history(self, project_id: str, entity_id: str) -> builtins.list[EntityRevision]:
        identifier = self._require_project(project_id)
        record = StoryEntityRevisionRecord
        with self._sessions() as session:
            rows = list(
                session.scalars(
                    select(record)
                    .where(record.project_id == identifier, record.entity_id == entity_id)
                    .order_by(record.version)
                )
            )
        if not rows:
            raise StoryEntityNotFound
        return [
            EntityRevision(
                version=row.version,
                revision_id=row.id,
                created_at=row.created_at.isoformat(),
                item=StoryEntity.model_validate(row.payload),
            )
            for row in rows
        ]

    def save(
        self,
        item: StoryEntity,
        expected_version: int,
        validate: Callable[[tuple[StoryEntity, ...]], None],
    ) -> StoryEntity:
        with self._sessions() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            identifier = self._require_project(item.project_id)
            current_items = self._latest(session, identifier)
            current = next((existing for existing in current_items if existing.id == item.id), None)
            if (0 if current is None else current.version) != expected_version:
                raise StoryEntityVersionConflict
            if current is None:
                record = StoryEntityRevisionRecord
                # An id from another project is never reused or overwritten.
                taken = session.scalar(
                    select(record.id).where(record.entity_id == item.id).limit(1)
                )
                if taken is not None:
                    raise StoryEntityVersionConflict
            validate(current_items)
            session.add(
                StoryEntityRevisionRecord(
                    id=item.revision_id,
                    entity_id=item.id,
                    version=item.version,
                    project_id=identifier,
                    payload=item.model_dump(mode="json"),
                    created_at=datetime.now(UTC),
                )
            )
            session.commit()
        return item
