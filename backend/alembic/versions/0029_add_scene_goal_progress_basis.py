"""P1-03: record why a scene was marked done (scene-linked adoption or author confirmation).

Adds nullable columns to the append-only scene marks. Marks written before this revision
keep NULL and are shown as "basis unknown, re-check", never back-filled.
"""

import sqlalchemy as sa
from alembic import op

revision = "0029_add_scene_goal_progress_basis"
down_revision = "0028_add_story_knowledge"
branch_labels = None
depends_on = None

_COLUMNS = ("basis", "evidence_kind", "evidence_id", "scene_version")


def upgrade() -> None:
    # ADD COLUMN keeps the table, its rows and the append-only trigger untouched.
    op.add_column("writing_job_scene_marks", sa.Column("basis", sa.String(10), nullable=True))
    op.add_column(
        "writing_job_scene_marks", sa.Column("evidence_kind", sa.String(10), nullable=True)
    )
    op.add_column(
        "writing_job_scene_marks", sa.Column("evidence_id", sa.String(36), nullable=True)
    )
    op.add_column(
        "writing_job_scene_marks", sa.Column("scene_version", sa.String(64), nullable=True)
    )


def downgrade() -> None:
    connection = op.get_bind()
    if connection.exec_driver_sql(
        "SELECT 1 FROM writing_job_scene_marks WHERE basis IS NOT NULL "
        "OR scene_version IS NOT NULL LIMIT 1"
    ).first():
        raise RuntimeError("Scene progress evidence must be retained")
    for column in reversed(_COLUMNS):
        op.execute(f"ALTER TABLE writing_job_scene_marks DROP COLUMN {column}")
