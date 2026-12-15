"""P1-08: derived record index (summaries, references) and its per-project build state.

The three tables are derived from the append-only ``story_memory_revisions`` and
``story_control_revisions`` and hold no author data of their own: an upgraded database
starts with an empty index (status "missing") and every query falls back to recomputing
from the revisions until the author builds and verifies the index. Downgrade drops them
without touching any authoritative row. Fixed whole-book totals were application checks,
not database triggers, so no trigger changes are needed here.
"""

import sqlalchemy as sa
from alembic import op

revision = "0031_add_story_record_index"
down_revision = "0028_add_story_knowledge"
branch_labels = None
depends_on = None

_STATUSES = "'building','paused','built','ready','failed','stale'"


def _project() -> sa.Column:
    return sa.Column(
        "project_id",
        sa.String(30),
        sa.ForeignKey("projects.id", ondelete="RESTRICT"),
        nullable=False,
    )


def upgrade() -> None:
    op.create_table(
        "story_record_index",
        _project(),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("entity_id", sa.String(60), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("revision_id", sa.String(60), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("chapter_id", sa.String(60), nullable=True),
        sa.Column("volume_id", sa.String(60), nullable=True),
        sa.Column("status", sa.String(20), nullable=True),
        sa.Column("archived", sa.Boolean(), nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("character_id", sa.String(60), nullable=True),
        sa.Column("start_event_id", sa.String(60), nullable=True),
        sa.Column("end_event_id", sa.String(60), nullable=True),
        sa.Column("scene_key", sa.String(60), nullable=True),
        sa.Column("scene_step", sa.Integer(), nullable=True),
        sa.Column("branch_id", sa.String(60), nullable=True),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.PrimaryKeyConstraint("project_id", "kind", "entity_id"),
        sa.CheckConstraint(
            "kind IN ('fact','event','state','thread','goal')", name="ck_story_record_index_kind"
        ),
    )
    op.create_index(
        "ix_story_record_index_seq", "story_record_index", ["project_id", "kind", "seq"]
    )
    op.create_table(
        "story_record_sources",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        _project(),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("entity_id", sa.String(60), nullable=False),
        sa.Column("target_type", sa.String(10), nullable=False),
        sa.Column("target_id", sa.String(60), nullable=False),
        sa.Column("revision_id", sa.String(60), nullable=True),
        sa.Column("role", sa.String(20), nullable=False),
    )
    op.create_index(
        "ix_story_record_sources_target",
        "story_record_sources",
        ["project_id", "target_type", "target_id"],
    )
    op.create_index(
        "ix_story_record_sources_entity",
        "story_record_sources",
        ["project_id", "kind", "entity_id"],
    )
    op.create_table(
        "story_index_states",
        sa.Column(
            "project_id",
            sa.String(30),
            sa.ForeignKey("projects.id", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("memory_watermark", sa.Integer(), nullable=False),
        sa.Column("control_watermark", sa.Integer(), nullable=False),
        sa.Column("processed_rows", sa.Integer(), nullable=False),
        sa.Column("mismatches", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.String(40), nullable=True),
        sa.Column("updated_at", sa.String(40), nullable=True),
        sa.Column("verified_at", sa.String(40), nullable=True),
        sa.Column("last_error", sa.String(80), nullable=True),
        sa.CheckConstraint(f"status IN ({_STATUSES})", name="ck_story_index_state_status"),
        sa.CheckConstraint("version > 0", name="ck_story_index_state_version"),
    )


def downgrade() -> None:
    # Derived data only: the authoritative revisions are untouched and can rebuild it.
    op.drop_table("story_index_states")
    op.drop_index("ix_story_record_sources_entity", table_name="story_record_sources")
    op.drop_index("ix_story_record_sources_target", table_name="story_record_sources")
    op.drop_table("story_record_sources")
    op.drop_index("ix_story_record_index_seq", table_name="story_record_index")
    op.drop_table("story_record_index")
