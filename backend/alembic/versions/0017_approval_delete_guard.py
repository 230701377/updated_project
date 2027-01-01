"""Close the approval DELETE hole and stop resubmission from deleting history.

Revision ID: 0017_approval_delete_guard
Revises: 0016_decider_role

Why this migration exists
-------------------------
The 0014/0015/0016 trigger guarded INSERT and UPDATE. A row could still be
DELETEd with raw SQL: deleting an approved step made the next step look legal,
so the workflow order could be bypassed. Resubmission used exactly that DELETE
to clear the old chain.

This migration:

* adds ``approvals.superseded_at`` so an old chain is kept, not deleted;
* makes one *current* row per (contract, step) with a partial unique index;
* replaces the resubmission DELETE with "mark superseded" (application change
  in ``start_workflow``);
* adds a BEFORE DELETE trigger that refuses:

  - deleting any row whose decision is not ``pending``;
  - deleting a row when a later current step already has a decision;
  - (deleting all rows of a contract is still allowed, because a contract
    delete cascades and the parent row is already gone when the child trigger
    runs - that is the contract-deletion path, not history rewriting.)

The trigger is PostgreSQL-only; SQLite test runs are unchanged.
"""
from alembic import op
import sqlalchemy as sa

revision = "0017_approval_delete_guard"
down_revision = "0016_decider_role"
branch_labels = None
depends_on = None


DELETE_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION reject_approval_delete() RETURNS trigger AS $$
BEGIN
    -- Contract deletion cascades here after the parent row is gone. That is a
    -- real deletion of the whole record, not a rewrite of one decision.
    IF NOT EXISTS (SELECT 1 FROM contracts WHERE id = OLD.contract_id) THEN
        RETURN OLD;
    END IF;

    IF OLD.decision <> 'pending' THEN
        RAISE EXCEPTION 'approval % has decision % and cannot be deleted',
            OLD.id, OLD.decision
            USING ERRCODE = 'check_violation';
    END IF;

    IF EXISTS (
        SELECT 1 FROM approvals a
         WHERE a.contract_id = OLD.contract_id
           AND a.step_index > OLD.step_index
           AND a.decision NOT IN ('not_started')
           AND a.superseded_at IS NULL
    ) THEN
        RAISE EXCEPTION 'approval % cannot be deleted: a later step already has a decision',
            OLD.id
            USING ERRCODE = 'check_violation';
    END IF;

    RETURN OLD;
END;
$$ LANGUAGE plpgsql;
"""


def upgrade() -> None:
    op.add_column(
        "approvals",
        sa.Column("superseded_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_approvals_superseded_at", "approvals", ["superseded_at"],
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_approvals_current_step "
        "ON approvals (contract_id, step_index) WHERE superseded_at IS NULL"
    )

    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute(DELETE_FUNCTION_SQL)
    op.execute("DROP TRIGGER IF EXISTS trg_enforce_approval_delete ON approvals;")
    op.execute(
        "CREATE TRIGGER trg_enforce_approval_delete "
        "BEFORE DELETE ON approvals "
        "FOR EACH ROW EXECUTE FUNCTION reject_approval_delete();"
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS trg_enforce_approval_delete ON approvals;")
        op.execute("DROP FUNCTION IF EXISTS reject_approval_delete();")
    op.execute("DROP INDEX IF EXISTS uq_approvals_current_step")
    op.drop_index("ix_approvals_superseded_at", table_name="approvals")
    op.drop_column("approvals", "superseded_at")
