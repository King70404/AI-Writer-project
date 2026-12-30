"""P3-02: longform mechanism analysis over the reference library (分析长篇的写作机制).

Three tables, in the reference zone and apart from manuscript, facts and rules:

* ``reference_mechanism_analyses``: one question over chapter ranges of one or more
  reference works (chain / compare works / compare worked-vs-failed parts), its
  selection, run attempts and model snapshot (fixed identity, never deleted);
* ``reference_mechanism_links``: one immutable row per chain link (stage, chapter,
  located evidence) of a successful run;
* ``reference_mechanism_conclusions``: one immutable row per conclusion with the five
  parts (text observation, interpretive hypothesis, alternative explanation,
  counterexample, expected reader response) in separate columns, plus evidence.

Requests reuse the existing ``reference_analysis`` usage operation, so the usage ledger
is unchanged. A downgrade is refused while any mechanism analysis exists.
"""

import sqlalchemy as sa
from alembic import op

revision = "0044_add_reference_mechanics"
down_revision = "0043_add_reference_library"
branch_labels = None
depends_on = None

_TABLES = (
    "reference_mechanism_conclusions",
    "reference_mechanism_links",
    "reference_mechanism_analyses",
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


def _analysis() -> sa.Column:
    return sa.Column(
        "analysis_id",
        sa.String(36),
        sa.ForeignKey("reference_mechanism_analyses.id", ondelete="RESTRICT"),
        nullable=False,
    )


def upgrade() -> None:
    op.create_table(
        "reference_mechanism_analyses",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "project_id",
            sa.String(30),
            sa.ForeignKey("projects.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_reference_mechanism_analyses_version"),
    )
    op.create_index(
        "ix_reference_mechanism_analyses_project", "reference_mechanism_analyses", ["project_id"]
    )
    op.create_table(
        "reference_mechanism_links",
        sa.Column("id", sa.String(36), primary_key=True),
        _analysis(),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("chain_key", sa.String(16), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("stage", sa.String(10), nullable=False),
        sa.Column("scope_key", sa.String(2), nullable=False),
        sa.Column("chapter_index", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.CheckConstraint("attempt > 0", name="ck_reference_mechanism_links_attempt"),
        sa.CheckConstraint("ordinal > 0", name="ck_reference_mechanism_links_ordinal"),
        sa.CheckConstraint("chapter_index > 0", name="ck_reference_mechanism_links_chapter"),
        sa.UniqueConstraint(
            "analysis_id", "attempt", "chain_key", "ordinal", name="uq_reference_mechanism_links"
        ),
    )
    op.create_table(
        "reference_mechanism_conclusions",
        sa.Column("id", sa.String(36), primary_key=True),
        _analysis(),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("chain_key", sa.String(16), nullable=True),
        sa.Column("scopes", sa.JSON(), nullable=False),
        sa.Column("text_observation", sa.Text(), nullable=False),
        sa.Column("interpretive_hypothesis", sa.Text(), nullable=False),
        sa.Column("alternative_explanation", sa.Text(), nullable=False),
        sa.Column("counterexample", sa.Text(), nullable=False),
        sa.Column("expected_reader_response", sa.Text(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("counter_evidence", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.CheckConstraint("attempt > 0", name="ck_reference_mechanism_conclusions_attempt"),
        sa.CheckConstraint("ordinal > 0", name="ck_reference_mechanism_conclusions_ordinal"),
        sa.CheckConstraint(
            "length(text_observation) > 0 AND length(interpretive_hypothesis) > 0 "
            "AND length(alternative_explanation) > 0 AND length(counterexample) > 0 "
            "AND length(expected_reader_response) > 0",
            name="ck_reference_mechanism_conclusions_parts",
        ),
        sa.UniqueConstraint(
            "analysis_id", "attempt", "ordinal", name="uq_reference_mechanism_conclusions"
        ),
    )
    _no_delete("reference_mechanism_analyses")
    op.execute(
        "CREATE TRIGGER trg_reference_mechanism_analyses_fixed_identity "
        "BEFORE UPDATE ON reference_mechanism_analyses "
        "WHEN NEW.id IS NOT OLD.id OR NEW.project_id IS NOT OLD.project_id "
        "BEGIN SELECT RAISE(ABORT, 'reference_mechanism_analyses identity is immutable'); END"
    )
    _no_delete("reference_mechanism_links")
    _no_update("reference_mechanism_links")
    _no_delete("reference_mechanism_conclusions")
    _no_update("reference_mechanism_conclusions")


def downgrade() -> None:
    connection = op.get_bind()
    if connection.exec_driver_sql("SELECT 1 FROM reference_mechanism_analyses LIMIT 1").first():
        raise RuntimeError("Mechanism analyses must be retained")
    for table in _TABLES:
        for suffix in ("no_delete", "no_update", "fixed_identity"):
            op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_{suffix}")
    op.drop_index(
        "ix_reference_mechanism_analyses_project", table_name="reference_mechanism_analyses"
    )
    for table in _TABLES:
        op.drop_table(table)
