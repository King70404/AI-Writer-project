"""P3-03: transferable methods (把发现变为可迁移方法).

Three tables beside the existing single methods (``writing_rule_versions``):

* ``writing_methods``: one method identity per project with its status (candidate,
  active, disabled), optimistic version and the author's editable draft (fixed
  identity, never deleted);
* ``writing_method_versions``: one immutable row per author confirmation with every
  field (purpose, preconditions, operation, cost, disable conditions, examples,
  sources resolved to P3-02 conclusions and their sentences, layers);
* ``writing_method_applications``: one immutable row per use in plot planning, drafting
  or review, with the situation, each method's match reason and the exact versions
  chosen (possibly none), plus the abstract request block.

No model request and no usage operation is added. A downgrade is refused while any
method or application exists.
"""

import sqlalchemy as sa
from alembic import op

revision = "0046_add_transferable_methods"
down_revision = "0044_add_reference_mechanics"
branch_labels = None
depends_on = None

_TABLES = ("writing_method_applications", "writing_method_versions", "writing_methods")


def _no_delete(table: str) -> None:
    op.execute(
        f"CREATE TRIGGER trg_{table}_no_delete BEFORE DELETE ON {table} "
        f"BEGIN SELECT RAISE(ABORT, '{table} rows are retained'); END"
    )


def _no_update(table: str) -> None:
    op.execute(
        f"CREATE TRIGGER trg_{table}_no_update BEFORE UPDATE ON {table} "
        f"BEGIN SELECT RAISE(ABORT, '{table} rows are immutable'); END"
    )


def _project() -> sa.Column:
    return sa.Column(
        "project_id",
        sa.String(30),
        sa.ForeignKey("projects.id", ondelete="RESTRICT"),
        nullable=False,
    )


def upgrade() -> None:
    op.create_table(
        "writing_methods",
        sa.Column("id", sa.String(36), primary_key=True),
        _project(),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("current_number", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.Column("draft", sa.JSON(), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_writing_methods_version"),
        sa.CheckConstraint("current_number >= 0", name="ck_writing_methods_current"),
        sa.CheckConstraint(
            "status IN ('candidate', 'active', 'disabled')", name="ck_writing_methods_status"
        ),
    )
    op.create_index("ix_writing_methods_project", "writing_methods", ["project_id"])
    op.create_table(
        "writing_method_versions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "method_id",
            sa.String(36),
            sa.ForeignKey("writing_methods.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("confirmed_at", sa.String(40), nullable=False),
        sa.Column("fields", sa.JSON(), nullable=False),
        sa.CheckConstraint("number > 0", name="ck_writing_method_versions_number"),
        sa.UniqueConstraint("method_id", "number", name="uq_writing_method_versions"),
    )
    op.create_table(
        "writing_method_applications",
        sa.Column("id", sa.String(36), primary_key=True),
        _project(),
        sa.Column("layer", sa.String(10), nullable=False),
        sa.Column(
            "chapter_id",
            sa.String(30),
            sa.ForeignKey("chapters.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("situation", sa.JSON(), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.Column("block", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "layer IN ('planning', 'drafting', 'review')",
            name="ck_writing_method_applications_layer",
        ),
    )
    op.create_index(
        "ix_writing_method_applications_scope",
        "writing_method_applications",
        ["project_id", "layer", "chapter_id"],
    )
    _no_delete("writing_methods")
    op.execute(
        "CREATE TRIGGER trg_writing_methods_fixed_identity "
        "BEFORE UPDATE ON writing_methods "
        "WHEN NEW.id IS NOT OLD.id OR NEW.project_id IS NOT OLD.project_id "
        "OR NEW.current_number < OLD.current_number "
        "BEGIN SELECT RAISE(ABORT, 'writing_methods identity is immutable'); END"
    )
    _no_delete("writing_method_versions")
    _no_update("writing_method_versions")
    _no_delete("writing_method_applications")
    _no_update("writing_method_applications")


def downgrade() -> None:
    connection = op.get_bind()
    for table in _TABLES:
        if connection.exec_driver_sql(f"SELECT 1 FROM {table} LIMIT 1").first():
            raise RuntimeError("Transferable methods must be retained")
    for table in _TABLES:
        for suffix in ("no_delete", "no_update", "fixed_identity"):
            op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_{suffix}")
    op.drop_index("ix_writing_method_applications_scope", table_name="writing_method_applications")
    op.drop_index("ix_writing_methods_project", table_name="writing_methods")
    for table in _TABLES:
        op.drop_table(table)
