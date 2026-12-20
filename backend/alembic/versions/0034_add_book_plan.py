"""P1-06: supporting character agendas, whole-book blueprint candidates, ``book_blueprint``.

Plan stages, ending options and thread dispositions extend the existing goal and thread
revisions inside ``story_control_revisions`` JSON payloads; earlier goals and threads read
back without them ("unspecified line, no stages, no recorded turns"). Supporting character
agendas are a new append-only revision table. A whole-book blueprint is a candidate record
(frozen request, model cards and the author's adoption receipts) and never holds story facts.
"""

import sqlalchemy as sa
from alembic import op

revision = "0034_add_book_plan"
down_revision = "0033_add_story_simulations"
branch_labels = None
depends_on = None

_BEFORE = (
    "'generation','reference_analysis','story_review','connection_check','method_trial',"
    "'plan_proposal','foreshadow_extraction','chapter_draft','semantic_index',"
    "'timeline_extraction','story_simulation'"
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
        "CREATE TEMP TABLE blueprint_reservations AS SELECT * FROM model_budget_reservations"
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
        f"INSERT INTO model_budget_reservations ({columns}) SELECT {columns} FROM blueprint_reservations"
    )
    connection.exec_driver_sql("DROP TABLE blueprint_reservations")
    for statement in reservation_triggers:
        op.execute(statement)


def upgrade() -> None:
    _ledger_operations(_BEFORE + ",'book_blueprint'")
    op.create_table(
        "story_agenda_revisions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("agenda_id", sa.String(60), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "project_id",
            sa.String(30),
            sa.ForeignKey("projects.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("agenda_id", "version", name="uq_story_agenda_version"),
        sa.CheckConstraint("version > 0", name="ck_story_agenda_version"),
    )
    op.create_index(
        "ix_story_agenda_project",
        "story_agenda_revisions",
        ["project_id", "agenda_id", "version"],
    )
    for operation in ("update", "delete"):
        op.execute(
            f"CREATE TRIGGER trg_story_agenda_revisions_no_{operation} "
            f"BEFORE {operation.upper()} ON story_agenda_revisions "
            "BEGIN SELECT RAISE(ABORT, 'Story agenda revisions are immutable'); END"
        )
    op.create_table(
        "book_blueprints",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "project_id",
            sa.String(30),
            sa.ForeignKey("projects.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_book_blueprint_version"),
    )
    op.create_index("ix_book_blueprint_project", "book_blueprints", ["project_id"])


def downgrade() -> None:
    connection = op.get_bind()
    if connection.exec_driver_sql(
        "SELECT 1 FROM model_usage_attempts WHERE operation='book_blueprint' LIMIT 1"
    ).first():
        raise RuntimeError("Book blueprint usage records must be retained")
    for table in ("book_blueprints", "story_agenda_revisions"):
        if connection.exec_driver_sql(f"SELECT 1 FROM {table} LIMIT 1").first():
            raise RuntimeError("Book plan records must be retained")
    # Goals and threads saved by P1-06 carry fields earlier code refuses to read.
    if connection.exec_driver_sql(
        "SELECT 1 FROM story_control_revisions WHERE "
        "json_extract(payload, '$.line') IS NOT NULL "
        "OR json_extract(payload, '$.dispositions') IS NOT NULL LIMIT 1"
    ).first():
        raise RuntimeError("Goals and plot threads saved with P1-06 fields must be retained")
    op.drop_index("ix_book_blueprint_project", table_name="book_blueprints")
    op.drop_table("book_blueprints")
    for operation in ("update", "delete"):
        op.execute(f"DROP TRIGGER trg_story_agenda_revisions_no_{operation}")
    op.drop_index("ix_story_agenda_project", table_name="story_agenda_revisions")
    op.drop_table("story_agenda_revisions")
    _ledger_operations(_BEFORE)
