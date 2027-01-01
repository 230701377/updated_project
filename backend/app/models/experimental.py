"""Experimental model for approval-to-version binding.

This table exists only in disposable experiment databases (migration 0029).
The served application never queries it, so adding this model does not change
any existing query or the live database.
"""
from datetime import datetime, timezone
from sqlalchemy import Column, String, Integer, DateTime, ForeignKey, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID

from app.db.session import Base


def _uuid():
    import uuid
    return str(uuid.uuid4())


def _now():
    return datetime.now(timezone.utc)


class ApprovalVersionBinding(Base):
    __tablename__ = "approval_version_bindings"

    id = Column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    approval_id = Column(UUID(as_uuid=False), ForeignKey("approvals.id", ondelete="CASCADE"),
                         nullable=False, index=True)
    contract_id = Column(UUID(as_uuid=False), ForeignKey("contracts.id", ondelete="CASCADE"),
                         nullable=False, index=True)
    version_id = Column(UUID(as_uuid=False), ForeignKey("contract_versions.id", ondelete="CASCADE"),
                        nullable=False, index=True)
    version_number = Column(Integer, nullable=False)
    version_sha256 = Column(String(64), nullable=False)
    bound_at = Column(DateTime(timezone=True), default=_now, nullable=False)

    __table_args__ = (
        UniqueConstraint("approval_id", name="uq_approval_version_binding_approval"),
    )


class RiskGateOverride(Base):
    """Experimental r10 override row (migration 0030, disposable DBs only)."""
    __tablename__ = "risk_gate_overrides"

    id = Column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    finding_id = Column(UUID(as_uuid=False), ForeignKey("risk_findings.id", ondelete="RESTRICT"),
                        nullable=False, unique=True, index=True)
    contract_id = Column(UUID(as_uuid=False), ForeignKey("contracts.id", ondelete="CASCADE"),
                         nullable=False, index=True)
    actor_id = Column(UUID(as_uuid=False), ForeignKey("users.id"), nullable=False, index=True)
    reason = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)
