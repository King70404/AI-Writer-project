"""P3-06: scopes, conflicts, undo and audit for personal experience (个人经验).

Four tables, kept apart from manuscript, facts, rules and usage:

* ``personal_experiences``: identity, status and current version of an experience the
  author put into effect (identity immutable, number never goes back, never deleted);
* ``personal_experience_versions``: each saved version; content can only be cleared
  (a deletion keeps the number, time and hash as minimal version information);
* ``personal_experience_uses``: which frozen request used which version (immutable);
* ``personal_experience_profiles``: per project genres and conflict decisions.

No model request is involved. A downgrade is refused while any row exists.
"""

import sqlalchemy as sa
from alembic import op

revision = "0049_add_personal_experience_scopes"
down_revision = "0048_add_author_edit_learning"
branch_labels = None
depends_on = None

_TABLES = (
    "personal_experience_uses",
    "personal_experience_versions",
    "personal_experience_profiles",
    "personal_experiences",
)


def _abort(name: str, table: str, event: str, when: str, message: str) -> None:
    condition = f"WHEN {when} " if when else ""
    op.execute(
        f"CREATE TRIGGER {name} BEFORE {event} ON {table} {condition}"
        f"BEGIN SELECT RAISE(ABORT, '{message}'); END"
    )


def _changed(columns: tuple[str, ...]) -> str:
    return " OR ".join(f"NEW.{column} IS NOT OLD.{column}" for column in columns)


def _project() -> sa.ForeignKey:
    return sa.ForeignKey("projects.id", ondelete="RESTRICT")


def upgrade() -> None:
    op.create_table(
        "personal_experiences",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("owner_project_id", sa.String(30), _project(), nullable=False),
        sa.Column("source_kind", sa.String(20), nullable=False),
        sa.Column("source_id", sa.String(40), nullable=False),
        sa.Column("scope_kind", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("current_number", sa.Integer(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_personal_experiences_version"),
        sa.CheckConstraint("current_number > 0", name="ck_personal_experiences_number"),
        sa.CheckConstraint(
            "status IN ('active', 'disabled', 'spent', 'deleted')",
            name="ck_personal_experiences_status",
        ),
        sa.CheckConstraint(
            "source_kind IN ('author_edit', 'method')", name="ck_personal_experiences_source"
        ),
        sa.CheckConstraint(
            "scope_kind IN ('once', 'character', 'book', 'genre', 'cross_book')",
            name="ck_personal_experiences_scope",
        ),
    )
    op.create_index("ix_personal_experiences_project", "personal_experiences", ["owner_project_id"])
    op.create_index(
        "ix_personal_experiences_scope", "personal_experiences", ["scope_kind", "status"]
    )
    op.create_table(
        "personal_experience_versions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "experience_id",
            sa.String(36),
            sa.ForeignKey("personal_experiences.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("content_sha256", sa.String(64), nullable=False),
        sa.Column("content", sa.JSON(), nullable=True),
        sa.CheckConstraint("number > 0", name="ck_personal_experience_versions_number"),
    )
    op.create_index(
        "uq_personal_experience_versions_number",
        "personal_experience_versions",
        ["experience_id", "number"],
        unique=True,
    )
    op.create_table(
        "personal_experience_uses",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(30), _project(), nullable=False),
        sa.Column("chapter_id", sa.String(40), nullable=False),
        sa.Column(
            "experience_id",
            sa.String(36),
            sa.ForeignKey("personal_experiences.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("version_id", sa.String(36), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("request_fingerprint", sa.String(64), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("detail", sa.JSON(), nullable=False),
    )
    op.create_index(
        "ix_personal_experience_uses_project",
        "personal_experience_uses",
        ["project_id", "chapter_id"],
    )
    op.create_index(
        "ix_personal_experience_uses_experience", "personal_experience_uses", ["experience_id"]
    )
    op.create_table(
        "personal_experience_profiles",
        sa.Column("project_id", sa.String(30), _project(), primary_key=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_personal_experience_profiles_version"),
    )
    experiences = "personal_experiences"
    _abort(
        f"trg_{experiences}_no_delete",
        experiences,
        "DELETE",
        "",
        f"{experiences} rows are retained",
    )
    _abort(
        f"trg_{experiences}_fixed_identity",
        experiences,
        "UPDATE",
        _changed(("id", "owner_project_id", "source_kind", "source_id", "created_at")),
        f"{experiences} identity is immutable",
    )
    _abort(
        f"trg_{experiences}_number_forward",
        experiences,
        "UPDATE",
        "NEW.current_number < OLD.current_number OR NEW.version <= OLD.version "
        "OR OLD.status = 'deleted'",
        f"{experiences} versions only move forward and deletion is final",
    )
    versions = "personal_experience_versions"
    _abort(f"trg_{versions}_no_delete", versions, "DELETE", "", f"{versions} rows are retained")
    _abort(
        f"trg_{versions}_fixed_identity",
        versions,
        "UPDATE",
        _changed(("id", "experience_id", "number", "created_at", "content_sha256")),
        f"{versions} identity is immutable",
    )
    _abort(
        f"trg_{versions}_clear_only",
        versions,
        "UPDATE",
        "NEW.content IS NOT NULL",
        f"{versions} content can only be cleared",
    )
    uses = "personal_experience_uses"
    _abort(f"trg_{uses}_no_delete", uses, "DELETE", "", f"{uses} rows are retained")
    _abort(f"trg_{uses}_no_update", uses, "UPDATE", "", f"{uses} rows are immutable")
    profiles = "personal_experience_profiles"
    _abort(f"trg_{profiles}_no_delete", profiles, "DELETE", "", f"{profiles} rows are retained")


_TRIGGERS = (
    "trg_personal_experiences_no_delete",
    "trg_personal_experiences_fixed_identity",
    "trg_personal_experiences_number_forward",
    "trg_personal_experience_versions_no_delete",
    "trg_personal_experience_versions_fixed_identity",
    "trg_personal_experience_versions_clear_only",
    "trg_personal_experience_uses_no_delete",
    "trg_personal_experience_uses_no_update",
    "trg_personal_experience_profiles_no_delete",
)


def downgrade() -> None:
    connection = op.get_bind()
    for table in _TABLES:
        if connection.exec_driver_sql(f"SELECT 1 FROM {table} LIMIT 1").first():
            raise RuntimeError("Personal experience records must be retained")
    for name in _TRIGGERS:
        op.execute(f"DROP TRIGGER IF EXISTS {name}")
    op.drop_index("ix_personal_experience_uses_experience", table_name="personal_experience_uses")
    op.drop_index("ix_personal_experience_uses_project", table_name="personal_experience_uses")
    op.drop_index(
        "uq_personal_experience_versions_number", table_name="personal_experience_versions"
    )
    op.drop_index("ix_personal_experiences_scope", table_name="personal_experiences")
    op.drop_index("ix_personal_experiences_project", table_name="personal_experiences")
    for table in _TABLES:
        op.drop_table(table)
