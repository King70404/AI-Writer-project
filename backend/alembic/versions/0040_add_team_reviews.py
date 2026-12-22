"""P2-04: three independent reviewer records (三岗独立审阅) and their usage operations.

A team review is one reviewer role's own record for one request: the frozen review target
(text, pieces, context, protected range), the role's own material selection, the model
snapshot, the local structure statistics (language role only, clues only), and after the
single request the strictly parsed opinions with their locations, or the failure and the
raw reply. It is an opinion record: it never writes manuscript text, facts or rules.

Rows are never deleted and their identity (id, project, chapter, kind) never changes.
The usage ledger gains ``character_review``, ``continuity_review`` and ``language_review``.
Integration A: chained after P2-03's ``0039_add_action_draft_usage``, so the rebuilt
operation constraint keeps ``action_draft`` both on upgrade and on downgrade.
"""

import sqlalchemy as sa
from alembic import op

revision = "0040_add_team_reviews"
down_revision = "0039_add_action_draft_usage"
branch_labels = None
depends_on = None

_BEFORE = (
    "'generation','reference_analysis','story_review','connection_check','method_trial',"
    "'plan_proposal','foreshadow_extraction','chapter_draft','semantic_index',"
    "'timeline_extraction','story_simulation','book_blueprint','story_closure',"
    "'action_draft'"
)
_NEW = ("character_review", "continuity_review", "language_review")


def _ledger_operations(operations: str) -> None:
    connection = op.get_bind()
    reservations = sa.Table("model_budget_reservations", sa.MetaData(), autoload_with=connection)
    reservation_triggers = list(
        connection.exec_driver_sql(
            "SELECT sql FROM sqlite_master WHERE type='trigger' AND tbl_name='model_budget_reservations'"
        ).scalars()
    )
    connection.exec_driver_sql(
        "CREATE TEMP TABLE team_review_reservations AS SELECT * FROM model_budget_reservations"
    )
    op.drop_table("model_budget_reservations")
    triggers = list(
        connection.exec_driver_sql(
            "SELECT sql FROM sqlite_master WHERE type='trigger' AND tbl_name='model_usage_attempts'"
        ).scalars()
    )
    with op.batch_alter_table("model_usage_attempts", recreate="always") as batch:
        batch.drop_constraint("ck_model_usage_operation", type_="check")
        batch.create_check_constraint("ck_model_usage_operation", f"operation IN ({operations})")
    for statement in triggers:
        op.execute(statement)
    reservations.create(connection)
    columns = ", ".join(column.name for column in reservations.columns)
    connection.exec_driver_sql(
        f"INSERT INTO model_budget_reservations ({columns}) "
        f"SELECT {columns} FROM team_review_reservations"
    )
    connection.exec_driver_sql("DROP TABLE team_review_reservations")
    for statement in reservation_triggers:
        op.execute(statement)


def upgrade() -> None:
    _ledger_operations(_BEFORE + "," + ",".join(f"'{item}'" for item in _NEW))
    op.create_table(
        "team_reviews",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "project_id",
            sa.String(30),
            sa.ForeignKey("projects.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "chapter_id",
            sa.String(30),
            sa.ForeignKey("chapters.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('character_causality','continuity','language_narrative')",
            name="ck_team_review_kind",
        ),
        sa.CheckConstraint("version > 0", name="ck_team_review_version"),
    )
    op.create_index("ix_team_review_chapter", "team_reviews", ["chapter_id", "kind"])
    op.execute(
        "CREATE TRIGGER trg_team_reviews_no_delete BEFORE DELETE ON team_reviews "
        "BEGIN SELECT RAISE(ABORT, 'team_reviews rows are retained'); END"
    )
    changed = " OR ".join(
        f"NEW.{column} IS NOT OLD.{column}" for column in ("id", "project_id", "chapter_id", "kind")
    )
    op.execute(
        "CREATE TRIGGER trg_team_reviews_fixed_identity BEFORE UPDATE ON team_reviews "
        f"WHEN {changed} "
        "BEGIN SELECT RAISE(ABORT, 'team_reviews identity is immutable'); END"
    )


def downgrade() -> None:
    connection = op.get_bind()
    if connection.exec_driver_sql("SELECT 1 FROM team_reviews LIMIT 1").first():
        raise RuntimeError("Team reviews must be retained")
    names = ",".join(f"'{item}'" for item in _NEW)
    if connection.exec_driver_sql(
        f"SELECT 1 FROM model_usage_attempts WHERE operation IN ({names}) LIMIT 1"
    ).first():
        raise RuntimeError("Team review usage records must be retained")
    op.execute("DROP TRIGGER trg_team_reviews_no_delete")
    op.execute("DROP TRIGGER trg_team_reviews_fixed_identity")
    op.drop_index("ix_team_review_chapter", table_name="team_reviews")
    op.drop_table("team_reviews")
    _ledger_operations(_BEFORE)
