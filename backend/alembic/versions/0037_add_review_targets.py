"""P2-01: append-only review targets (审稿对象).

A review target freezes what one review looks at before adoption: the saved manuscript or a
range of it, pending stepwise candidates, pending chapter-draft segments, a selection
rewrite or an external candidate, with its baseline, ordered effective text, context,
scene goal, sources and protected range. Rows are immutable (triggers refuse updates and
deletes); they hold no manuscript, fact or rule of their own and adopt nothing.
"""

import sqlalchemy as sa
from alembic import op

revision = "0037_add_review_targets"
down_revision = "0036_add_story_record_index"
branch_labels = None
depends_on = None

_TABLE = "review_targets"


def upgrade() -> None:
    op.create_table(
        _TABLE,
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
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("source_id", sa.String(60), nullable=True),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.UniqueConstraint("chapter_id", "fingerprint", name="uq_review_target_fingerprint"),
    )
    op.create_index("ix_review_target_chapter", _TABLE, ["chapter_id", "created_at"])
    for operation in ("update", "delete"):
        op.execute(
            f"CREATE TRIGGER trg_{_TABLE}_no_{operation} "
            f"BEFORE {operation.upper()} ON {_TABLE} "
            f"BEGIN SELECT RAISE(ABORT, '{_TABLE} rows are immutable'); END"
        )


def downgrade() -> None:
    connection = op.get_bind()
    if connection.exec_driver_sql(f"SELECT 1 FROM {_TABLE} LIMIT 1").first():
        raise RuntimeError("Review targets must be retained")
    for operation in ("update", "delete"):
        op.execute(f"DROP TRIGGER trg_{_TABLE}_no_{operation}")
    op.drop_index("ix_review_target_chapter", table_name=_TABLE)
    op.drop_table(_TABLE)
