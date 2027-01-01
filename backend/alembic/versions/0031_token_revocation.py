"""Server-side token revocation table.

Revision ID: 0031_token_revocation
Revises: 0030_exp_risk_gate

Additive migration. Stores the ``jti`` of tokens revoked at logout until the
token expiry time. Read/insert are allowed for the app role; there is no
update or delete policy, so a revocation stays until the row is pruned by an
operator. Existing tables and data are not changed.
"""
from alembic import op
import sqlalchemy as sa

revision = "0031_token_revocation"
down_revision = "0030_exp_risk_gate"
branch_labels = None
depends_on = None

APP_ROLE = "clm_app"


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.create_table(
        "revoked_tokens",
        sa.Column("jti", sa.String(64), primary_key=True),
        sa.Column("actor_id", sa.String(64), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_revoked_tokens_expires_at", "revoked_tokens", ["expires_at"])
    op.execute(
        f"GRANT SELECT, INSERT ON revoked_tokens TO {APP_ROLE};"
    )
    op.execute("ALTER TABLE revoked_tokens ENABLE ROW LEVEL SECURITY;")
    op.execute(
        "CREATE POLICY token_revocation_read ON revoked_tokens "
        "FOR SELECT USING (true);"
    )
    op.execute(
        "CREATE POLICY token_revocation_insert ON revoked_tokens "
        "FOR INSERT WITH CHECK (true);"
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute("DROP POLICY IF EXISTS token_revocation_read ON revoked_tokens;")
    op.execute("DROP POLICY IF EXISTS token_revocation_insert ON revoked_tokens;")
    op.drop_index("ix_revoked_tokens_expires_at", table_name="revoked_tokens")
    op.drop_table("revoked_tokens")
