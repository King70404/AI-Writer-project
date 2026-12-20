"""P1-04: append-only retrieval terms (names and aliases of characters, objects and places).

Material pins and exclusions for one chapter extend the existing recall policy inside
``story_control_revisions`` JSON payloads, and the frozen selection manifest lives inside the
existing request payloads; neither needs a schema change. Policies and requests saved earlier
read back without them ("unknown").
"""

import sqlalchemy as sa
from alembic import op

revision = "0032_add_story_entities"
down_revision = "0030_add_character_traits"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "story_entity_revisions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("entity_id", sa.String(60), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "project_id",
            sa.String(30),
            sa.ForeignKey("projects.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("entity_id", "version", name="uq_story_entity_version"),
        sa.CheckConstraint("version > 0", name="ck_story_entity_version"),
    )
    op.create_index(
        "ix_story_entity_project",
        "story_entity_revisions",
        ["project_id", "entity_id", "version"],
    )
    for operation in ("update", "delete"):
        op.execute(
            f"CREATE TRIGGER trg_story_entity_revisions_no_{operation} "
            f"BEFORE {operation.upper()} ON story_entity_revisions "
            "BEGIN SELECT RAISE(ABORT, 'Story entity revisions are immutable'); END"
        )


def downgrade() -> None:
    connection = op.get_bind()
    if connection.exec_driver_sql("SELECT 1 FROM story_entity_revisions LIMIT 1").first():
        raise RuntimeError("Story entity records must be retained")
    for operation in ("update", "delete"):
        op.execute(f"DROP TRIGGER trg_story_entity_revisions_no_{operation}")
    op.drop_index("ix_story_entity_project", table_name="story_entity_revisions")
    op.drop_table("story_entity_revisions")
