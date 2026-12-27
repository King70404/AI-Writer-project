"""P3-06 personal experience rows: scoped, versioned, auditable author preferences.

``personal_experiences`` keeps one identity per experience the author chose to put into
effect (from a P3-05 confirmed candidate preference or a confirmed P3-03 method), its
status (active/disabled/spent/deleted) and current version number. Identity never
changes, the number never goes back, rows are never deleted: a deletion clears the
content and keeps only the minimal version information.

``personal_experience_versions`` keeps each author-saved version (description, scope,
stance, exceptions); content can only be cleared (deletion), never rewritten.
``personal_experience_uses`` records which frozen request used which version; immutable.
``personal_experience_profiles`` keeps, per project, its declared genres and the
author's conflict decisions (which experience to keep when two disagree).
"""

from typing import Any

from sqlalchemy import JSON, CheckConstraint, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from aiwebnovel.db.base import Base
from aiwebnovel.db.types import PrefixedUlidType
from aiwebnovel.project.identifiers import ProjectId


class PersonalExperienceRecord(Base):
    __tablename__ = "personal_experiences"
    __table_args__ = (
        CheckConstraint("version > 0", name="ck_personal_experiences_version"),
        CheckConstraint("current_number > 0", name="ck_personal_experiences_number"),
        CheckConstraint(
            "status IN ('active', 'disabled', 'spent', 'deleted')",
            name="ck_personal_experiences_status",
        ),
        CheckConstraint(
            "source_kind IN ('author_edit', 'method')", name="ck_personal_experiences_source"
        ),
        CheckConstraint(
            "scope_kind IN ('once', 'character', 'book', 'genre', 'cross_book')",
            name="ck_personal_experiences_scope",
        ),
        Index("ix_personal_experiences_project", "owner_project_id"),
        Index("ix_personal_experiences_scope", "scope_kind", "status"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    owner_project_id: Mapped[ProjectId] = mapped_column(
        PrefixedUlidType(ProjectId), ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    source_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    source_id: Mapped[str] = mapped_column(String(40), nullable=False)
    scope_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    current_number: Mapped[int] = mapped_column(nullable=False)
    version: Mapped[int] = mapped_column(nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(40), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


class PersonalExperienceVersionRecord(Base):
    __tablename__ = "personal_experience_versions"
    __table_args__ = (
        CheckConstraint("number > 0", name="ck_personal_experience_versions_number"),
        Index("uq_personal_experience_versions_number", "experience_id", "number", unique=True),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    experience_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("personal_experiences.id", ondelete="RESTRICT"), nullable=False
    )
    number: Mapped[int] = mapped_column(nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    content: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True), nullable=True)


class PersonalExperienceUseRecord(Base):
    __tablename__ = "personal_experience_uses"
    __table_args__ = (
        Index("ix_personal_experience_uses_project", "project_id", "chapter_id"),
        Index("ix_personal_experience_uses_experience", "experience_id"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[ProjectId] = mapped_column(
        PrefixedUlidType(ProjectId), ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    chapter_id: Mapped[str] = mapped_column(String(40), nullable=False)
    experience_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("personal_experiences.id", ondelete="RESTRICT"), nullable=False
    )
    version_id: Mapped[str] = mapped_column(String(36), nullable=False)
    version_number: Mapped[int] = mapped_column(nullable=False)
    request_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    detail: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


class PersonalExperienceProfileRecord(Base):
    __tablename__ = "personal_experience_profiles"
    __table_args__ = (
        CheckConstraint("version > 0", name="ck_personal_experience_profiles_version"),
    )
    project_id: Mapped[ProjectId] = mapped_column(
        PrefixedUlidType(ProjectId),
        ForeignKey("projects.id", ondelete="RESTRICT"),
        primary_key=True,
    )
    version: Mapped[int] = mapped_column(nullable=False)
    updated_at: Mapped[str] = mapped_column(String(40), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
