"""Admin-entered contract user name on contracts.

Stores the human name of the contract user a contract was raised for. It is
display-only and deliberately separate from ``owner_id`` so the assigned owner
account is never replaced by this label.

Revision ID: 0007_contract_user_name
Revises: 0006_ml_contract_classification
"""
from alembic import op

revision = "0007_contract_user_name"
down_revision = "0006_ml_contract_classification"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE contracts ADD COLUMN IF NOT EXISTS contract_user_name VARCHAR(255)")


def downgrade() -> None:
    op.execute("ALTER TABLE contracts DROP COLUMN IF EXISTS contract_user_name")