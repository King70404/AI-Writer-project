"""P3-01 reference library rows: a zone apart from manuscript, facts and rules.

Material chunks and parsed segments are immutable; works, studies and findings keep a
fixed identity and are never deleted (history is retained, like other author records).
"""

from typing import Any

from sqlalchemy import JSON, CheckConstraint, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from aiwebnovel.db.base import Base
from aiwebnovel.db.types import PrefixedUlidType
from aiwebnovel.project.identifiers import ProjectId


class ReferenceWorkRecord(Base):
    __tablename__ = "reference_works"
    __table_args__ = (
        CheckConstraint("version > 0", name="ck_reference_works_version"),
        Index("ix_reference_works_project", "project_id"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[ProjectId] = mapped_column(
        PrefixedUlidType(ProjectId), ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    version: Mapped[int] = mapped_column(nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(40), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


class ReferenceMaterialChunkRecord(Base):
    __tablename__ = "reference_material_chunks"
    __table_args__ = (
        CheckConstraint("material_number > 0", name="ck_reference_chunks_material"),
        CheckConstraint("ordinal > 0", name="ck_reference_chunks_ordinal"),
        UniqueConstraint("work_id", "material_number", "ordinal", name="uq_reference_chunks"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    work_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("reference_works.id", ondelete="RESTRICT"), nullable=False
    )
    material_number: Mapped[int] = mapped_column(nullable=False)
    ordinal: Mapped[int] = mapped_column(nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)


class ReferenceSegmentRecord(Base):
    __tablename__ = "reference_segments"
    __table_args__ = (
        CheckConstraint("material_number > 0", name="ck_reference_segments_material"),
        CheckConstraint("ordinal > 0", name="ck_reference_segments_ordinal"),
        UniqueConstraint("work_id", "material_number", "ordinal", name="uq_reference_segments"),
        Index("ix_reference_segments_hash", "work_id", "content_hash"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    work_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("reference_works.id", ondelete="RESTRICT"), nullable=False
    )
    material_number: Mapped[int] = mapped_column(nullable=False)
    ordinal: Mapped[int] = mapped_column(nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


class ReferenceStudyRecord(Base):
    __tablename__ = "reference_studies"
    __table_args__ = (
        CheckConstraint("version > 0", name="ck_reference_studies_version"),
        Index("ix_reference_studies_work", "work_id"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[ProjectId] = mapped_column(
        PrefixedUlidType(ProjectId), ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    work_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("reference_works.id", ondelete="RESTRICT"), nullable=False
    )
    version: Mapped[int] = mapped_column(nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(40), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


class ReferenceFindingRecord(Base):
    __tablename__ = "reference_findings"
    __table_args__ = (
        CheckConstraint("status IN ('done','failed')", name="ck_reference_findings_status"),
        CheckConstraint("attempt > 0", name="ck_reference_findings_attempt"),
        UniqueConstraint("study_id", "content_hash", "attempt", name="uq_reference_findings"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    study_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("reference_studies.id", ondelete="RESTRICT"), nullable=False
    )
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    attempt: Mapped[int] = mapped_column(nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
