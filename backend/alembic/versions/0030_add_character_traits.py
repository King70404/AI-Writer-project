"""P1-02: append-only character inner-traits revisions.

Situation items (one-way relations, status, promises, injuries, ability costs, location,
possessions and loans, resources, recent choices, stances) extend the existing character
state intervals inside ``story_control_revisions`` JSON payloads and need no schema change;
states saved earlier read back without the new fields ("unknown").
"""

import sqlalchemy as sa
from alembic import op

revision = "0030_add_character_traits"
down_revision = "0029_add_scene_goal_progress_basis"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "character_trait_revisions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("character_id", sa.String(60), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "project_id",
            sa.String(30),
            sa.ForeignKey("projects.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("character_id", "version", name="uq_character_trait_version"),
        sa.CheckConstraint("version > 0", name="ck_character_trait_version"),
    )
    op.create_index(
        "ix_character_trait_project",
        "character_trait_revisions",
        ["project_id", "character_id", "version"],
    )
    for operation in ("update", "delete"):
        op.execute(
            f"CREATE TRIGGER trg_character_trait_revisions_no_{operation} "
            f"BEFORE {operation.upper()} ON character_trait_revisions "
            "BEGIN SELECT RAISE(ABORT, 'Character trait revisions are immutable'); END"
        )


def downgrade() -> None:
    connection = op.get_bind()
    if connection.exec_driver_sql("SELECT 1 FROM character_trait_revisions LIMIT 1").first():
        raise RuntimeError("Character trait records must be retained")
    for operation in ("update", "delete"):
        op.execute(f"DROP TRIGGER trg_character_trait_revisions_no_{operation}")
    op.drop_index("ix_character_trait_project", table_name="character_trait_revisions")
    op.drop_table("character_trait_revisions")
