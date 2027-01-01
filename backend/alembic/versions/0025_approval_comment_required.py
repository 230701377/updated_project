"""Enforce the mandatory comment for rejection / change request in the database.

Revision ID: 0025_approval_comment_required
Revises: 0024_synthetic_flags

Why this migration exists
-------------------------
The enforcement ablation (Task R1) showed one remaining application-only check:
configuration B (trigger only) allowed ``rejected`` without a comment, because
the comment check lived only in ``engine.decide``. This migration adds that
check to the ``enforce_approval_transition`` trigger function: a row cannot
move to ``rejected`` or ``changes_requested`` unless ``comments`` is non-empty
after trimming whitespace.

The comment column is ``approvals.comments`` (TEXT, nullable). Existing rows
are not touched. SQLite test runs are unchanged.

Downgrade restores the 0019 function body (without the comment check).
"""
from alembic import op

revision = "0025_approval_comment_required"
down_revision = "0024_synthetic_flags"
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

        -- Mandatory comment for rejection and change request (migration 0025).
        -- The application already requires it; this makes the database refuse
        -- the same write when the application layer is bypassed.
        IF NEW.decision IN ('rejected', 'changes_requested')
           AND (NEW.comments IS NULL OR btrim(NEW.comments) = '') THEN
            RAISE EXCEPTION 'approval % needs a non-empty comment for %', OLD.id, NEW.decision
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

# 0019 function body, restored on downgrade (no comment check).
_PREVIOUS_TRANSITION_SQL = TRANSITION_FUNCTION_SQL.replace(
    """        -- Mandatory comment for rejection and change request (migration 0025).
        -- The application already requires it; this makes the database refuse
        -- the same write when the application layer is bypassed.
        IF NEW.decision IN ('rejected', 'changes_requested')
           AND (NEW.comments IS NULL OR btrim(NEW.comments) = '') THEN
            RAISE EXCEPTION 'approval % needs a non-empty comment for %', OLD.id, NEW.decision
                USING ERRCODE = 'check_violation';
        END IF;

""",
    "",
)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute(TRANSITION_FUNCTION_SQL)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute(_PREVIOUS_TRANSITION_SQL)
