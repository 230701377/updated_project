"""Add structured template fields for deterministic contract drafts.

Revision ID: 0022_template_draft_fields
Revises: 0021_company_profile_role

Additive columns on ``contract_templates``:
* ``template_key`` - stable key matching ``app/templates/contract_templates_v1.json``
  (unique index; existing rows stay NULL until the draft service links them).
* ``company_roles`` - JSONB list of company roles the template supports.
* ``fields_schema`` - JSONB list of form field definitions.
* ``is_synthetic`` - boolean flag for Phase 6 demo data (default false).

No existing column is dropped or renamed.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0022_template_draft_fields"
down_revision = "0021_company_profile_role"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return False
    return column in {col["name"] for col in inspector.get_columns(table)}


def _has_index(table: str, index_name: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return False
    return index_name in {idx["name"] for idx in inspector.get_indexes(table)}


def upgrade() -> None:
    if not _has_column("contract_templates", "template_key"):
        op.add_column(
            "contract_templates",
            sa.Column("template_key", sa.String(80), nullable=True),
        )
        op.create_index(
            "ix_contract_templates_template_key",
            "contract_templates",
            ["template_key"],
            unique=True,
        )
    if not _has_column("contract_templates", "company_roles"):
        op.add_column(
            "contract_templates",
            sa.Column(
                "company_roles",
                postgresql.JSONB,
                nullable=False,
                server_default=sa.text("'[]'::jsonb"),
            ),
        )
    if not _has_column("contract_templates", "fields_schema"):
        op.add_column(
            "contract_templates",
            sa.Column(
                "fields_schema",
                postgresql.JSONB,
                nullable=False,
                server_default=sa.text("'[]'::jsonb"),
            ),
        )
    if not _has_column("contract_templates", "is_synthetic"):
        op.add_column(
            "contract_templates",
            sa.Column(
                "is_synthetic",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
        )


def downgrade() -> None:
    if _has_column("contract_templates", "is_synthetic"):
        op.drop_column("contract_templates", "is_synthetic")
    if _has_column("contract_templates", "fields_schema"):
        op.drop_column("contract_templates", "fields_schema")
    if _has_column("contract_templates", "company_roles"):
        op.drop_column("contract_templates", "company_roles")
    if _has_column("contract_templates", "template_key"):
        if _has_index("contract_templates", "ix_contract_templates_template_key"):
            op.drop_index("ix_contract_templates_template_key", table_name="contract_templates")
        op.drop_column("contract_templates", "template_key")
