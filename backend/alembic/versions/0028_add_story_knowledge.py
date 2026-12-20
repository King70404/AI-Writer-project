"""P1-01: append-only knowledge/belief records (propositions and stances) beside story control.

Event story-time extensions (simultaneity, scene step, viewpoint, branch) live in the
existing ``story_control_revisions`` JSON payloads and need no schema change; old events
simply read back without them ("unknown").
"""

import sqlalchemy as sa
from alembic import op

revision = "0028_add_story_knowledge"
down_revision = "0027_flexible_rewrites"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "story_knowledge_revisions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("entity_id", sa.String(60), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "project_id",
            sa.String(30),
            sa.ForeignKey("projects.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("kind", "entity_id", "version", name="uq_story_knowledge_version"),
        sa.CheckConstraint("version > 0", name="ck_story_knowledge_version"),
        sa.CheckConstraint("kind IN ('proposition','stance')", name="ck_story_knowledge_kind"),
    )
    op.create_index(
        "ix_story_knowledge_project",
        "story_knowledge_revisions",
        ["project_id", "kind", "entity_id", "version"],
    )
    for operation in ("update", "delete"):
        op.execute(
            f"CREATE TRIGGER trg_story_knowledge_revisions_no_{operation} "
            f"BEFORE {operation.upper()} ON story_knowledge_revisions "
            "BEGIN SELECT RAISE(ABORT, 'Story knowledge revisions are immutable'); END"
        )


def downgrade() -> None:
    connection = op.get_bind()
    if connection.exec_driver_sql("SELECT 1 FROM story_knowledge_revisions LIMIT 1").first():
        raise RuntimeError("Story knowledge records must be retained")
    for operation in ("update", "delete"):
        op.execute(f"DROP TRIGGER trg_story_knowledge_revisions_no_{operation}")
    op.drop_index("ix_story_knowledge_project", table_name="story_knowledge_revisions")
    op.drop_table("story_knowledge_revisions")
