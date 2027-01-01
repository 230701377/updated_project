"""ML contract-type classification columns on contracts.

Keep the model's prediction and the user-confirmed type apart on the same
record: ``contract_type`` stays the confirmed value, these columns retain the
prediction, its confidence, the model version and when it was made.

Revision ID: 0006_ml_contract_classification
Revises: 0005_customer_portal
"""
from alembic import op

revision = "0006_ml_contract_classification"
down_revision = "0005_customer_portal"
branch_labels = None
depends_on = None

_COLUMNS = (
    ("predicted_contract_type", "VARCHAR(50)"),
    ("ml_confidence", "DOUBLE PRECISION"),
    ("ml_model_version", "VARCHAR(64)"),
    ("ml_classified_at", "TIMESTAMP WITH TIME ZONE"),
)


def upgrade() -> None:
    # IF NOT EXISTS keeps this safe on databases where startup
    # Base.metadata.create_all already added the columns on a fresh install.
    for name, sql_type in _COLUMNS:
        op.execute(f"ALTER TABLE contracts ADD COLUMN IF NOT EXISTS {name} {sql_type}")


def downgrade() -> None:
    for name, _sql_type in _COLUMNS:
        op.execute(f"ALTER TABLE contracts DROP COLUMN IF EXISTS {name}")
