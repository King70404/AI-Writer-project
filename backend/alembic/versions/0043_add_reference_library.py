"""P3-01: whole-book reference library (独立范文区，从短摘录扩展到全书).

Five tables, kept apart from manuscript, facts and rules:

* ``reference_works``: one reference work per row with the author's rights declaration,
  protected terms and material version list (fixed identity, never deleted);
* ``reference_material_chunks``: the imported text of each material version, in chunks
  (immutable);
* ``reference_segments``: each version split into located segments (volume, chapter,
  scene, paragraph and sentence offsets) with a content hash (immutable);
* ``reference_studies``: one question-scoped study with its selection and per-segment
  state (fixed identity, never deleted);
* ``reference_findings``: one immutable row per segment analysis attempt.

Segment requests reuse the existing ``reference_analysis`` usage operation, so the
usage ledger is unchanged. A downgrade is refused while any reference work exists.
"""

import sqlalchemy as sa
from alembic import op

revision = "0043_add_reference_library"
down_revision = "0042_add_revision_rounds"
branch_labels = None
depends_on = None

_TABLES = (
    "reference_findings",
    "reference_studies",
    "reference_segments",
    "reference_material_chunks",
    "reference_works",
)


def _no_delete(table: str) -> None:
    op.execute(
        f"CREATE TRIGGER trg_{table}_no_delete BEFORE DELETE ON {table} "
        f"BEGIN SELECT RAISE(ABORT, '{table} rows are retained'); END"
    )


def _no_update(table: str) -> None:
    op.execute(
        f"CREATE TRIGGER trg_{table}_no_update BEFORE UPDATE ON {table} "
        f"BEGIN SELECT RAISE(ABORT, '{table} rows are immutable'); END"
    )


def _fixed_identity(table: str, columns: tuple[str, ...]) -> None:
    changed = " OR ".join(f"NEW.{column} IS NOT OLD.{column}" for column in columns)
    op.execute(
        f"CREATE TRIGGER trg_{table}_fixed_identity BEFORE UPDATE ON {table} "
        f"WHEN {changed} "
        f"BEGIN SELECT RAISE(ABORT, '{table} identity is immutable'); END"
    )


def _project() -> sa.ForeignKey:
    return sa.ForeignKey("projects.id", ondelete="RESTRICT")


def upgrade() -> None:
    op.create_table(
        "reference_works",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(30), _project(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_reference_works_version"),
    )
    op.create_index("ix_reference_works_project", "reference_works", ["project_id"])
    work = "reference_works.id"
    op.create_table(
        "reference_material_chunks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "work_id", sa.String(36), sa.ForeignKey(work, ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("material_number", sa.Integer(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.CheckConstraint("material_number > 0", name="ck_reference_chunks_material"),
        sa.CheckConstraint("ordinal > 0", name="ck_reference_chunks_ordinal"),
        sa.UniqueConstraint("work_id", "material_number", "ordinal", name="uq_reference_chunks"),
    )
    op.create_table(
        "reference_segments",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "work_id", sa.String(36), sa.ForeignKey(work, ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("material_number", sa.Integer(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.CheckConstraint("material_number > 0", name="ck_reference_segments_material"),
        sa.CheckConstraint("ordinal > 0", name="ck_reference_segments_ordinal"),
        sa.UniqueConstraint("work_id", "material_number", "ordinal", name="uq_reference_segments"),
    )
    op.create_index("ix_reference_segments_hash", "reference_segments", ["work_id", "content_hash"])
    op.create_table(
        "reference_studies",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(30), _project(), nullable=False),
        sa.Column(
            "work_id", sa.String(36), sa.ForeignKey(work, ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_reference_studies_version"),
    )
    op.create_index("ix_reference_studies_work", "reference_studies", ["work_id"])
    op.create_table(
        "reference_findings",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "study_id",
            sa.String(36),
            sa.ForeignKey("reference_studies.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.CheckConstraint("status IN ('done','failed')", name="ck_reference_findings_status"),
        sa.CheckConstraint("attempt > 0", name="ck_reference_findings_attempt"),
        sa.UniqueConstraint("study_id", "content_hash", "attempt", name="uq_reference_findings"),
    )
    _no_delete("reference_works")
    _fixed_identity("reference_works", ("id", "project_id"))
    _no_delete("reference_material_chunks")
    _no_update("reference_material_chunks")
    _no_delete("reference_segments")
    _no_update("reference_segments")
    _no_delete("reference_studies")
    _fixed_identity("reference_studies", ("id", "project_id", "work_id"))
    _no_delete("reference_findings")
    _no_update("reference_findings")


def downgrade() -> None:
    connection = op.get_bind()
    if connection.exec_driver_sql("SELECT 1 FROM reference_works LIMIT 1").first():
        raise RuntimeError("Reference works must be retained")
    for table in _TABLES:
        for suffix in ("no_delete", "no_update", "fixed_identity"):
            op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_{suffix}")
    op.drop_index("ix_reference_studies_work", table_name="reference_studies")
    op.drop_index("ix_reference_segments_hash", table_name="reference_segments")
    op.drop_index("ix_reference_works_project", table_name="reference_works")
    for table in _TABLES:
        op.drop_table(table)
