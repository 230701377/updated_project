"""Audit hardening: append-only enforcement and published chain-head anchors.

Revision ID: 0013_audit_hardening
Revises: 0012_db_enforcement

Reviewer 3 asked for more than a hash chain: an insert-only audit role, a keyed
chain and an external reference point. This migration adds the database half:

* ``audit_anchors`` stores every published chain head (append-only).
* A trigger rejects UPDATE/DELETE/TRUNCATE on ``audit_log`` and
  ``audit_anchors``, so the application role cannot rewrite history even with
  direct SQL. The keyed HMAC (``AUDIT_HMAC_KEY``) is configured in the app.

The triggers are PostgreSQL-only; SQLite test runs are unaffected.
"""
from alembic import op
import sqlalchemy as sa

revision = "0013_audit_hardening"
down_revision = "0012_db_enforcement"
branch_labels = None
depends_on = None


APPEND_ONLY_SQL = """
CREATE OR REPLACE FUNCTION deny_audit_mutation() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'audit records are append-only (% on %)', TG_OP, TG_TABLE_NAME
        USING ERRCODE = 'insufficient_privilege';
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_audit_append_only ON audit_log;
CREATE TRIGGER trg_audit_append_only
    BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION deny_audit_mutation();

DROP TRIGGER IF EXISTS trg_audit_no_truncate ON audit_log;
CREATE TRIGGER trg_audit_no_truncate
    BEFORE TRUNCATE ON audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION deny_audit_mutation();

DROP TRIGGER IF EXISTS trg_audit_anchor_append_only ON audit_anchors;
CREATE TRIGGER trg_audit_anchor_append_only
    BEFORE UPDATE OR DELETE ON audit_anchors
    FOR EACH ROW EXECUTE FUNCTION deny_audit_mutation();

DROP TRIGGER IF EXISTS trg_audit_anchor_no_truncate ON audit_anchors;
CREATE TRIGGER trg_audit_anchor_no_truncate
    BEFORE TRUNCATE ON audit_anchors
    FOR EACH STATEMENT EXECUTE FUNCTION deny_audit_mutation();
"""

DROP_SQL = """
DROP TRIGGER IF EXISTS trg_audit_anchor_no_truncate ON audit_anchors;
DROP TRIGGER IF EXISTS trg_audit_anchor_append_only ON audit_anchors;
DROP TRIGGER IF EXISTS trg_audit_no_truncate ON audit_log;
DROP TRIGGER IF EXISTS trg_audit_append_only ON audit_log;
DROP FUNCTION IF EXISTS deny_audit_mutation();
"""


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    op.create_table(
        "audit_anchors",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("sequence", sa.BigInteger(), nullable=False),
        sa.Column("entry_hash", sa.String(64), nullable=False),
        sa.Column("actor_email", sa.String(255), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
    )
    op.create_index("ix_audit_anchors_sequence", "audit_anchors", ["sequence"])

    op.execute(APPEND_ONLY_SQL)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute(DROP_SQL)
    op.drop_index("ix_audit_anchors_sequence", table_name="audit_anchors")
    op.drop_table("audit_anchors")
