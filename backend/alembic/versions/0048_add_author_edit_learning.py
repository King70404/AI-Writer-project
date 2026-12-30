"""P3-05: learning from the author's edits (从作者修改学习).

Two tables, kept apart from manuscript, facts, rules and usage:

* ``author_edit_records``: one row per adopted, edited chapter-draft segment with its
  location, scene, character and local diff evidence (identity and evidence immutable;
  only the author's classification and the version change; never deleted);
* ``author_edit_preferences``: the author's decision on a suggested preference
  (confirmed as a candidate preference, or dismissed); revoked by clearing ``active``,
  never reactivated or deleted.

No model request is involved, so the usage ledger is unchanged. A downgrade is refused
while any row exists. (Developed in parallel as 0045 on top of 0043; re-pointed after
0047_add_method_validation_trials at P3 integration A.)
"""

import sqlalchemy as sa
from alembic import op

revision = "0048_add_author_edit_learning"
down_revision = "0047_add_method_validation_trials"
branch_labels = None
depends_on = None

_TABLES = ("author_edit_preferences", "author_edit_records")


def _no_delete(table: str) -> None:
    op.execute(
        f"CREATE TRIGGER trg_{table}_no_delete BEFORE DELETE ON {table} "
        f"BEGIN SELECT RAISE(ABORT, '{table} rows are retained'); END"
    )


def _fixed_identity(table: str, columns: tuple[str, ...]) -> None:
    changed = " OR ".join(f"NEW.{column} IS NOT OLD.{column}" for column in columns)
    op.execute(
        f"CREATE TRIGGER trg_{table}_fixed_identity BEFORE UPDATE ON {table} "
        f"WHEN {changed} "
        f"BEGIN SELECT RAISE(ABORT, '{table} identity is immutable'); END"
    )


def _project() -> sa.ForeignKey:
    return sa.ForeignKey("projects.id", ondelete="RESTRICT")


def upgrade() -> None:
    op.create_table(
        "author_edit_records",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(30), _project(), nullable=False),
        sa.Column("chapter_id", sa.String(40), nullable=False),
        sa.Column("draft_id", sa.String(40), nullable=False),
        sa.Column("segment_index", sa.Integer(), nullable=False),
        sa.Column("revision_id", sa.String(40), nullable=False),
        sa.Column("scene_key", sa.String(200), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("classification", sa.JSON(), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_author_edit_records_version"),
        sa.CheckConstraint("segment_index >= 0", name="ck_author_edit_records_segment"),
    )
    op.create_index("ix_author_edit_records_project", "author_edit_records", ["project_id"])
    op.create_index(
        "uq_author_edit_records_segment",
        "author_edit_records",
        ["draft_id", "segment_index", "revision_id"],
        unique=True,
    )
    op.create_table(
        "author_edit_preferences",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(30), _project(), nullable=False),
        sa.Column("pattern", sa.String(60), nullable=False),
        sa.Column("scope_kind", sa.String(20), nullable=False),
        sa.Column("scope_value", sa.String(120), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("idempotency_key", sa.String(100), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_author_edit_preferences_version"),
        sa.CheckConstraint(
            "status IN ('confirmed', 'dismissed')", name="ck_author_edit_preferences_status"
        ),
        sa.CheckConstraint(
            "scope_kind IN ('character', 'book')", name="ck_author_edit_preferences_scope"
        ),
    )
    op.create_index("ix_author_edit_preferences_project", "author_edit_preferences", ["project_id"])
    op.create_index(
        "uq_author_edit_preferences_key",
        "author_edit_preferences",
        ["project_id", "idempotency_key"],
        unique=True,
    )
    op.create_index(
        "uq_author_edit_preferences_active",
        "author_edit_preferences",
        ["project_id", "pattern", "scope_kind", "scope_value"],
        unique=True,
        sqlite_where=sa.text("active = 1"),
    )
    _no_delete("author_edit_records")
    _fixed_identity(
        "author_edit_records",
        (
            "id",
            "project_id",
            "chapter_id",
            "draft_id",
            "segment_index",
            "revision_id",
            "scene_key",
            "created_at",
            "evidence",
        ),
    )
    _no_delete("author_edit_preferences")
    _fixed_identity(
        "author_edit_preferences",
        (
            "id",
            "project_id",
            "pattern",
            "scope_kind",
            "scope_value",
            "status",
            "idempotency_key",
            "created_at",
        ),
    )
    op.execute(
        "CREATE TRIGGER trg_author_edit_preferences_no_reactivate "
        "BEFORE UPDATE ON author_edit_preferences "
        "WHEN OLD.active = 0 AND NEW.active = 1 "
        "BEGIN SELECT RAISE(ABORT, 'author_edit_preferences revocation is final'); END"
    )


def downgrade() -> None:
    connection = op.get_bind()
    for table in _TABLES:
        if connection.exec_driver_sql(f"SELECT 1 FROM {table} LIMIT 1").first():
            raise RuntimeError("Author edit records must be retained")
    for table in _TABLES:
        for suffix in ("no_delete", "fixed_identity", "no_reactivate"):
            op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_{suffix}")
    op.drop_index("uq_author_edit_preferences_active", table_name="author_edit_preferences")
    op.drop_index("uq_author_edit_preferences_key", table_name="author_edit_preferences")
    op.drop_index("ix_author_edit_preferences_project", table_name="author_edit_preferences")
    op.drop_index("uq_author_edit_records_segment", table_name="author_edit_records")
    op.drop_index("ix_author_edit_records_project", table_name="author_edit_records")
    for table in _TABLES:
        op.drop_table(table)
