"""Add is_synthetic flags for Phase 6 synthetic demo data.

Revision ID: 0024_synthetic_flags
Revises: 0023_crm_lite

Additive schema only:
* ``contracts.is_synthetic`` - default false; the synthetic demo seed sets true.
* ``approvals.is_synthetic`` - default false; marks approval rows that belong to
  synthetic demo scenarios so every seeded approval is labelled.

Existing rows keep false. No existing data is relabelled.
"""
from alembic import op
import sqlalchemy as sa

revision = "0024_synthetic_flags"
down_revision = "0023_crm_lite"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return False
    return column in {col["name"] for col in inspector.get_columns(table)}


def upgrade() -> None:
    if not _has_column("contracts", "is_synthetic"):
        op.add_column(
            "contracts",
            sa.Column(
                "is_synthetic",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
        )
    if not _has_column("approvals", "is_synthetic"):
        op.add_column(
            "approvals",
            sa.Column(
                "is_synthetic",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
        )


def downgrade() -> None:
    if _has_column("approvals", "is_synthetic"):
        op.drop_column("approvals", "is_synthetic")
    if _has_column("contracts", "is_synthetic"):
        op.drop_column("contracts", "is_synthetic")
