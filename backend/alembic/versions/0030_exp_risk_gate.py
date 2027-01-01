"""Experimental database-enforced version binding and risk gate (r10).

Revision ID: 0030_exp_risk_gate
Revises: 0029_exp_ver_bind

Applied to the live ``contracts`` database on 2026-12-30 by
``backend/scripts/r11_live_risk_gate.py`` after a copy test (42/42 tests) and
a pg_dump backup. Existing current approval steps were bound to their
contract's current version in the same rollout.

Rules added (r10):

R1 Version binding: an approval step can be marked approved only when the
   contract version in ``approval_version_bindings`` equals the contract's
   current (highest) version in ``contract_versions``.
R2 Risk gate: the last approval step cannot become approved while the
   contract has an open critical finding (``review_status = 'open'`` and
   ``severity = 'critical'``), unless each such finding has a valid override.
R3 Override rule: an override row must name the finding, name acting user
   with role ``admin`` who is not the contract submitter (``owner_id``,
   falling back to ``uploaded_by_user_id``), and have a non-empty reason.
   Overrides cannot be updated or deleted after insert.
   Each override insert also appends one entry to the hash-chained
   ``audit_log`` in the same transaction (unless the application already
   appended that override entry in the same transaction).

Existing triggers (0012/0014/0015/0017/0019/0025) are not changed.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0030_exp_risk_gate"
down_revision = "0029_exp_ver_bind"
branch_labels = None
depends_on = None


TABLE_SQL = """
CREATE TABLE IF NOT EXISTS risk_gate_overrides (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    finding_id uuid NOT NULL UNIQUE REFERENCES risk_findings(id) ON DELETE RESTRICT,
    contract_id uuid NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
    actor_id uuid NOT NULL REFERENCES users(id),
    reason text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_risk_gate_overrides_contract_id ON risk_gate_overrides (contract_id);
CREATE INDEX IF NOT EXISTS ix_risk_gate_overrides_actor_id ON risk_gate_overrides (actor_id);
"""

FUNCTIONS_SQL = r"""
CREATE OR REPLACE FUNCTION enforce_approval_version_gate() RETURNS trigger AS $$
DECLARE
    bound_version uuid;
    current_version uuid;
    is_last boolean;
    submitter uuid;
    critical_finding record;
    has_override boolean;
BEGIN
    IF (TG_OP = 'INSERT' AND NEW.decision = 'approved')
       OR (TG_OP = 'UPDATE' AND NEW.decision = 'approved'
           AND OLD.decision IS DISTINCT FROM 'approved') THEN

        -- R1: the decided step must be bound to the current contract version.
        SELECT version_id INTO bound_version
          FROM approval_version_bindings
         WHERE approval_id = NEW.id;

        SELECT id INTO current_version
          FROM contract_versions
         WHERE contract_id = NEW.contract_id
         ORDER BY version_number DESC
         LIMIT 1;

        IF current_version IS NULL THEN
            RAISE EXCEPTION 'approval % cannot be approved: contract % has no version',
                NEW.id, NEW.contract_id
                USING ERRCODE = 'check_violation';
        END IF;
        IF bound_version IS NULL THEN
            RAISE EXCEPTION 'approval % cannot be approved: no bound contract version',
                NEW.id
                USING ERRCODE = 'check_violation';
        END IF;
        IF bound_version IS DISTINCT FROM current_version THEN
            RAISE EXCEPTION 'approval % is bound to a stale contract version',
                NEW.id
                USING ERRCODE = 'check_violation';
        END IF;

        -- R2: the last step cannot be approved with an open critical finding
        -- that has no valid override.
        SELECT NOT EXISTS (
            SELECT 1 FROM approvals a
             WHERE a.contract_id = NEW.contract_id
               AND a.superseded_at IS NULL
               AND a.step_index > NEW.step_index
               AND a.id <> NEW.id
        ) INTO is_last;

        IF is_last THEN
            SELECT COALESCE(c.owner_id, c.uploaded_by_user_id) INTO submitter
              FROM contracts c
             WHERE c.id = NEW.contract_id;

            FOR critical_finding IN
                SELECT id
                  FROM risk_findings
                 WHERE contract_id = NEW.contract_id
                   AND severity = 'critical'
                   AND review_status = 'open'
            LOOP
                SELECT EXISTS (
                    SELECT 1
                      FROM risk_gate_overrides o
                      JOIN users u ON u.id = o.actor_id
                     WHERE o.finding_id = critical_finding.id
                       AND o.contract_id = NEW.contract_id
                       AND u.role = 'admin'
                       AND u.id IS DISTINCT FROM submitter
                       AND o.reason IS NOT NULL
                       AND btrim(o.reason) <> ''
                ) INTO has_override;

                IF NOT has_override THEN
                    RAISE EXCEPTION 'approval % blocked: open critical finding % on contract % needs a valid override',
                        NEW.id, critical_finding.id, NEW.contract_id
                        USING ERRCODE = 'check_violation';
                END IF;
            END LOOP;
        END IF;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION enforce_risk_override_insert() RETURNS trigger AS $$
DECLARE
    finding_contract uuid;
    actor_role text;
    submitter uuid;
BEGIN
    SELECT contract_id INTO finding_contract
      FROM risk_findings
     WHERE id = NEW.finding_id;

    IF finding_contract IS NULL THEN
        RAISE EXCEPTION 'override % names a finding that does not exist', NEW.id
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.contract_id IS DISTINCT FROM finding_contract THEN
        RAISE EXCEPTION 'override % contract % does not match finding contract %',
            NEW.id, NEW.contract_id, finding_contract
            USING ERRCODE = 'check_violation';
    END IF;

    SELECT role INTO actor_role FROM users WHERE id = NEW.actor_id;
    IF actor_role IS NULL THEN
        RAISE EXCEPTION 'override % acting user % does not exist', NEW.id, NEW.actor_id
            USING ERRCODE = 'check_violation';
    END IF;
    IF actor_role <> 'admin' THEN
        RAISE EXCEPTION 'override % acting user role % is not authorized', NEW.id, actor_role
            USING ERRCODE = 'insufficient_privilege';
    END IF;

    SELECT COALESCE(c.owner_id, c.uploaded_by_user_id) INTO submitter
      FROM contracts c
     WHERE c.id = NEW.contract_id;
    IF submitter IS NOT NULL AND NEW.actor_id = submitter THEN
        RAISE EXCEPTION 'override % acting user is the contract submitter', NEW.id
            USING ERRCODE = 'insufficient_privilege';
    END IF;

    IF NEW.reason IS NULL OR btrim(NEW.reason) = '' THEN
        RAISE EXCEPTION 'override % needs a non-empty reason', NEW.id
            USING ERRCODE = 'check_violation';
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION enforce_risk_override_immutable() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'risk overrides are append-only (attempted % on %)', TG_OP, OLD.id
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION r10_json_escape(t text) RETURNS text AS $$
BEGIN
    IF t IS NULL THEN
        RETURN '';
    END IF;
    t := replace(t, '\', '\\');
    t := replace(t, '"', '\"');
    t := replace(t, chr(10), '\n');
    t := replace(t, chr(13), '\r');
    t := replace(t, chr(9), '\t');
    RETURN t;
END;
$$ LANGUAGE plpgsql IMMUTABLE;

CREATE OR REPLACE FUNCTION append_risk_override_audit() RETURNS trigger AS $$
DECLARE
    ts timestamptz;
    ts_text text;
    us_text text;
    seq bigint;
    prev_hash text;
    actor_email text;
    canonical_payload text;
    payload_json jsonb;
    blob text;
    digest text;
    action_name text := 'risk_override.created';
    resource_type_name text := 'risk_finding';
    resource_id_text text;
BEGIN
    -- The application path may already append this override entry in the
    -- same transaction. Do not write a duplicate.
    IF EXISTS (
        SELECT 1 FROM audit_log
         WHERE action = action_name
           AND payload->>'override_id' = NEW.id::text
    ) THEN
        RETURN NEW;
    END IF;

    PERFORM pg_advisory_xact_lock(1129074241);  -- same key as app chain append

    SELECT COALESCE(max(sequence), 0) + 1 INTO seq FROM audit_log;
    SELECT entry_hash INTO prev_hash
      FROM audit_log
     ORDER BY sequence DESC
     LIMIT 1;
    IF prev_hash IS NULL THEN
        prev_hash := repeat('0', 64);
    END IF;

    SELECT email INTO actor_email FROM users WHERE id = NEW.actor_id;

    payload_json := jsonb_build_object(
        'actor_id', NEW.actor_id::text,
        'contract_id', NEW.contract_id::text,
        'finding_id', NEW.finding_id::text,
        'override_id', NEW.id::text,
        'reason', NEW.reason
    );
    canonical_payload := format(
        '{"actor_id":"%s","contract_id":"%s","finding_id":"%s","override_id":"%s","reason":"%s"}',
        r10_json_escape(NEW.actor_id::text),
        r10_json_escape(NEW.contract_id::text),
        r10_json_escape(NEW.finding_id::text),
        r10_json_escape(NEW.id::text),
        r10_json_escape(NEW.reason)
    );

    ts := clock_timestamp();
    ts_text := to_char(ts AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS');
    us_text := to_char(ts AT TIME ZONE 'UTC', 'US');
    IF us_text = '000000' THEN
        ts_text := ts_text || '+00:00';
    ELSE
        ts_text := ts_text || '.' || us_text || '+00:00';
    END IF;

    resource_id_text := NEW.finding_id::text;
    blob := seq::text || '|' || ts_text || '|' || NEW.actor_id::text || '|'
            || COALESCE(actor_email, '') || '|' || action_name || '|'
            || resource_type_name || '|' || resource_id_text || '|'
            || canonical_payload || '|' || prev_hash;
    digest := encode(sha256(convert_to(blob, 'UTF8')), 'hex');

    INSERT INTO audit_log (
        sequence, timestamp, actor_id, actor_email, action, resource_type,
        resource_id, payload, previous_hash, entry_hash
    ) VALUES (
        seq, ts, NEW.actor_id, actor_email, action_name, resource_type_name,
        resource_id_text, payload_json, prev_hash, digest
    );

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

TRIGGERS_SQL = """
DROP TRIGGER IF EXISTS trg_enforce_approval_version_gate ON approvals;
CREATE TRIGGER trg_enforce_approval_version_gate
    BEFORE INSERT OR UPDATE ON approvals
    FOR EACH ROW EXECUTE FUNCTION enforce_approval_version_gate();

DROP TRIGGER IF EXISTS trg_enforce_risk_override_insert ON risk_gate_overrides;
CREATE TRIGGER trg_enforce_risk_override_insert
    BEFORE INSERT ON risk_gate_overrides
    FOR EACH ROW EXECUTE FUNCTION enforce_risk_override_insert();

DROP TRIGGER IF EXISTS trg_enforce_risk_override_immutable ON risk_gate_overrides;
CREATE TRIGGER trg_enforce_risk_override_immutable
    BEFORE UPDATE OR DELETE ON risk_gate_overrides
    FOR EACH ROW EXECUTE FUNCTION enforce_risk_override_immutable();

DROP TRIGGER IF EXISTS trg_append_risk_override_audit ON risk_gate_overrides;
CREATE TRIGGER trg_append_risk_override_audit
    AFTER INSERT ON risk_gate_overrides
    FOR EACH ROW EXECUTE FUNCTION append_risk_override_audit();
"""


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute(TABLE_SQL)
    op.execute(FUNCTIONS_SQL)
    op.execute(TRIGGERS_SQL)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute("DROP TRIGGER IF EXISTS trg_append_risk_override_audit ON risk_gate_overrides;")
    op.execute("DROP TRIGGER IF EXISTS trg_enforce_risk_override_immutable ON risk_gate_overrides;")
    op.execute("DROP TRIGGER IF EXISTS trg_enforce_risk_override_insert ON risk_gate_overrides;")
    op.execute("DROP TRIGGER IF EXISTS trg_enforce_approval_version_gate ON approvals;")
    op.execute("DROP FUNCTION IF EXISTS append_risk_override_audit();")
    op.execute("DROP FUNCTION IF EXISTS r10_json_escape(text);")
    op.execute("DROP FUNCTION IF EXISTS enforce_risk_override_immutable();")
    op.execute("DROP FUNCTION IF EXISTS enforce_risk_override_insert();")
    op.execute("DROP FUNCTION IF EXISTS enforce_approval_version_gate();")
    op.execute("DROP TABLE IF EXISTS risk_gate_overrides;")
