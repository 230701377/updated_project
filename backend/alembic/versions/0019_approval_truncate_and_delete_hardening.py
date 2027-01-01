"""Close the remaining approval DELETE, TRUNCATE and decider-rewrite gaps.

Revision ID: 0019_approval_truncate_delete
Revises: 0018_missing_fk_indexes

Why this migration exists
-------------------------
The 0017 BEFORE DELETE trigger still let a pending or not_started row be
deleted when no later step had a decision. TRUNCATE bypasses row triggers
entirely, so ``TRUNCATE approvals`` removed every approval row. The 0016
transition trigger only checked ``decided_by`` when the decision value changed,
so a direct SQL UPDATE could rewrite who decided an approved step.

This migration:

* refuses every DELETE of an approval row while the parent contract exists.
  Contract deletion still works: the cascade runs after the parent row is
  gone, and the guard treats that as whole-record deletion.
* adds a BEFORE TRUNCATE statement trigger that raises on ``approvals``.
* refuses an UPDATE that changes ``decided_by`` or ``decided_at`` on a row
  whose decision is already final. Comments stay editable.

The triggers are PostgreSQL-only; SQLite test runs are unchanged.
"""
from alembic import op

revision = "0019_approval_truncate_delete"
down_revision = "0018_missing_fk_indexes"
branch_labels = None
depends_on = None

TRANSITION_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION enforce_approval_transition() RETURNS trigger AS $$
DECLARE
    prev_unapproved integer;
    decider_role text;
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

    -- A decided row keeps its decider and decision time. Only comments may
    -- change after the decision. Without this check a direct SQL UPDATE could
    -- name a different user as the decider while leaving the decision intact.
    IF OLD.decision IN ('approved', 'rejected', 'changes_requested', 'skipped')
       AND (NEW.decided_by IS DISTINCT FROM OLD.decided_by
            OR NEW.decided_at IS DISTINCT FROM OLD.decided_at) THEN
        RAISE EXCEPTION 'approval % decider and decision time are immutable', OLD.id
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

        IF NEW.decision IN ('approved', 'rejected', 'changes_requested') THEN
            IF NEW.decided_by IS NULL THEN
                RAISE EXCEPTION 'approval % needs decided_by', OLD.id
                    USING ERRCODE = 'check_violation';
            END IF;
            -- Role authority is checked where the decision is written, so the
            -- database refuses a finance user deciding a legal step even when
            -- the API is bypassed.
            SELECT role INTO decider_role FROM users WHERE id = NEW.decided_by;
            IF decider_role IS NULL THEN
                RAISE EXCEPTION 'approval % decider % does not exist', OLD.id, NEW.decided_by
                    USING ERRCODE = 'check_violation';
            END IF;
            IF decider_role <> NEW.required_role AND decider_role <> 'admin' THEN
                RAISE EXCEPTION 'user role % cannot decide % step on approval %',
                    decider_role, NEW.required_role, OLD.id
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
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

DELETE_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION reject_approval_delete() RETURNS trigger AS $$
BEGIN
    -- Contract deletion cascades here after the parent row is gone. That is a
    -- real deletion of the whole record, not a rewrite of one decision.
    IF NOT EXISTS (SELECT 1 FROM contracts WHERE id = OLD.contract_id) THEN
        RETURN OLD;
    END IF;

    RAISE EXCEPTION 'approval % cannot be deleted; resubmission marks the chain superseded',
        OLD.id
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
"""

TRUNCATE_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION reject_approval_truncate() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'approvals cannot be truncated'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
"""

# Restored on downgrade (0016 shape, without the decider-immutability check).
_OLD_TRANSITION_SQL = TRANSITION_FUNCTION_SQL.replace(
    """    -- A decided row keeps its decider and decision time. Only comments may
    -- change after the decision. Without this check a direct SQL UPDATE could
    -- name a different user as the decider while leaving the decision intact.
    IF OLD.decision IN ('approved', 'rejected', 'changes_requested', 'skipped')
       AND (NEW.decided_by IS DISTINCT FROM OLD.decided_by
            OR NEW.decided_at IS DISTINCT FROM OLD.decided_at) THEN
        RAISE EXCEPTION 'approval % decider and decision time are immutable', OLD.id
            USING ERRCODE = 'check_violation';
    END IF;

""",
    "",
)

_OLD_DELETE_SQL = """
CREATE OR REPLACE FUNCTION reject_approval_delete() RETURNS trigger AS $$
BEGIN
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
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute(TRANSITION_FUNCTION_SQL)
    op.execute(DELETE_FUNCTION_SQL)
    op.execute(TRUNCATE_FUNCTION_SQL)
    op.execute("DROP TRIGGER IF EXISTS trg_enforce_approval_truncate ON approvals;")
    op.execute(
        "CREATE TRIGGER trg_enforce_approval_truncate "
        "BEFORE TRUNCATE ON approvals "
        "FOR EACH STATEMENT EXECUTE FUNCTION reject_approval_truncate();"
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute("DROP TRIGGER IF EXISTS trg_enforce_approval_truncate ON approvals;")
    op.execute("DROP FUNCTION IF EXISTS reject_approval_truncate();")
    op.execute(_OLD_DELETE_SQL)
    op.execute(_OLD_TRANSITION_SQL)
