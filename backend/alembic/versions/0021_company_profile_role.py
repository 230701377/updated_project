"""Add company profile, company link on users and contracts, and contract company role.

Revision ID: 0021_company_profile_role
Revises: 0020_risk_finding_mitigation

Why this migration exists
-------------------------
Phase 2 adds the company perspective:

* ``company_profiles`` holds the company name, industry, default company role
  and deterministic policy settings (payment days limit, liability cap rule).
* ``users.company_id`` links each user to one company. Existing users are
  backfilled to a migration-created default company, so current data stays
  visible to current users.
* ``contracts.company_id`` and ``contracts.company_role`` record which company
  owns the contract and which side of the deal that company is on.

All changes are additive. Every new foreign key column has a leading index.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0021_company_profile_role"
down_revision = "0020_risk_finding_mitigation"
branch_labels = None
depends_on = None

DEFAULT_COMPANY_ID = "00000000-0000-0000-0000-000000000001"
DEFAULT_SETTINGS = (
    '{"max_payment_days": 45, "liability_cap_months": 12, '
    '"liability_cap_multiplier": 1.0, "allow_fraud_carveout": true}'
)


def _has_table(name: str) -> bool:
    return name in sa.inspect(op.get_bind()).get_table_names()


def _has_column(table: str, column: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return False
    return column in {col["name"] for col in inspector.get_columns(table)}


def upgrade() -> None:
    if not _has_table("company_profiles"):
        op.create_table(
            "company_profiles",
            sa.Column("id", postgresql.UUID(as_uuid=False), primary_key=True, nullable=False),
            sa.Column("name", sa.String(255), nullable=False),
            sa.Column("industry", sa.String(255), nullable=True),
            sa.Column("default_role", sa.String(30), nullable=False, server_default="supplier"),
            sa.Column("settings", postgresql.JSONB, nullable=False, server_default=DEFAULT_SETTINGS),
            sa.Column("is_synthetic", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.execute(
            """
            INSERT INTO company_profiles (id, name, industry, default_role, settings, is_synthetic, created_at, updated_at)
            VALUES ('00000000-0000-0000-0000-000000000001', 'Default Company', 'General',
                    'supplier', '{"max_payment_days": 45, "liability_cap_months": 12,
                    "liability_cap_multiplier": 1.0, "allow_fraud_carveout": true}'::jsonb,
                    false, now(), now())
            ON CONFLICT (id) DO NOTHING
            """
        )

    if not _has_column("users", "company_id"):
        op.add_column(
            "users",
            sa.Column("company_id", postgresql.UUID(as_uuid=False),
                      sa.ForeignKey("company_profiles.id", ondelete="SET NULL"), nullable=True),
        )
        op.create_index("ix_users_company_id", "users", ["company_id"])
        op.execute(
            f"UPDATE users SET company_id = '{DEFAULT_COMPANY_ID}' WHERE company_id IS NULL"
        )

    if not _has_column("contracts", "company_id"):
        op.add_column(
            "contracts",
            sa.Column("company_id", postgresql.UUID(as_uuid=False),
                      sa.ForeignKey("company_profiles.id", ondelete="SET NULL"), nullable=True),
        )
        op.create_index("ix_contracts_company_id", "contracts", ["company_id"])
        op.execute(
            f"UPDATE contracts SET company_id = '{DEFAULT_COMPANY_ID}' WHERE company_id IS NULL"
        )

    if not _has_column("contracts", "company_role"):
        op.add_column("contracts", sa.Column("company_role", sa.String(30), nullable=True))


def downgrade() -> None:
    if _has_column("contracts", "company_role"):
        op.drop_column("contracts", "company_role")
    if _has_column("contracts", "company_id"):
        op.drop_index("ix_contracts_company_id", table_name="contracts")
        op.drop_column("contracts", "company_id")
    if _has_column("users", "company_id"):
        op.drop_index("ix_users_company_id", table_name="users")
        op.drop_column("users", "company_id")
    if _has_table("company_profiles"):
        op.drop_table("company_profiles")
