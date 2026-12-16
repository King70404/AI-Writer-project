"""Append-only P1-02 character traits revisions, re-validated under the SQLite writer lock.

Every save appends one complete revision; database triggers refuse UPDATE and DELETE, so
earlier versions stay readable. One traits document per character, versioned on its own
strong ETag (the character card itself is not rewritten).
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
    func,
    select,
)
from sqlalchemy.orm import Mapped, Session, mapped_column

from aiwebnovel.db.base import Base
from aiwebnovel.db.types import PrefixedUlidType
from aiwebnovel.project.application.queries import GetProjectQuery
from aiwebnovel.project.application.services import ProjectQueryService
from aiwebnovel.project.errors import ProjectNotFound
from aiwebnovel.project.identifiers import ProjectId
from aiwebnovel.story_control.character_situation_models import (
    CharacterTraits,
    CharacterTraitsVersionConflict,
    TraitsRevision,
)
from aiwebnovel.story_control.models import StoryControlNotFound


class CharacterTraitRevisionRecord(Base):
    __tablename__ = "character_trait_revisions"
    __table_args__ = (
        UniqueConstraint("character_id", "version", name="uq_character_trait_version"),
        CheckConstraint("version > 0", name="ck_character_trait_version"),
        Index("ix_character_trait_project", "project_id", "character_id", "version"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    character_id: Mapped[str] = mapped_column(String(60), nullable=False)
    version: Mapped[int] = mapped_column(nullable=False)
    project_id: Mapped[ProjectId] = mapped_column(
        PrefixedUlidType(ProjectId), ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SqlAlchemyCharacterTraitsRepository:
    def __init__(self, sessions: Callable[[], Session], projects: ProjectQueryService) -> None:
        self._sessions = sessions
        self._projects = projects

    def _require_project(self, project_id: str) -> ProjectId:
        identifier = ProjectId.parse(project_id)
        if self._projects.get_project(GetProjectQuery(project_id)) is None:
            raise ProjectNotFound(identifier)
        return identifier

    @staticmethod
    def _latest(
        session: Session, project_id: ProjectId, character_id: str
    ) -> CharacterTraits | None:
        record = CharacterTraitRevisionRecord
        row = session.scalar(
            select(record)
            .where(record.project_id == project_id, record.character_id == character_id)
            .order_by(record.version.desc())
            .limit(1)
        )
        return None if row is None else CharacterTraits.model_validate(row.payload)

    def get(self, project_id: str, character_id: str) -> CharacterTraits | None:
        identifier = self._require_project(project_id)
        with self._sessions() as session:
            return self._latest(session, identifier, character_id)

    def history(self, project_id: str, character_id: str) -> builtins.list[TraitsRevision]:
        identifier = self._require_project(project_id)
        record = CharacterTraitRevisionRecord
        with self._sessions() as session:
            rows = list(
                session.scalars(
                    select(record)
                    .where(record.project_id == identifier, record.character_id == character_id)
                    .order_by(record.version)
                )
            )
        if not rows:
            raise StoryControlNotFound
        return [
            TraitsRevision(
                version=row.version,
                revision_id=row.id,
                created_at=row.created_at.isoformat(),
                item=CharacterTraits.model_validate(row.payload),
            )
            for row in rows
        ]

    def save(
        self,
        item: CharacterTraits,
        expected_version: int,
        validate: Callable[[], None],
    ) -> CharacterTraits:
        with self._sessions() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            identifier = self._require_project(item.project_id)
            current = self._latest(session, identifier, item.id)
            if (0 if current is None else current.version) != expected_version:
                raise CharacterTraitsVersionConflict
            if current is None:
                record = CharacterTraitRevisionRecord
                # A character id already used in another project is never written over.
                taken = session.scalar(
                    select(func.count()).select_from(record).where(record.character_id == item.id)
                )
                if taken:
                    raise CharacterTraitsVersionConflict
            validate()
            session.add(
                CharacterTraitRevisionRecord(
                    id=item.revision_id,
                    character_id=item.id,
                    version=item.version,
                    project_id=identifier,
                    payload=item.model_dump(mode="json"),
                    created_at=datetime.now(UTC),
                )
            )
            session.commit()
        return item
