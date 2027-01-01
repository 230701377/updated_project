"""Customer SaaS entities: organizations, profiles and contract assignment.

These extend the existing users/contracts tables with the multi-tenant
customer-portal concepts from the spec:

* customer_organizations — the external company a customer belongs to.
* customer_profiles      — a customer-facing profile record linked to a user.
* Customer assignment is modelled through Contract.owner_id (already scoped
  to contract_user), enriched with an explicit customer_organization_id for
  reporting and tenant grouping. The portal never trusts a customer- or
  org-supplied id; it always derives ownership from the authenticated user.

NO passwords, emails or secrets live here — that stays in Supabase Auth +
the auth provisioning path.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean, Column, DateTime, ForeignKey, Index, Integer, String, Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from app.db.session import Base

_uuid = lambda: str(uuid.uuid4())
_now = lambda: datetime.now(timezone.utc)


class CustomerOrganization(Base):
    __tablename__ = "customer_organizations"

    id = Column(String(36), primary_key=True, default=_uuid)
    organization_name = Column(String(255), nullable=False)
    organization_email_domain = Column(String(255), nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now,
                        nullable=False)

    profiles = relationship(
        "CustomerProfile", back_populates="organization", cascade="all, delete-orphan"
    )


class CustomerProfile(Base):
    __tablename__ = "customer_profiles"

    id = Column(String(36), primary_key=True, default=_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"),
                     nullable=False, unique=True, index=True)
    organization_id = Column(String(36), ForeignKey("customer_organizations.id",
                                                    ondelete="SET NULL"),
                            nullable=True, index=True)
    full_name = Column(String(255), nullable=False)
    email = Column(String(255), nullable=False)
    account_status = Column(String(40), default="active", nullable=False)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now,
                        nullable=False)

    user = relationship("User", uselist=False)
    organization = relationship("CustomerOrganization", back_populates="profiles")
