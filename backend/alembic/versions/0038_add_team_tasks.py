"""P2-02: team tasks (团队任务) and their per-role attempts.

A team task records the chosen mode, its roles with dependencies and frozen model snapshots
(service and model), the optional cost cap, and the reviewed target. Each role attempt
records one author permission for one request: the estimate seen, the reservation, the
handler's own record (e.g. the consistency review) and the outcome. Neither table holds
manuscript text, facts or usage amounts: spending is read from the usage ledger.

Rows are never deleted (triggers refuse deletes); task and attempt identities never change
(triggers refuse changes to them). Status changes go through versioned writes.
"""

import sqlalchemy as sa
from alembic import op

revision = "0038_add_team_tasks"
down_revision = "0037_add_review_targets"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "team_tasks",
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
        sa.Column("mode", sa.String(20), nullable=False),
        sa.Column("status", sa.String(15), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(100), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.CheckConstraint(
            "mode IN ('quick_draft','single_check','full_team')", name="ck_team_task_mode"
        ),
        sa.CheckConstraint("status IN ('active','paused','cancelled')", name="ck_team_task_status"),
        sa.UniqueConstraint("chapter_id", "idempotency_key", name="uq_team_task_key"),
    )
    op.create_index("ix_team_task_chapter", "team_tasks", ["chapter_id", "created_at"])
    op.create_table(
        "team_role_attempts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "task_id",
            sa.String(36),
            sa.ForeignKey("team_tasks.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("role_key", sa.String(30), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("send_key", sa.String(100), nullable=True),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.CheckConstraint(
            "status IN ('prepared','running','completed','failed','timeout','interrupted',"
            "'budget_refused','cancelled','discarded','reused')",
            name="ck_team_role_attempt_status",
        ),
        sa.UniqueConstraint("task_id", "role_key", "sequence", name="uq_team_role_attempt_seq"),
        sa.UniqueConstraint("task_id", "send_key", name="uq_team_role_attempt_send_key"),
    )
    op.create_index("ix_team_role_attempt_task", "team_role_attempts", ["task_id", "role_key"])
    for table, columns in (
        ("team_tasks", ("id", "project_id", "chapter_id", "mode", "idempotency_key")),
        ("team_role_attempts", ("id", "task_id", "role_key", "sequence")),
    ):
        op.execute(
            f"CREATE TRIGGER trg_{table}_no_delete BEFORE DELETE ON {table} "
            f"BEGIN SELECT RAISE(ABORT, '{table} rows are retained'); END"
        )
        changed = " OR ".join(f"NEW.{column} IS NOT OLD.{column}" for column in columns)
        op.execute(
            f"CREATE TRIGGER trg_{table}_fixed_identity BEFORE UPDATE ON {table} "
            f"WHEN {changed} "
            f"BEGIN SELECT RAISE(ABORT, '{table} identity is immutable'); END"
        )


def downgrade() -> None:
    connection = op.get_bind()
    if connection.exec_driver_sql("SELECT 1 FROM team_tasks LIMIT 1").first():
        raise RuntimeError("Team tasks must be retained")
    for table in ("team_role_attempts", "team_tasks"):
        op.execute(f"DROP TRIGGER trg_{table}_no_delete")
        op.execute(f"DROP TRIGGER trg_{table}_fixed_identity")
    op.drop_index("ix_team_role_attempt_task", table_name="team_role_attempts")
    op.drop_table("team_role_attempts")
    op.drop_index("ix_team_task_chapter", table_name="team_tasks")
    op.drop_table("team_tasks")
