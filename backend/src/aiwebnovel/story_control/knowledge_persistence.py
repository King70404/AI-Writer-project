"""Append-only P1-01 knowledge revisions; every write re-validates under the SQLite writer lock.

A withdrawal is an ordinary revision whose payload says ``status: withdrawn`` with a reason;
database triggers refuse any UPDATE or DELETE, so earlier versions stay readable.
"""

import builtins
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from pydantic import TypeAdapter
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
from aiwebnovel.story_control.knowledge_models import (
    KnowledgeItem,
    KnowledgeNotFound,
    KnowledgeRevision,
    KnowledgeVersionConflict,
    Proposition,
    Stance,
)

_ITEM = TypeAdapter[KnowledgeItem](KnowledgeItem)
_KINDS: dict[str, type[Proposition | Stance]] = {"proposition": Proposition, "stance": Stance}


class StoryKnowledgeRevisionRecord(Base):
    __tablename__ = "story_knowledge_revisions"
    __table_args__ = (
        UniqueConstraint("kind", "entity_id", "version", name="uq_story_knowledge_version"),
        CheckConstraint("version > 0", name="ck_story_knowledge_version"),
        CheckConstraint("kind IN ('proposition','stance')", name="ck_story_knowledge_kind"),
        Index("ix_story_knowledge_project", "project_id", "kind", "entity_id", "version"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    entity_id: Mapped[str] = mapped_column(String(60), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    version: Mapped[int] = mapped_column(nullable=False)
    project_id: Mapped[ProjectId] = mapped_column(
        PrefixedUlidType(ProjectId), ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SqlAlchemyKnowledgeRepository:
    def __init__(self, sessions: Callable[[], Session], projects: ProjectQueryService) -> None:
        self._sessions = sessions
        self._projects = projects

    def _require_project(self, project_id: str) -> ProjectId:
        identifier = ProjectId.parse(project_id)
        if self._projects.get_project(GetProjectQuery(project_id)) is None:
            raise ProjectNotFound(identifier)
        return identifier

    @staticmethod
    def _latest(session: Session, project_id: ProjectId) -> tuple[KnowledgeItem, ...]:
        record = StoryKnowledgeRevisionRecord
        latest = (
            select(
                record.kind,
                record.entity_id,
                func.max(record.version).label("version"),
                func.min(literal_column("story_knowledge_revisions.rowid")).label("first"),
            )
            .where(record.project_id == project_id)
            .group_by(record.kind, record.entity_id)
            .subquery()
        )
        rows = session.scalars(
            select(record)
            .join(
                latest,
                and_(
                    record.kind == latest.c.kind,
                    record.entity_id == latest.c.entity_id,
                    record.version == latest.c.version,
                ),
            )
            .order_by(record.kind, latest.c.first)
        )
        return tuple(_KINDS[row.kind].model_validate(row.payload) for row in rows)

    def list(self, project_id: str) -> tuple[KnowledgeItem, ...]:
        identifier = self._require_project(project_id)
        with self._sessions() as session:
            return self._latest(session, identifier)

    def history(
        self, project_id: str, kind: str, entity_id: str
    ) -> builtins.list[KnowledgeRevision]:
        identifier = self._require_project(project_id)
        record = StoryKnowledgeRevisionRecord
        with self._sessions() as session:
            rows = list(
                session.scalars(
                    select(record)
                    .where(
                        record.project_id == identifier,
                        record.kind == kind,
                        record.entity_id == entity_id,
                    )
                    .order_by(record.version)
                )
            )
        if not rows:
            raise KnowledgeNotFound
        return [
            KnowledgeRevision(
                version=row.version,
                revision_id=row.id,
                created_at=row.created_at.isoformat(),
                item=_KINDS[row.kind].model_validate(row.payload),
            )
            for row in rows
        ]

    def save(
        self,
        item: KnowledgeItem,
        expected_version: int,
        validate: Callable[[tuple[KnowledgeItem, ...]], None],
    ) -> KnowledgeItem:
        with self._sessions() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            identifier = self._require_project(item.project_id)
            current_items = self._latest(session, identifier)
            current = next(
                (
                    existing
                    for existing in current_items
                    if existing.kind == item.kind and existing.id == item.id
                ),
                None,
            )
            if (0 if current is None else current.version) != expected_version:
                raise KnowledgeVersionConflict
            if current is None:
                record = StoryKnowledgeRevisionRecord
                # An id from another project is never reused or overwritten.
                taken = session.scalar(
                    select(record.id)
                    .where(record.kind == item.kind, record.entity_id == item.id)
                    .limit(1)
                )
                if taken is not None:
                    raise KnowledgeVersionConflict
            validate(current_items)
            session.add(
                StoryKnowledgeRevisionRecord(
                    id=item.revision_id,
                    entity_id=item.id,
                    kind=item.kind,
                    version=item.version,
                    project_id=identifier,
                    payload=_ITEM.dump_python(item, mode="json"),
                    created_at=datetime.now(UTC),
                )
            )
            session.commit()
        return item
