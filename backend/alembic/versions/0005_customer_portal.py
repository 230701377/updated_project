"""Customer portal tables: customer_organizations, customer_profiles.

Revision ID: 0005_customer_portal
Revises: 0004_schema_sync
"""
from alembic import op
import sqlalchemy as sa

revision = "0005_customer_portal"
down_revision = "0004_schema_sync"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute('CREATE EXTENSION IF NOT EXISTS "uuid-ossp"')

    op.execute("""
        CREATE TABLE customer_organizations (
            id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
            organization_name VARCHAR(255) NOT NULL,
            organization_email_domain VARCHAR(255),
            is_active BOOLEAN NOT NULL DEFAULT true,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX ix_customer_organizations_name ON customer_organizations (organization_name)")

    op.execute("""
        CREATE TABLE customer_profiles (
            id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            organization_id UUID REFERENCES customer_organizations(id) ON DELETE SET NULL,
            full_name VARCHAR(255) NOT NULL,
            email VARCHAR(255) NOT NULL,
            account_status VARCHAR(40) NOT NULL DEFAULT 'active',
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            UNIQUE (user_id)
        )
    """)
    op.execute("CREATE INDEX ix_customer_profiles_user_id ON customer_profiles (user_id)")
    op.execute("CREATE INDEX ix_customer_profiles_org_id ON customer_profiles (organization_id)")


def downgrade() -> None:
    op.drop_table("customer_profiles")
    op.drop_table("customer_organizations")
