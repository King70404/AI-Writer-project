"""P1-07: chapter closure candidates, layered summaries, impact decisions, ``story_closure``.

A closure is a candidate record (frozen selected text or child summaries, model cards and
the author's adoption receipts); it never holds story facts itself. Summary revisions keep
each adopted summary's coverage and source and are append-only, as are the author's impact
review decisions (keep / add setup / local rewrite). No manuscript text is written here.
"""

import sqlalchemy as sa
from alembic import op

revision = "0035_add_closure_review"
down_revision = "0034_add_book_plan"
branch_labels = None
depends_on = None

_BEFORE = (
    "'generation','reference_analysis','story_review','connection_check','method_trial',"
    "'plan_proposal','foreshadow_extraction','chapter_draft','semantic_index',"
    "'timeline_extraction','story_simulation','book_blueprint'"
)
_IMMUTABLE = ("story_summary_revisions", "story_impact_reviews")


def _ledger_operations(operations: str) -> None:
    connection = op.get_bind()
    reservations = sa.Table("model_budget_reservations", sa.MetaData(), autoload_with=connection)
    reservation_triggers = list(
        connection.exec_driver_sql(
            "SELECT sql FROM sqlite_master WHERE type='trigger' AND tbl_name='model_budget_reservations'"
        ).scalars()
    )
    connection.exec_driver_sql(
        "CREATE TEMP TABLE closure_reservations AS SELECT * FROM model_budget_reservations"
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
        f"INSERT INTO model_budget_reservations ({columns}) SELECT {columns} FROM closure_reservations"
    )
    connection.exec_driver_sql("DROP TABLE closure_reservations")
    for statement in reservation_triggers:
        op.execute(statement)


def _project_column() -> sa.Column:
    return sa.Column(
        "project_id",
        sa.String(30),
        sa.ForeignKey("projects.id", ondelete="RESTRICT"),
        nullable=False,
    )


def upgrade() -> None:
    _ledger_operations(_BEFORE + ",'story_closure'")
    op.create_table(
        "story_closures",
        sa.Column("id", sa.String(36), primary_key=True),
        _project_column(),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_story_closure_version"),
    )
    op.create_index("ix_story_closure_project", "story_closures", ["project_id"])
    op.create_table(
        "story_summary_revisions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("summary_id", sa.String(60), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        _project_column(),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("summary_id", "version", name="uq_story_summary_version"),
        sa.CheckConstraint("version > 0", name="ck_story_summary_version"),
    )
    op.create_index(
        "ix_story_summary_project",
        "story_summary_revisions",
        ["project_id", "summary_id", "version"],
    )
    op.create_table(
        "story_impact_reviews",
        sa.Column("id", sa.String(36), primary_key=True),
        _project_column(),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_story_impact_review_project", "story_impact_reviews", ["project_id"])
    for table in _IMMUTABLE:
        for operation in ("update", "delete"):
            op.execute(
                f"CREATE TRIGGER trg_{table}_no_{operation} "
                f"BEFORE {operation.upper()} ON {table} "
                f"BEGIN SELECT RAISE(ABORT, '{table} rows are immutable'); END"
            )


def downgrade() -> None:
    connection = op.get_bind()
    if connection.exec_driver_sql(
        "SELECT 1 FROM model_usage_attempts WHERE operation='story_closure' LIMIT 1"
    ).first():
        raise RuntimeError("Story closure usage records must be retained")
    for table in ("story_closures", *_IMMUTABLE):
        if connection.exec_driver_sql(f"SELECT 1 FROM {table} LIMIT 1").first():
            raise RuntimeError("Closure, summary and impact review records must be retained")
    for table in _IMMUTABLE:
        for operation in ("update", "delete"):
            op.execute(f"DROP TRIGGER trg_{table}_no_{operation}")
    op.drop_index("ix_story_impact_review_project", table_name="story_impact_reviews")
    op.drop_table("story_impact_reviews")
    op.drop_index("ix_story_summary_project", table_name="story_summary_revisions")
    op.drop_table("story_summary_revisions")
    op.drop_index("ix_story_closure_project", table_name="story_closures")
    op.drop_table("story_closures")
    _ledger_operations(_BEFORE)
