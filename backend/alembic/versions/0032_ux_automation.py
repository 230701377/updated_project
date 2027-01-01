"""Delegation and obligation automation fields (UX pass).

Revision ID: 0032_ux_automation
Revises: 0031_token_revocation

Additive migration:

* ``approval_delegations`` - out-of-office and temporary substitute records.
  A delegatee must have the same role as the delegator, so the database
  decider-role trigger and separation-of-duties rule stay in force.
* ``obligations`` new nullable columns: ``recurrence_interval``,
  ``payment_amount``, ``payment_currency``, ``is_payment_milestone``,
  ``breach_notified_at``.
"""
from alembic import op
import sqlalchemy as sa

revision = "0032_ux_automation"
down_revision = "0031_token_revocation"
branch_labels = None
depends_on = None

APP_ROLE = "clm_app"
DEFAULT_COMPANY = "00000000-0000-0000-0000-000000000001"
SETTING = "NULLIF(current_setting('app.company_id', true), '')::uuid"


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    op.create_table(
        "approval_delegations",
        sa.Column("id", sa.UUID(as_uuid=False), primary_key=True),
        sa.Column("delegator_id", sa.UUID(as_uuid=False),
                  sa.ForeignKey("users.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("delegatee_id", sa.UUID(as_uuid=False),
                  sa.ForeignKey("users.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False,
                  server_default=sa.true()),
        sa.Column("created_by", sa.UUID(as_uuid=False),
                  sa.ForeignKey("users.id", ondelete="SET NULL"),
                  nullable=True),
        sa.Column("reassigned_approval_ids", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_approval_delegations_delegator",
                    "approval_delegations", ["delegator_id"])
    op.create_index("ix_approval_delegations_delegatee",
                    "approval_delegations", ["delegatee_id"])
    op.create_index("ix_approval_delegations_created_by",
                    "approval_delegations", ["created_by"])
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON approval_delegations TO {APP_ROLE};")
    op.execute("ALTER TABLE approval_delegations ENABLE ROW LEVEL SECURITY;")
    op.execute(
        "CREATE POLICY delegation_company_isolation ON approval_delegations "
        "FOR ALL USING (EXISTS (SELECT 1 FROM users u "
        "WHERE u.id = approval_delegations.delegator_id "
        f"AND COALESCE(u.company_id, '{DEFAULT_COMPANY}'::uuid) = {SETTING})) "
        "WITH CHECK (EXISTS (SELECT 1 FROM users u "
        "WHERE u.id = approval_delegations.delegator_id "
        f"AND COALESCE(u.company_id, '{DEFAULT_COMPANY}'::uuid) = {SETTING}));"
    )

    op.add_column("obligations", sa.Column("recurrence_interval", sa.String(20), nullable=True))
    op.add_column("obligations", sa.Column("payment_amount", sa.Float(), nullable=True))
    op.add_column("obligations", sa.Column("payment_currency", sa.String(8), nullable=True))
    op.add_column("obligations", sa.Column("is_payment_milestone", sa.Boolean(),
                                           nullable=False, server_default=sa.false()))
    op.add_column("obligations", sa.Column("breach_notified_at",
                                           sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for col in ("breach_notified_at", "is_payment_milestone",
                "payment_currency", "payment_amount", "recurrence_interval"):
        op.drop_column("obligations", col)
    op.execute("DROP POLICY IF EXISTS delegation_company_isolation ON approval_delegations;")
    op.drop_index("ix_approval_delegations_created_by", table_name="approval_delegations")
    op.drop_index("ix_approval_delegations_delegatee", table_name="approval_delegations")
    op.drop_index("ix_approval_delegations_delegator", table_name="approval_delegations")
    op.drop_table("approval_delegations")
