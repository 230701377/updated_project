"""Add AI-assisted role review reports and findings.

Revision ID: 0003_ai_review_reports
Revises: 0002_role_reviews
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0003_ai_review_reports"
down_revision = "0002_role_reviews"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ai_review_reports",
        sa.Column("id", postgresql.UUID(as_uuid=False), primary_key=True),
        sa.Column(
            "contract_id",
            postgresql.UUID(as_uuid=False),
            sa.ForeignKey("contracts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "version_id",
            postgresql.UUID(as_uuid=False),
            sa.ForeignKey("contract_versions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("reviewer_role", sa.String(50), nullable=False),
        sa.Column("overall_assessment", sa.Text()),
        sa.Column("risk_level", sa.String(20), nullable=False, server_default="low"),
        sa.Column("summary", sa.Text()),
        sa.Column(
            "status", sa.String(40), nullable=False, server_default="PENDING_REVIEW"
        ),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0"),
        sa.Column("model", sa.String(80), server_default="clause-risk-hybrid-v1"),
        sa.Column(
            "generated_at",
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
        sa.Column(
            "reviewed_by",
            postgresql.UUID(as_uuid=False),
            sa.ForeignKey("users.id"),
            nullable=True,
        ),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
        sa.Column("reviewer_comment", sa.Text()),
        sa.UniqueConstraint(
            "contract_id", "reviewer_role", name="uq_ai_review_contract_role"
        ),
    )
    op.create_index(
        "ix_ai_review_reports_contract_id", "ai_review_reports", ["contract_id"]
    )
    op.create_index(
        "ix_ai_review_reports_reviewer_role", "ai_review_reports", ["reviewer_role"]
    )
    op.create_index("ix_ai_review_reports_status", "ai_review_reports", ["status"])

    op.create_table(
        "ai_review_findings",
        sa.Column("id", postgresql.UUID(as_uuid=False), primary_key=True),
        sa.Column(
            "report_id",
            postgresql.UUID(as_uuid=False),
            sa.ForeignKey("ai_review_reports.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "contract_id",
            postgresql.UUID(as_uuid=False),
            sa.ForeignKey("contracts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "source_clause_id",
            postgresql.UUID(as_uuid=False),
            sa.ForeignKey("clauses.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("finding_key", sa.String(160), nullable=False),
        sa.Column("finding_type", sa.String(100), nullable=False),
        sa.Column("clause_name", sa.String(500)),
        sa.Column("severity", sa.String(20), nullable=False, server_default="low"),
        sa.Column("result", sa.String(20), nullable=False, server_default="warning"),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("evidence_text", sa.Text()),
        sa.Column("page_number", sa.Integer()),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0"),
        sa.Column("recommendation", sa.Text()),
        sa.Column(
            "human_review_status",
            sa.String(40),
            nullable=False,
            server_default="PENDING_REVIEW",
        ),
        sa.Column("reviewer_comment", sa.Text()),
        sa.Column("corrected_text", sa.Text()),
        sa.Column(
            "reviewed_by",
            postgresql.UUID(as_uuid=False),
            sa.ForeignKey("users.id"),
            nullable=True,
        ),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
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
            "report_id", "finding_key", name="uq_ai_review_finding_key"
        ),
    )
    op.create_index(
        "ix_ai_review_findings_report_id", "ai_review_findings", ["report_id"]
    )
    op.create_index(
        "ix_ai_review_findings_contract_id", "ai_review_findings", ["contract_id"]
    )
    op.create_index(
        "ix_ai_review_findings_result", "ai_review_findings", ["result"]
    )
    op.create_index(
        "ix_ai_review_findings_human_review_status",
        "ai_review_findings",
        ["human_review_status"],
    )


def downgrade() -> None:
    op.drop_table("ai_review_findings")
    op.drop_table("ai_review_reports")
