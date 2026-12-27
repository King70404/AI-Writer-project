"""P2-05: chief editor rulings and chapter/volume reviews (总编裁决、章卷评审).

Both reuse the P2-04 ``team_reviews`` record table (no new table, no new trigger): the
kind constraint gains ``chief_editor``, ``chapter_review`` and ``volume_review``, and the
usage ledger gains ``chief_editor_review``, ``chapter_review`` and ``volume_review``. The
table's two triggers (retained rows, fixed identity) are recreated after the rebuild.
A downgrade is refused while any such record or usage exists.
"""

import sqlalchemy as sa
from alembic import op

revision = "0041_add_chief_editor"
down_revision = "0040_add_team_reviews"
branch_labels = None
depends_on = None

_BEFORE = (
    "'generation','reference_analysis','story_review','connection_check','method_trial',"
    "'plan_proposal','foreshadow_extraction','chapter_draft','semantic_index',"
    "'timeline_extraction','story_simulation','book_blueprint','story_closure',"
    "'action_draft','character_review','continuity_review','language_review'"
)
_NEW = ("chief_editor_review", "chapter_review", "volume_review")
_KINDS_BEFORE = "'character_causality','continuity','language_narrative'"
_NEW_KINDS = ("chief_editor", "chapter_review", "volume_review")


def _ledger_operations(operations: str) -> None:
    connection = op.get_bind()
    reservations = sa.Table("model_budget_reservations", sa.MetaData(), autoload_with=connection)
    reservation_triggers = list(
        connection.exec_driver_sql(
            "SELECT sql FROM sqlite_master WHERE type='trigger' AND tbl_name='model_budget_reservations'"
        ).scalars()
    )
    connection.exec_driver_sql(
        "CREATE TEMP TABLE chief_editor_reservations AS SELECT * FROM model_budget_reservations"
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
        f"SELECT {columns} FROM chief_editor_reservations"
    )
    connection.exec_driver_sql("DROP TABLE chief_editor_reservations")
    for statement in reservation_triggers:
        op.execute(statement)


def _review_kinds(kinds: str) -> None:
    connection = op.get_bind()
    triggers = list(
        connection.exec_driver_sql(
            "SELECT sql FROM sqlite_master WHERE type='trigger' AND tbl_name='team_reviews'"
        ).scalars()
    )
    for name in ("trg_team_reviews_no_delete", "trg_team_reviews_fixed_identity"):
        op.execute(f"DROP TRIGGER IF EXISTS {name}")
    with op.batch_alter_table("team_reviews", recreate="always") as batch:
        batch.drop_constraint("ck_team_review_kind", type_="check")
        batch.create_check_constraint("ck_team_review_kind", f"kind IN ({kinds})")
    for statement in triggers:
        op.execute(statement)


def upgrade() -> None:
    _ledger_operations(_BEFORE + "," + ",".join(f"'{item}'" for item in _NEW))
    _review_kinds(_KINDS_BEFORE + "," + ",".join(f"'{item}'" for item in _NEW_KINDS))


def downgrade() -> None:
    connection = op.get_bind()
    kinds = ",".join(f"'{item}'" for item in _NEW_KINDS)
    if connection.exec_driver_sql(
        f"SELECT 1 FROM team_reviews WHERE kind IN ({kinds}) LIMIT 1"
    ).first():
        raise RuntimeError("Chief editor and chapter/volume review records must be retained")
    names = ",".join(f"'{item}'" for item in _NEW)
    if connection.exec_driver_sql(
        f"SELECT 1 FROM model_usage_attempts WHERE operation IN ({names}) LIMIT 1"
    ).first():
        raise RuntimeError("Chief editor and chapter/volume review usage must be retained")
    _review_kinds(_KINDS_BEFORE)
    _ledger_operations(_BEFORE)
