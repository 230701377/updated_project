"""Experimental approval-version binding table (disposable experiment DBs only).

Revision ID: 0029_exp_ver_bind
Revises: 0028_clause_embedding_hnsw

Applied to the live database on 2026-12-24 (r9 rollout). It creates the
binding table so an approval can be tied to the contract version that was
reviewed. Migration 0030 adds the triggers that enforce the binding.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0029_exp_ver_bind"
down_revision = "0028_clause_embedding_hnsw"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "approval_version_bindings",
        sa.Column("id", postgresql.UUID(as_uuid=False), primary_key=True),
        sa.Column("approval_id", postgresql.UUID(as_uuid=False),
                  sa.ForeignKey("approvals.id", ondelete="CASCADE"), nullable=False),
        sa.Column("contract_id", postgresql.UUID(as_uuid=False),
                  sa.ForeignKey("contracts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version_id", postgresql.UUID(as_uuid=False),
                  sa.ForeignKey("contract_versions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("version_sha256", sa.String(64), nullable=False),
        sa.Column("bound_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.UniqueConstraint("approval_id", name="uq_approval_version_binding_approval"),
    )
    op.create_index("ix_approval_version_bindings_approval_id", "approval_version_bindings", ["approval_id"])
    op.create_index("ix_approval_version_bindings_contract_id", "approval_version_bindings", ["contract_id"])
    op.create_index("ix_approval_version_bindings_version_id", "approval_version_bindings", ["version_id"])


def downgrade() -> None:
    op.drop_index("ix_approval_version_bindings_version_id", table_name="approval_version_bindings")
    op.drop_index("ix_approval_version_bindings_contract_id", table_name="approval_version_bindings")
    op.drop_index("ix_approval_version_bindings_approval_id", table_name="approval_version_bindings")
    op.drop_table("approval_version_bindings")
