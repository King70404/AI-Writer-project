"""P1-05: persist character action simulations; meter their send as ``story_simulation``.

A simulation is a candidate record (frozen per-character request, model options and the
author's working decisions). It never holds story facts: adopting an option writes only
into the chosen scene's goal through the existing chapter plan revisions.
"""

import sqlalchemy as sa
from alembic import op

revision = "0033_add_story_simulations"
down_revision = "0032_add_story_entities"
branch_labels = None
depends_on = None

_BEFORE = (
    "'generation','reference_analysis','story_review','connection_check','method_trial',"
    "'plan_proposal','foreshadow_extraction','chapter_draft','semantic_index',"
    "'timeline_extraction'"
)


def _ledger_operations(operations: str) -> None:
    connection = op.get_bind()
    reservations = sa.Table("model_budget_reservations", sa.MetaData(), autoload_with=connection)
    reservation_triggers = list(
        connection.exec_driver_sql(
            "SELECT sql FROM sqlite_master WHERE type='trigger' AND tbl_name='model_budget_reservations'"
        ).scalars()
    )
    connection.exec_driver_sql(
        "CREATE TEMP TABLE simulation_reservations AS SELECT * FROM model_budget_reservations"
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
        f"INSERT INTO model_budget_reservations ({columns}) SELECT {columns} FROM simulation_reservations"
    )
    connection.exec_driver_sql("DROP TABLE simulation_reservations")
    for statement in reservation_triggers:
        op.execute(statement)


def upgrade() -> None:
    _ledger_operations(_BEFORE + ",'story_simulation'")
    op.create_table(
        "story_simulations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "project_id",
            sa.String(30),
            sa.ForeignKey("projects.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("chapter_id", sa.String(60), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_story_simulation_version"),
    )
    op.create_index(
        "ix_story_simulation_project", "story_simulations", ["project_id", "chapter_id"]
    )


def downgrade() -> None:
    connection = op.get_bind()
    if connection.exec_driver_sql(
        "SELECT 1 FROM model_usage_attempts WHERE operation='story_simulation' LIMIT 1"
    ).first():
        raise RuntimeError("Story simulation usage records must be retained")
    if connection.exec_driver_sql("SELECT 1 FROM story_simulations LIMIT 1").first():
        raise RuntimeError("Story simulation records must be retained")
    op.drop_index("ix_story_simulation_project", table_name="story_simulations")
    op.drop_table("story_simulations")
    _ledger_operations(_BEFORE)
