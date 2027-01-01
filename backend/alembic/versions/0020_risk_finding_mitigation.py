"""Add source, policy link, clause evidence and mitigation fields to risk findings.

Revision ID: 0020_risk_finding_mitigation
Revises: 0019_approval_truncate_delete

Why this migration exists
-------------------------
Phase 1 turns each risk finding into three separate blocks for the reviewer:

1. Model prediction - only when the finding came from the model
   (``finding_source = 'model_prediction'``).
2. Company policy violation - the policy key and the clause evidence that
   matched (``policy_key``, ``clause_evidence``).
3. Suggested mitigation - business impact, steps and draft alternative wording
   (``business_impact``, ``mitigation``, ``mitigation_steps``,
   ``alternative_wording``, ``wording_disclaimer``).

All columns are additive and nullable or have a server default, so existing
rows and existing endpoints stay valid. ``review_status`` needs no schema
change: it is a string column and now also accepts ``accepted`` and
``escalated`` alongside the legacy values.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0020_risk_finding_mitigation"
down_revision = "0019_approval_truncate_delete"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return False
    return column in {col["name"] for col in inspector.get_columns(table)}


def upgrade() -> None:
    if not _has_column("risk_findings", "finding_source"):
        op.add_column(
            "risk_findings",
            sa.Column("finding_source", sa.String(30), nullable=False, server_default="rule_match"),
        )
    if not _has_column("risk_findings", "policy_id"):
        op.add_column(
            "risk_findings",
            sa.Column("policy_id", postgresql.UUID(as_uuid=False),
                      sa.ForeignKey("risk_playbook_policies.id", ondelete="SET NULL"), nullable=True),
        )
        op.create_index("ix_risk_findings_policy_id", "risk_findings", ["policy_id"])
    if not _has_column("risk_findings", "policy_key"):
        op.add_column("risk_findings", sa.Column("policy_key", sa.String(20), nullable=True))
    if not _has_column("risk_findings", "clause_evidence"):
        op.add_column("risk_findings", sa.Column("clause_evidence", postgresql.JSONB, nullable=True))
    if not _has_column("risk_findings", "business_impact"):
        op.add_column("risk_findings", sa.Column("business_impact", sa.Text(), nullable=True))
    if not _has_column("risk_findings", "mitigation"):
        op.add_column("risk_findings", sa.Column("mitigation", sa.Text(), nullable=True))
    if not _has_column("risk_findings", "mitigation_steps"):
        op.add_column("risk_findings", sa.Column("mitigation_steps", postgresql.JSONB, nullable=True))
    if not _has_column("risk_findings", "alternative_wording"):
        op.add_column("risk_findings", sa.Column("alternative_wording", sa.Text(), nullable=True))
    if not _has_column("risk_findings", "wording_disclaimer"):
        op.add_column(
            "risk_findings",
            sa.Column("wording_disclaimer", sa.String(120), nullable=False,
                      server_default="Draft, for legal review"),
        )
    if not _has_column("risk_findings", "viewpoint_role"):
        op.add_column("risk_findings", sa.Column("viewpoint_role", sa.String(30), nullable=True))


def downgrade() -> None:
    for column in (
        "viewpoint_role", "wording_disclaimer", "alternative_wording", "mitigation_steps",
        "mitigation", "business_impact", "clause_evidence", "policy_key",
    ):
        if _has_column("risk_findings", column):
            op.drop_column("risk_findings", column)
    if _has_column("risk_findings", "policy_id"):
        op.drop_index("ix_risk_findings_policy_id", table_name="risk_findings")
        op.drop_column("risk_findings", "policy_id")
    if _has_column("risk_findings", "finding_source"):
        op.drop_column("risk_findings", "finding_source")
