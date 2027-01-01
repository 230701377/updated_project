"""Record who decided a step and enforce separation of duties in the database.

Revision ID: 0015_approval_sod
Revises: 0014_approval_hardening

Why this migration exists
-------------------------
The approvals table stored the decision and the time, but not the person who
made it. Without that column the claimed separation of duties could only be
checked in application code, and a reviewer cannot verify who approved what.

This migration:

* adds ``approvals.decided_by`` (FK users, nullable for historical rows);
* adds a partial unique index so one person can never hold two decisions on the
  same contract - the database refuses it, not only the service layer;
* extends the transition trigger so a final decision must name its decider.

Historical rows keep ``decided_by = NULL``: nothing is backfilled, because the
decider is not recoverable from the old rows and guessing it would fabricate
history.
"""
from alembic import op
import sqlalchemy as sa

revision = "0015_approval_sod"
down_revision = "0014_approval_hardening"
branch_labels = None
depends_on = None


FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION enforce_approval_transition() RETURNS trigger AS $$
DECLARE
    prev_unapproved integer;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.decision = 'pending' AND NEW.step_index > 0 THEN
            RAISE EXCEPTION 'approval step % cannot be created active', NEW.step_index
                USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.decision NOT IN ('not_started', 'pending') THEN
            RAISE EXCEPTION 'approval step % cannot be created with decision %',
                NEW.step_index, NEW.decision
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;

    IF NEW.contract_id  IS DISTINCT FROM OLD.contract_id
       OR NEW.workflow_id IS DISTINCT FROM OLD.workflow_id
       OR NEW.step_index  IS DISTINCT FROM OLD.step_index
       OR NEW.required_role IS DISTINCT FROM OLD.required_role THEN
        RAISE EXCEPTION 'approval % identity, position and role are immutable', OLD.id
            USING ERRCODE = 'check_violation';
    END IF;

    IF NEW.decision IS DISTINCT FROM OLD.decision THEN
        IF OLD.decision IN ('approved', 'rejected', 'changes_requested', 'skipped') THEN
            RAISE EXCEPTION 'approval % is already final (%)', OLD.id, OLD.decision
                USING ERRCODE = 'check_violation';
        END IF;

        IF NEW.decision IN ('approved', 'rejected', 'changes_requested')
           AND OLD.decision <> 'pending' THEN
            RAISE EXCEPTION 'approval % cannot move from % to %',
                OLD.id, OLD.decision, NEW.decision
                USING ERRCODE = 'check_violation';
        END IF;

        -- A final decision must name the person who made it. Skipped rows are
        -- written by the rejection cascade, not by a person, and stay NULL.
        IF NEW.decision IN ('approved', 'rejected', 'changes_requested')
           AND NEW.decided_by IS NULL THEN
            RAISE EXCEPTION 'approval % needs decided_by', OLD.id
                USING ERRCODE = 'check_violation';
        END IF;

        IF NEW.decision = 'pending' AND OLD.decision = 'not_started' THEN
            SELECT count(*) INTO prev_unapproved
              FROM approvals a
             WHERE a.contract_id = NEW.contract_id
               AND a.step_index < NEW.step_index
               AND a.decision NOT IN ('approved', 'skipped');
            IF prev_unapproved > 0 THEN
                RAISE EXCEPTION 'approval step % cannot activate: % earlier step(s) not approved',
                    NEW.step_index, prev_unapproved
                    USING ERRCODE = 'check_violation';
            END IF;
        END IF;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

_PREVIOUS_FUNCTION_SQL = FUNCTION_SQL.replace(
    """        -- A final decision must name the person who made it. Skipped rows are
        -- written by the rejection cascade, not by a person, and stay NULL.
        IF NEW.decision IN ('approved', 'rejected', 'changes_requested')
           AND NEW.decided_by IS NULL THEN
            RAISE EXCEPTION 'approval % needs decided_by', OLD.id
                USING ERRCODE = 'check_violation';
        END IF;

""",
    "",
)


def upgrade() -> None:
    op.add_column("approvals", sa.Column("decided_by", sa.UUID(as_uuid=False), nullable=True))
    op.create_foreign_key(
        "fk_approvals_decided_by_users", "approvals", "users",
        ["decided_by"], ["id"], ondelete="SET NULL",
    )
    op.create_index(
        "ix_approvals_decided_by", "approvals", ["decided_by"],
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_approvals_contract_decider ON approvals (contract_id, decided_by) "
        "WHERE decided_by IS NOT NULL"
    )

    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute(FUNCTION_SQL)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(_PREVIOUS_FUNCTION_SQL)
    op.execute("DROP INDEX IF EXISTS uq_approvals_contract_decider")
    op.drop_index("ix_approvals_decided_by", table_name="approvals")
    op.drop_constraint("fk_approvals_decided_by_users", "approvals", type_="foreignkey")
    op.drop_column("approvals", "decided_by")
