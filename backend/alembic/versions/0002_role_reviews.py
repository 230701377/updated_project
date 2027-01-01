"""Add role-specific contract reviews.

Revision ID: 0002_role_reviews
Revises: 0001_initial
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0002_role_reviews"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "contract_role_reviews",
        sa.Column("id", postgresql.UUID(as_uuid=False), primary_key=True),
        sa.Column(
            "contract_id",
            postgresql.UUID(as_uuid=False),
            sa.ForeignKey("contracts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(50), nullable=False),
        sa.Column(
            "reviewer_id",
            postgresql.UUID(as_uuid=False),
            sa.ForeignKey("users.id"),
            nullable=True,
        ),
        sa.Column(
            "decision", sa.String(40), nullable=False, server_default="pending"
        ),
        sa.Column("comments", sa.Text()),
        sa.Column("checklist", postgresql.JSONB, server_default="[]"),
        sa.Column("summary", postgresql.JSONB, server_default="{}"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "contract_id", "role", name="uq_contract_role_review"
        ),
    )
    op.create_index(
        "ix_contract_role_reviews_contract_id",
        "contract_role_reviews",
        ["contract_id"],
    )
    op.create_index(
        "ix_contract_role_reviews_role", "contract_role_reviews", ["role"]
    )
    op.create_index(
        "ix_contract_role_reviews_reviewer_id",
        "contract_role_reviews",
        ["reviewer_id"],
    )


def downgrade() -> None:
    op.drop_table("contract_role_reviews")
