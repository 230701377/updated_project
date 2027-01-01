"""Add the 19 missing foreign-key indexes found by the read-only audit.

Revision ID: 0018_missing_fk_indexes
Revises: 0017_approval_delete_guard

``scripts/audit_db_performance.py`` found 19 foreign-key child columns with no
leading index. Each one turns a parent delete, a cascade check or a filtered
join into a sequential scan once the table grows. The indexes are plain B-tree
indexes on the child column, so they cost one index write per insert and no
query hint is needed.

The list was produced by the audit query on 2026-12-10 and re-checked before
this migration was written. Tables and columns are spelled out instead of
generated at runtime so the migration is stable.
"""
from alembic import op

revision = "0018_missing_fk_indexes"
down_revision = "0017_approval_delete_guard"
branch_labels = None
depends_on = None

# (index name, table, column)
INDEXES = [
    ("ix_ai_review_findings_reviewed_by", "ai_review_findings", "reviewed_by"),
    ("ix_ai_review_findings_source_clause_id", "ai_review_findings", "source_clause_id"),
    ("ix_ai_review_reports_version_id", "ai_review_reports", "version_id"),
    ("ix_ai_review_reports_reviewed_by", "ai_review_reports", "reviewed_by"),
    ("ix_analysis_feedback_version_id", "analysis_feedback", "version_id"),
    ("ix_analysis_feedback_finding_id", "analysis_feedback", "finding_id"),
    ("ix_analysis_feedback_created_by", "analysis_feedback", "created_by"),
    ("ix_analysis_feedback_clause_id", "analysis_feedback", "clause_id"),
    ("ix_approvals_workflow_id", "approvals", "workflow_id"),
    ("ix_approvals_assignee_id", "approvals", "assignee_id"),
    ("ix_contracts_parent_contract_id", "contracts", "parent_contract_id"),
    ("ix_contracts_template_id", "contracts", "template_id"),
    ("ix_contract_status_history_changed_by", "contract_status_history", "changed_by"),
    ("ix_contract_tracking_events_performed_by", "contract_tracking_events", "performed_by"),
    ("ix_contract_versions_created_by", "contract_versions", "created_by"),
    ("ix_obligations_source_clause_id", "obligations", "source_clause_id"),
    ("ix_qa_sessions_user_id", "qa_sessions", "user_id"),
    ("ix_risk_findings_reviewed_by", "risk_findings", "reviewed_by"),
    ("ix_risk_findings_clause_id", "risk_findings", "clause_id"),
]


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for name, table, column in INDEXES:
        op.create_index(name, table, [column])


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for name, table, _ in reversed(INDEXES):
        op.drop_index(name, table_name=table)
