"""P3-03 transferable methods: method identity, immutable confirmed versions, applications.

A method keeps a fixed identity and is never deleted: candidates hold an editable draft,
each author confirmation appends an immutable version, and disabling only changes the
status. Every use (plot planning, drafting, review) records an immutable application
with the situation, each method's match reason and the exact versions chosen, which may
be none.
"""

from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from aiwebnovel.db.base import Base
from aiwebnovel.db.types import PrefixedUlidType
from aiwebnovel.project.identifiers import ProjectId


class WritingMethodRecord(Base):
    __tablename__ = "writing_methods"
    __table_args__ = (
        CheckConstraint("version > 0", name="ck_writing_methods_version"),
        CheckConstraint("current_number >= 0", name="ck_writing_methods_current"),
        CheckConstraint(
            "status IN ('candidate', 'active', 'disabled')", name="ck_writing_methods_status"
        ),
        Index("ix_writing_methods_project", "project_id"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[ProjectId] = mapped_column(
        PrefixedUlidType(ProjectId), ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    current_number: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(40), nullable=False)
    draft: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


class WritingMethodVersionRecord(Base):
    __tablename__ = "writing_method_versions"
    __table_args__ = (
        CheckConstraint("number > 0", name="ck_writing_method_versions_number"),
        UniqueConstraint("method_id", "number", name="uq_writing_method_versions"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    method_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("writing_methods.id", ondelete="RESTRICT"), nullable=False
    )
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    confirmed_at: Mapped[str] = mapped_column(String(40), nullable=False)
    fields: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


class WritingMethodApplicationRecord(Base):
    __tablename__ = "writing_method_applications"
    __table_args__ = (
        CheckConstraint(
            "layer IN ('planning', 'drafting', 'review')",
            name="ck_writing_method_applications_layer",
        ),
        Index("ix_writing_method_applications_scope", "project_id", "layer", "chapter_id"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[ProjectId] = mapped_column(
        PrefixedUlidType(ProjectId), ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    layer: Mapped[str] = mapped_column(String(10), nullable=False)
    chapter_id: Mapped[str | None] = mapped_column(
        String(30), ForeignKey("chapters.id", ondelete="RESTRICT"), nullable=True
    )
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    situation: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    result: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    block: Mapped[str] = mapped_column(Text, nullable=False)
