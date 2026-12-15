"""Permit variable-length rewrites, retaining the continuation and immutability guards."""

import sqlalchemy as sa
from alembic import op

revision = "0027_flexible_rewrites"
down_revision = "0026_add_timeline_proposals"
branch_labels = None
depends_on = None


def _rebuild(*, flexible: bool) -> None:
    connection = op.get_bind()
    sql = connection.exec_driver_sql
    if (
        not flexible
        and sql(
            "SELECT 1 FROM ai_workflow_candidates WHERE character_count NOT BETWEEN 200 AND 300 LIMIT 1"
        ).first()
    ):
        raise RuntimeError("Variable-length rewrites must be retained")
    # Recreate under the original name before re-inserting. Edits and edit receipts
    # reference this table by id, so a rename would redirect their foreign keys.
    if not connection.connection.driver_connection.in_transaction:
        sql("BEGIN IMMEDIATE")
    table = sa.Table("ai_workflow_candidates", sa.MetaData(), autoload_with=connection)
    size = next(c for c in table.constraints if c.name == "ck_ai_candidates_size")
    table.constraints.remove(size)
    bounds = "1 AND 3000" if flexible else "200 AND 300"
    table.append_constraint(
        sa.CheckConstraint(f"character_count BETWEEN {bounds}", name="ck_ai_candidates_size")
    )
    sql("PRAGMA defer_foreign_keys=ON")
    sql("CREATE TEMP TABLE p0_candidate_copy AS SELECT * FROM ai_workflow_candidates")
    op.drop_table("ai_workflow_candidates")
    table.create(connection)
    sql("INSERT INTO ai_workflow_candidates SELECT * FROM p0_candidate_copy")
    sql("DROP TABLE p0_candidate_copy")
    if any(
        sql(f"PRAGMA foreign_key_check({table_name})").first()
        for table_name in (
            "ai_workflow_candidates",
            "ai_candidate_edits",
            "ai_candidate_edit_adoptions",
        )
    ):
        raise RuntimeError("Inconsistent candidate references")
    immutable = ("id", "run_id", "chapter_id", "sequence", "text", "model", "character_count")
    changed = " OR ".join(f"NEW.{name} IS NOT OLD.{name}" for name in immutable)
    sql(
        "CREATE TRIGGER trg_ai_workflow_candidates_original_immutable "
        "BEFORE UPDATE ON ai_workflow_candidates "
        f"WHEN {changed} "
        "BEGIN SELECT RAISE(ABORT, 'Model candidates keep their original text'); END"
    )
    if flexible:
        sql(
            "CREATE TRIGGER trg_ai_workflow_candidates_continuation_size "
            "BEFORE INSERT ON ai_workflow_candidates "
            "WHEN NEW.character_count NOT BETWEEN 200 AND 300 AND NOT EXISTS "
            "(SELECT 1 FROM ai_workflow_runs WHERE id=NEW.run_id AND chapter_id=NEW.chapter_id "
            "AND json_extract(payload, '$.operation')='rewrite') "
            "BEGIN SELECT RAISE(ABORT, 'Continuation length must be 200 to 300'); END"
        )


def upgrade() -> None:
    _rebuild(flexible=True)


def downgrade() -> None:
    _rebuild(flexible=False)
