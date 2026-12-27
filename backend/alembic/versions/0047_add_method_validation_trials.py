"""P3-04: validate transferable methods on scenes that did not produce them.

Extends the existing F08 comparison table ``method_trials`` instead of adding a second
trial system. A trial now varies either one rule of a rule version (as before) or one
confirmed transferable method: present versus absent, or two of its versions.

* ``rule_version_id`` becomes nullable; ``method_id``, ``method_version_id`` and
  ``alt_method_version_id`` reference the P3-03 method tables. Exactly one kind of
  variable is set (check constraints).
* Trials are retained: failed, abstained and revealed trials are never deleted, the
  frozen identity of a trial cannot change, and a recorded verdict or abstention cannot
  be rewritten (triggers).

No usage operation is added: sends keep the existing ``method_trial`` operation through
the metered gateway. A downgrade is refused while any transferable-method trial exists.
"""

import sqlalchemy as sa
from alembic import op

revision = "0047_add_method_validation_trials"
down_revision = "0046_add_transferable_methods"
branch_labels = None
depends_on = None

_TRIGGERS = (
    "trg_method_trials_no_delete",
    "trg_method_trials_fixed_identity",
    "trg_method_trials_verdict_kept",
)


def upgrade() -> None:
    with op.batch_alter_table("method_trials", recreate="always") as batch:
        batch.alter_column("rule_version_id", existing_type=sa.String(36), nullable=True)
        batch.add_column(
            sa.Column(
                "method_id",
                sa.String(36),
                sa.ForeignKey(
                    "writing_methods.id", ondelete="RESTRICT", name="fk_method_trials_method"
                ),
                nullable=True,
            )
        )
        batch.add_column(
            sa.Column(
                "method_version_id",
                sa.String(36),
                sa.ForeignKey(
                    "writing_method_versions.id",
                    ondelete="RESTRICT",
                    name="fk_method_trials_method_version",
                ),
                nullable=True,
            )
        )
        batch.add_column(
            sa.Column(
                "alt_method_version_id",
                sa.String(36),
                sa.ForeignKey(
                    "writing_method_versions.id",
                    ondelete="RESTRICT",
                    name="fk_method_trials_alt_method_version",
                ),
                nullable=True,
            )
        )
        batch.create_check_constraint(
            "ck_method_trial_variable", "(rule_version_id IS NULL) <> (method_version_id IS NULL)"
        )
        batch.create_check_constraint(
            "ck_method_trial_method", "(method_version_id IS NULL) = (method_id IS NULL)"
        )
    op.create_index("ix_method_trial_method", "method_trials", ["project_id", "method_id"])
    op.execute(
        "CREATE TRIGGER trg_method_trials_no_delete BEFORE DELETE ON method_trials "
        "BEGIN SELECT RAISE(ABORT, 'method_trials rows are retained'); END"
    )
    op.execute(
        "CREATE TRIGGER trg_method_trials_fixed_identity BEFORE UPDATE ON method_trials "
        "WHEN NEW.id IS NOT OLD.id OR NEW.project_id IS NOT OLD.project_id "
        "OR NEW.chapter_id IS NOT OLD.chapter_id "
        "OR NEW.rule_version_id IS NOT OLD.rule_version_id "
        "OR NEW.method_id IS NOT OLD.method_id "
        "OR NEW.method_version_id IS NOT OLD.method_version_id "
        "OR NEW.alt_method_version_id IS NOT OLD.alt_method_version_id "
        "OR NEW.version < OLD.version "
        "BEGIN SELECT RAISE(ABORT, 'method_trials identity is immutable'); END"
    )
    op.execute(
        "CREATE TRIGGER trg_method_trials_verdict_kept BEFORE UPDATE ON method_trials "
        "WHEN (json_extract(OLD.payload, '$.variant.verdict') IS NOT NULL "
        "AND json_extract(NEW.payload, '$.variant.verdict') "
        "IS NOT json_extract(OLD.payload, '$.variant.verdict')) "
        "OR (json_extract(OLD.payload, '$.variant.abstained') IS NOT NULL "
        "AND json_extract(NEW.payload, '$.variant.abstained') "
        "IS NOT json_extract(OLD.payload, '$.variant.abstained')) "
        "BEGIN SELECT RAISE(ABORT, 'method trial verdicts are retained'); END"
    )


def downgrade() -> None:
    connection = op.get_bind()
    if connection.exec_driver_sql(
        "SELECT 1 FROM method_trials WHERE method_id IS NOT NULL LIMIT 1"
    ).first():
        raise RuntimeError("Transferable method trials must be retained")
    for name in _TRIGGERS:
        op.execute(f"DROP TRIGGER IF EXISTS {name}")
    op.drop_index("ix_method_trial_method", table_name="method_trials")
    with op.batch_alter_table("method_trials", recreate="always") as batch:
        batch.drop_constraint("ck_method_trial_method", type_="check")
        batch.drop_constraint("ck_method_trial_variable", type_="check")
        batch.drop_column("alt_method_version_id")
        batch.drop_column("method_version_id")
        batch.drop_column("method_id")
        batch.alter_column("rule_version_id", existing_type=sa.String(36), nullable=False)
