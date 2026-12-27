"""P3-05 author-edit rows: evidence of adopted edits and the author's suggestion decisions.

``author_edit_records`` keeps one row per adopted, edited chapter-draft segment. Its
identity and ``evidence`` (location, scene, character, diff hunks, local analysis) never
change; only the author's ``classification`` and the row version move. Rows are never
deleted. ``author_edit_preferences`` keeps the author's decision on a suggested
preference (confirmed as a *candidate* preference, or dismissed so it is not offered
again). A decision is revoked by clearing ``active``; it is never reactivated or deleted.
"""

from typing import Any

from sqlalchemy import JSON, Boolean, CheckConstraint, ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column

from aiwebnovel.db.base import Base
from aiwebnovel.db.types import PrefixedUlidType
from aiwebnovel.project.identifiers import ProjectId


class AuthorEditRecord(Base):
    __tablename__ = "author_edit_records"
    __table_args__ = (
        CheckConstraint("version > 0", name="ck_author_edit_records_version"),
        CheckConstraint("segment_index >= 0", name="ck_author_edit_records_segment"),
        Index("ix_author_edit_records_project", "project_id"),
        Index(
            "uq_author_edit_records_segment",
            "draft_id",
            "segment_index",
            "revision_id",
            unique=True,
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[ProjectId] = mapped_column(
        PrefixedUlidType(ProjectId), ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    chapter_id: Mapped[str] = mapped_column(String(40), nullable=False)
    draft_id: Mapped[str] = mapped_column(String(40), nullable=False)
    segment_index: Mapped[int] = mapped_column(nullable=False)
    revision_id: Mapped[str] = mapped_column(String(40), nullable=False)
    scene_key: Mapped[str] = mapped_column(String(200), nullable=False)
    version: Mapped[int] = mapped_column(nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(40), nullable=False)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    classification: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


class AuthorEditPreferenceRecord(Base):
    __tablename__ = "author_edit_preferences"
    __table_args__ = (
        CheckConstraint("version > 0", name="ck_author_edit_preferences_version"),
        CheckConstraint(
            "status IN ('confirmed', 'dismissed')", name="ck_author_edit_preferences_status"
        ),
        CheckConstraint(
            "scope_kind IN ('character', 'book')", name="ck_author_edit_preferences_scope"
        ),
        Index("ix_author_edit_preferences_project", "project_id"),
        Index("uq_author_edit_preferences_key", "project_id", "idempotency_key", unique=True),
        Index(
            "uq_author_edit_preferences_active",
            "project_id",
            "pattern",
            "scope_kind",
            "scope_value",
            unique=True,
            sqlite_where=text("active = 1"),
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[ProjectId] = mapped_column(
        PrefixedUlidType(ProjectId), ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    pattern: Mapped[str] = mapped_column(String(60), nullable=False)
    scope_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    scope_value: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(100), nullable=False)
    version: Mapped[int] = mapped_column(nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(40), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
