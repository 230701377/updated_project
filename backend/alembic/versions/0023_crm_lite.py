"""Add CRM-lite organizations and contacts, linked to contracts.

Revision ID: 0023_crm_lite
Revises: 0022_template_draft_fields

Additive schema only:
* ``organizations`` - counterparty address book row per company (name, type,
  registration ref, notes, optional external CRM id, synthetic flag).
* ``contacts`` - people at an organization (name, email, phone, title, primary
  flag, optional external CRM id, synthetic flag).
* ``contracts.organization_id`` and ``contracts.primary_contact_id`` - nullable
  links, indexed, ON DELETE SET NULL. Existing contracts stay unlinked.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0023_crm_lite"
down_revision = "0022_template_draft_fields"
branch_labels = None
depends_on = None


def _has_table(name: str) -> bool:
    return name in sa.inspect(op.get_bind()).get_table_names()


def _has_column(table: str, column: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return False
    return column in {col["name"] for col in inspector.get_columns(table)}


def upgrade() -> None:
    if not _has_table("organizations"):
        op.create_table(
            "organizations",
            sa.Column("id", postgresql.UUID(as_uuid=False), primary_key=True, nullable=False),
            sa.Column(
                "company_id",
                postgresql.UUID(as_uuid=False),
                sa.ForeignKey("company_profiles.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("name", sa.String(255), nullable=False),
            sa.Column("type", sa.String(30), nullable=False, server_default="vendor"),
            sa.Column("registration_ref", sa.String(120), nullable=True),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("zoho_external_id", sa.String(120), nullable=True),
            sa.Column("is_synthetic", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("company_id", "name", name="uq_organizations_company_name"),
        )
        op.create_index("ix_organizations_company_id", "organizations", ["company_id"])
        op.create_index("ix_organizations_name", "organizations", ["name"])

    if not _has_table("contacts"):
        op.create_table(
            "contacts",
            sa.Column("id", postgresql.UUID(as_uuid=False), primary_key=True, nullable=False),
            sa.Column(
                "organization_id",
                postgresql.UUID(as_uuid=False),
                sa.ForeignKey("organizations.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("name", sa.String(255), nullable=False),
            sa.Column("email", sa.String(255), nullable=True),
            sa.Column("phone", sa.String(50), nullable=True),
            sa.Column("title", sa.String(120), nullable=True),
            sa.Column("is_primary", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("zoho_external_id", sa.String(120), nullable=True),
            sa.Column("is_synthetic", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_contacts_organization_id", "contacts", ["organization_id"])

    if not _has_column("contracts", "organization_id"):
        op.add_column(
            "contracts",
            sa.Column(
                "organization_id",
                postgresql.UUID(as_uuid=False),
                sa.ForeignKey("organizations.id", ondelete="SET NULL"),
                nullable=True,
            ),
        )
        op.create_index("ix_contracts_organization_id", "contracts", ["organization_id"])
    if not _has_column("contracts", "primary_contact_id"):
        op.add_column(
            "contracts",
            sa.Column(
                "primary_contact_id",
                postgresql.UUID(as_uuid=False),
                sa.ForeignKey("contacts.id", ondelete="SET NULL"),
                nullable=True,
            ),
        )
        op.create_index("ix_contracts_primary_contact_id", "contracts", ["primary_contact_id"])


def downgrade() -> None:
    if _has_column("contracts", "primary_contact_id"):
        op.drop_index("ix_contracts_primary_contact_id", table_name="contracts")
        op.drop_column("contracts", "primary_contact_id")
    if _has_column("contracts", "organization_id"):
        op.drop_index("ix_contracts_organization_id", table_name="contracts")
        op.drop_column("contracts", "organization_id")
    if _has_table("contacts"):
        op.drop_index("ix_contacts_organization_id", table_name="contacts")
        op.drop_table("contacts")
    if _has_table("organizations"):
        op.drop_index("ix_organizations_name", table_name="organizations")
        op.drop_index("ix_organizations_company_id", table_name="organizations")
        op.drop_table("organizations")
