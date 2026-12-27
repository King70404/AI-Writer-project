"""P2-03: the ``action_draft`` usage operation for the drafter writing by action.

Action-mode chapter drafts (one full action unit or a whole chapter per request) and the
team drafter role are metered under their own operation, so the ledger never mixes them
with the 200-300 character ``chapter_draft`` segments. Drafts themselves stay in the
existing ``chapter_drafts`` payload; no table, column or trigger is added.
"""

import sqlalchemy as sa
from alembic import op

revision = "0039_add_action_draft_usage"
down_revision = "0038_add_team_tasks"
branch_labels = None
depends_on = None

_BEFORE = (
    "'generation','reference_analysis','story_review','connection_check','method_trial',"
    "'plan_proposal','foreshadow_extraction','chapter_draft','semantic_index',"
    "'timeline_extraction','story_simulation','book_blueprint','story_closure'"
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
        "CREATE TEMP TABLE action_draft_reservations AS SELECT * FROM model_budget_reservations"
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
        f"SELECT {columns} FROM action_draft_reservations"
    )
    connection.exec_driver_sql("DROP TABLE action_draft_reservations")
    for statement in reservation_triggers:
        op.execute(statement)


def upgrade() -> None:
    _ledger_operations(_BEFORE + ",'action_draft'")


def downgrade() -> None:
    connection = op.get_bind()
    if connection.exec_driver_sql(
        "SELECT 1 FROM model_usage_attempts WHERE operation='action_draft' LIMIT 1"
    ).first():
        raise RuntimeError("Action draft usage records must be retained")
    _ledger_operations(_BEFORE)
