"""P2-06: targeted revision rounds (定向返修、返修复核、总编再裁决).

All three roles reuse the P2-04 ``team_reviews`` record table (no new table, no new
trigger): the kind constraint gains ``revision``, ``revision_recheck`` and
``revision_rerule``, and the usage ledger gains the same three operations. Revised
versions are ordinary append-only review targets (kind ``revision``, no constraint).
The table's two triggers are recreated after the rebuild, as in 0041. A downgrade is
refused while any such record, usage or revision target exists.
"""

import sqlalchemy as sa
from alembic import op

revision = "0042_add_revision_rounds"
down_revision = "0041_add_chief_editor"
branch_labels = None
depends_on = None

_BEFORE = (
    "'generation','reference_analysis','story_review','connection_check','method_trial',"
    "'plan_proposal','foreshadow_extraction','chapter_draft','semantic_index',"
    "'timeline_extraction','story_simulation','book_blueprint','story_closure',"
    "'action_draft','character_review','continuity_review','language_review',"
    "'chief_editor_review','chapter_review','volume_review'"
)
_NEW = ("revision", "revision_recheck", "revision_rerule")
_KINDS_BEFORE = (
    "'character_causality','continuity','language_narrative',"
    "'chief_editor','chapter_review','volume_review'"
)
_NEW_KINDS = _NEW


def _ledger_operations(operations: str) -> None:
    connection = op.get_bind()
    reservations = sa.Table("model_budget_reservations", sa.MetaData(), autoload_with=connection)
    reservation_triggers = list(
        connection.exec_driver_sql(
            "SELECT sql FROM sqlite_master WHERE type='trigger' AND tbl_name='model_budget_reservations'"
        ).scalars()
    )
    connection.exec_driver_sql(
        "CREATE TEMP TABLE revision_round_reservations AS SELECT * FROM model_budget_reservations"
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
        f"SELECT {columns} FROM revision_round_reservations"
    )
    connection.exec_driver_sql("DROP TABLE revision_round_reservations")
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
        raise RuntimeError("Revision, recheck and re-ruling records must be retained")
    names = ",".join(f"'{item}'" for item in _NEW)
    if connection.exec_driver_sql(
        f"SELECT 1 FROM model_usage_attempts WHERE operation IN ({names}) LIMIT 1"
    ).first():
        raise RuntimeError("Revision round usage must be retained")
    if connection.exec_driver_sql(
        "SELECT 1 FROM review_targets WHERE kind = 'revision' LIMIT 1"
    ).first():
        raise RuntimeError("Revised versions must be retained")
    _review_kinds(_KINDS_BEFORE)
    _ledger_operations(_BEFORE)
