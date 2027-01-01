"""Risk playbook, human feedback and detector confidence.

Revision ID: 0011_governance
Revises: 0010_pending_assignment

Adds the storage the review workflow needs:

* ``risk_playbook_policies`` - organisation-specific acceptable-terms policy,
  editable through the API instead of a redeploy;
* ``analysis_feedback`` - human corrections of clause categories and risk
  findings, kept for controlled retraining;
* ``clauses.classification_source`` / ``clauses.needs_review`` - provenance of
  the category label (ml | hybrid | prototype | human) so confidence and review
  state are not inferred from the number alone;
* ``risk_findings.confidence`` and the review columns - evidence strength kept
  separate from legal severity, plus the human review state.

Every operation is idempotent: several developer databases already have these
tables from ``Base.metadata.create_all`` on startup.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0011_governance"
down_revision = "0010_pending_assignment"
branch_labels = None
depends_on = None


def _has_table(name: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    return name in inspector.get_table_names()


def _has_column(table: str, column: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return False
    return column in {col["name"] for col in inspector.get_columns(table)}


def upgrade() -> None:
    if not _has_table("risk_playbook_policies"):
        op.create_table(
            "risk_playbook_policies",
            sa.Column("id", postgresql.UUID(as_uuid=False), primary_key=True),
            sa.Column("name", sa.String(200), nullable=False, unique=True),
            sa.Column("clause_category", sa.String(80), nullable=False),
            sa.Column("requirement", sa.String(30), nullable=False, server_default="required"),
            sa.Column("applies_to_types", postgresql.JSONB, server_default="[]"),
            sa.Column("prohibited_patterns", postgresql.JSONB, server_default="[]"),
            sa.Column("severity", sa.String(20), server_default="medium"),
            sa.Column("guidance", sa.Text()),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
        op.create_index("ix_playbook_category", "risk_playbook_policies", ["clause_category"])
        op.create_index("ix_playbook_active", "risk_playbook_policies", ["is_active"])

    if not _has_table("analysis_feedback"):
        op.create_table(
            "analysis_feedback",
            sa.Column("id", postgresql.UUID(as_uuid=False), primary_key=True),
            sa.Column("contract_id", postgresql.UUID(as_uuid=False),
                      sa.ForeignKey("contracts.id", ondelete="CASCADE"), nullable=False),
            sa.Column("version_id", postgresql.UUID(as_uuid=False),
                      sa.ForeignKey("contract_versions.id", ondelete="CASCADE")),
            sa.Column("clause_id", postgresql.UUID(as_uuid=False),
                      sa.ForeignKey("clauses.id", ondelete="SET NULL")),
            sa.Column("finding_id", postgresql.UUID(as_uuid=False),
                      sa.ForeignKey("risk_findings.id", ondelete="SET NULL")),
            sa.Column("kind", sa.String(30), nullable=False),
            sa.Column("model_value", sa.String(120)),
            sa.Column("model_confidence", sa.Float()),
            sa.Column("corrected_value", sa.String(120)),
            sa.Column("corrected_severity", sa.String(20)),
            sa.Column("comment", sa.Text()),
            sa.Column("status", sa.String(20), nullable=False, server_default="applied"),
            sa.Column("used_in_training", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("created_by", postgresql.UUID(as_uuid=False),
                      sa.ForeignKey("users.id"), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
        op.create_index("ix_feedback_contract", "analysis_feedback", ["contract_id"])
        op.create_index("ix_feedback_kind", "analysis_feedback", ["kind"])
        op.create_index("ix_feedback_training", "analysis_feedback", ["used_in_training"])

    if not _has_column("clauses", "classification_source"):
        op.add_column("clauses", sa.Column("classification_source", sa.String(30), server_default="prototype"))
    if not _has_column("clauses", "needs_review"):
        op.add_column("clauses", sa.Column("needs_review", sa.Boolean(), server_default=sa.false()))

    if not _has_column("risk_findings", "confidence"):
        op.add_column("risk_findings", sa.Column("confidence", sa.Float(), server_default="0"))
    if not _has_column("risk_findings", "review_status"):
        op.add_column("risk_findings", sa.Column("review_status", sa.String(30), server_default="open"))
        op.create_index("ix_risk_review_status", "risk_findings", ["review_status"])
    if not _has_column("risk_findings", "reviewer_comment"):
        op.add_column("risk_findings", sa.Column("reviewer_comment", sa.Text()))
    if not _has_column("risk_findings", "reviewed_by"):
        op.add_column("risk_findings", sa.Column("reviewed_by", postgresql.UUID(as_uuid=False),
                                                 sa.ForeignKey("users.id")))
    if not _has_column("risk_findings", "reviewed_at"):
        op.add_column("risk_findings", sa.Column("reviewed_at", sa.DateTime(timezone=True)))
    if not _has_column("risk_findings", "original_finding_type"):
        op.add_column("risk_findings", sa.Column("original_finding_type", sa.String(120)))
    if not _has_column("risk_findings", "original_severity"):
        op.add_column("risk_findings", sa.Column("original_severity", sa.String(20)))


def downgrade() -> None:
    for column in ("original_severity", "original_finding_type", "reviewed_at", "reviewed_by",
                   "reviewer_comment", "review_status", "confidence"):
        if _has_column("risk_findings", column):
            op.drop_column("risk_findings", column)
    for column in ("needs_review", "classification_source"):
        if _has_column("clauses", column):
            op.drop_column("clauses", column)
    if _has_table("analysis_feedback"):
        op.drop_table("analysis_feedback")
    if _has_table("risk_playbook_policies"):
        op.drop_table("risk_playbook_policies")
