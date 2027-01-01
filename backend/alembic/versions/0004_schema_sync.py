"""Bring the migrated schema in line with the ORM models.

These objects exist in ``app.models.models`` but were missing from revisions
0001-0003, because databases provisioned with ``Base.metadata.create_all()``
(and therefore the existing development database) already had them. Every
statement is guarded so the revision is a no-op on such databases and creates
the missing objects on a fresh one.

Revision ID: 0004_schema_sync
Revises: 0003_ai_review_reports
"""
from alembic import op

revision = "0004_schema_sync"
down_revision = "0003_ai_review_reports"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Supabase/external identity mapping on users.
    op.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS auth_user_id VARCHAR(255)")
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_users_auth_user_id ON users (auth_user_id)"
    )

    # Document-processing progress tracked on each contract.
    op.execute("ALTER TABLE contracts ADD COLUMN IF NOT EXISTS processing_status VARCHAR(50)")
    op.execute(
        "UPDATE contracts SET processing_status = 'COMPLETED' "
        "WHERE processing_status IS NULL"
    )
    op.execute(
        "ALTER TABLE contracts ALTER COLUMN processing_status SET DEFAULT 'COMPLETED'"
    )
    op.execute("ALTER TABLE contracts ALTER COLUMN processing_status SET NOT NULL")
    op.execute("ALTER TABLE contracts ADD COLUMN IF NOT EXISTS processing_step VARCHAR(100)")
    op.execute("ALTER TABLE contracts ALTER COLUMN processing_step SET DEFAULT 'Completed'")
    op.execute("ALTER TABLE contracts ADD COLUMN IF NOT EXISTS processing_progress INTEGER")
    op.execute("ALTER TABLE contracts ALTER COLUMN processing_progress SET DEFAULT 100")
    op.execute("ALTER TABLE contracts ADD COLUMN IF NOT EXISTS processing_error TEXT")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_contracts_processing_status "
        "ON contracts (processing_status)"
    )

    # Lifecycle transition history.
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS contract_status_history (
            id UUID PRIMARY KEY,
            contract_id UUID NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
            old_status VARCHAR(50),
            new_status VARCHAR(50) NOT NULL,
            changed_by UUID REFERENCES users(id),
            reason TEXT,
            changed_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_contract_status_history_contract_id "
        "ON contract_status_history (contract_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_contract_status_history_new_status "
        "ON contract_status_history (new_status)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_contract_status_history_changed_at "
        "ON contract_status_history (changed_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_ai_review_findings_finding_type "
        "ON ai_review_findings (finding_type)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_ai_review_findings_finding_type")
    op.execute("DROP TABLE IF EXISTS contract_status_history")
    op.execute("DROP INDEX IF EXISTS ix_contracts_processing_status")
    op.execute("ALTER TABLE contracts DROP COLUMN IF EXISTS processing_error")
    op.execute("ALTER TABLE contracts DROP COLUMN IF EXISTS processing_progress")
    op.execute("ALTER TABLE contracts DROP COLUMN IF EXISTS processing_step")
    op.execute("ALTER TABLE contracts DROP COLUMN IF EXISTS processing_status")
    op.execute("DROP INDEX IF EXISTS ix_users_auth_user_id")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS auth_user_id")
