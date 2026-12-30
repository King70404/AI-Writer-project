"""P3-02 mechanism analysis rows, kept in the reference zone (never manuscript or facts).

An analysis keeps a fixed identity and is never deleted. Each successful run writes its
chain links and five-part conclusions as immutable rows tagged with the run's attempt
number; the five conclusion parts are separate columns so an observation is never
merged with its interpretation.
"""

from typing import Any

from sqlalchemy import JSON, CheckConstraint, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from aiwebnovel.db.base import Base
from aiwebnovel.db.types import PrefixedUlidType
from aiwebnovel.project.identifiers import ProjectId


class ReferenceMechanismAnalysisRecord(Base):
    __tablename__ = "reference_mechanism_analyses"
    __table_args__ = (
        CheckConstraint("version > 0", name="ck_reference_mechanism_analyses_version"),
        Index("ix_reference_mechanism_analyses_project", "project_id"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[ProjectId] = mapped_column(
        PrefixedUlidType(ProjectId), ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    version: Mapped[int] = mapped_column(nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(40), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)


class ReferenceMechanismLinkRecord(Base):
    __tablename__ = "reference_mechanism_links"
    __table_args__ = (
        CheckConstraint("attempt > 0", name="ck_reference_mechanism_links_attempt"),
        CheckConstraint("ordinal > 0", name="ck_reference_mechanism_links_ordinal"),
        CheckConstraint("chapter_index > 0", name="ck_reference_mechanism_links_chapter"),
        UniqueConstraint(
            "analysis_id", "attempt", "chain_key", "ordinal", name="uq_reference_mechanism_links"
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    analysis_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("reference_mechanism_analyses.id", ondelete="RESTRICT"),
        nullable=False,
    )
    attempt: Mapped[int] = mapped_column(nullable=False)
    chain_key: Mapped[str] = mapped_column(String(16), nullable=False)
    ordinal: Mapped[int] = mapped_column(nullable=False)
    stage: Mapped[str] = mapped_column(String(10), nullable=False)
    scope_key: Mapped[str] = mapped_column(String(2), nullable=False)
    chapter_index: Mapped[int] = mapped_column(nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    evidence: Mapped[list[Any]] = mapped_column(JSON, nullable=False)


class ReferenceMechanismConclusionRecord(Base):
    __tablename__ = "reference_mechanism_conclusions"
    __table_args__ = (
        CheckConstraint("attempt > 0", name="ck_reference_mechanism_conclusions_attempt"),
        CheckConstraint("ordinal > 0", name="ck_reference_mechanism_conclusions_ordinal"),
        CheckConstraint(
            "length(text_observation) > 0 AND length(interpretive_hypothesis) > 0 "
            "AND length(alternative_explanation) > 0 AND length(counterexample) > 0 "
            "AND length(expected_reader_response) > 0",
            name="ck_reference_mechanism_conclusions_parts",
        ),
        UniqueConstraint(
            "analysis_id", "attempt", "ordinal", name="uq_reference_mechanism_conclusions"
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    analysis_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("reference_mechanism_analyses.id", ondelete="RESTRICT"),
        nullable=False,
    )
    attempt: Mapped[int] = mapped_column(nullable=False)
    ordinal: Mapped[int] = mapped_column(nullable=False)
    chain_key: Mapped[str | None] = mapped_column(String(16), nullable=True)
    scopes: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    text_observation: Mapped[str] = mapped_column(Text, nullable=False)
    interpretive_hypothesis: Mapped[str] = mapped_column(Text, nullable=False)
    alternative_explanation: Mapped[str] = mapped_column(Text, nullable=False)
    counterexample: Mapped[str] = mapped_column(Text, nullable=False)
    expected_reader_response: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    counter_evidence: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
