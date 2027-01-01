import uuid
from datetime import datetime, timezone
from sqlalchemy import (
    Column, String, Integer, Text, DateTime, Boolean, ForeignKey,
    UniqueConstraint, Index, Enum as SAEnum, Float, JSON, BigInteger, LargeBinary
)
from sqlalchemy.dialects.postgresql import UUID, JSONB, TSVECTOR
from sqlalchemy.orm import relationship
from pgvector.sqlalchemy import Vector
import enum

from app.db.session import Base


def _uuid():
    return str(uuid.uuid4())


def _now():
    return datetime.now(timezone.utc)


class ContractStatus(str, enum.Enum):
    DRAFT = "draft"
    IN_REVIEW = "in_review"
    APPROVED = "approved"
    ACTIVE = "active"
    EXPIRED = "expired"
    RENEWED = "renewed"
    TERMINATED = "terminated"
    ARCHIVED = "archived"
    REJECTED = "rejected"


class ContractType(str, enum.Enum):
    NDA = "nda"
    MSA = "msa"
    SOW = "sow"
    VENDOR = "vendor"
    EMPLOYMENT = "employment"
    LEASE = "lease"
    LICENSE = "license"
    PARTNERSHIP = "partnership"
    SERVICE = "service"
    OTHER = "other"


class ApprovalDecision(str, enum.Enum):
    NOT_STARTED = "not_started"
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CHANGES_REQUESTED = "changes_requested"
    DELEGATED = "delegated"
    SKIPPED = "skipped"


class RiskLevel(str, enum.Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class CompanyProfile(Base):
    __tablename__ = "company_profiles"
    id = Column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    name = Column(String(255), nullable=False)
    industry = Column(String(255), nullable=True)
    # supplier | service_provider | customer | purchaser. A data attribute only:
    # it never grants or denies login or route access.
    default_role = Column(String(30), nullable=False, default="supplier")
    settings = Column(JSONB, default=dict, nullable=False)
    is_synthetic = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)


class Organization(Base):
    """CRM-lite counterparty organization. One row belongs to one company."""
    __tablename__ = "organizations"
    id = Column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    company_id = Column(UUID(as_uuid=False), ForeignKey("company_profiles.id", ondelete="SET NULL"),
                        nullable=True, index=True)
    name = Column(String(255), nullable=False, index=True)
    # customer | supplier | vendor | partner
    type = Column(String(30), nullable=False, default="vendor")
    registration_ref = Column(String(120), nullable=True)
    notes = Column(Text, nullable=True)
    zoho_external_id = Column(String(120), nullable=True)
    is_synthetic = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)

    contacts = relationship("Contact", back_populates="organization",
                            cascade="all,delete-orphan", order_by="Contact.name")

    __table_args__ = (
        UniqueConstraint("company_id", "name", name="uq_organizations_company_name"),
    )


class Contact(Base):
    """A person at a counterparty organization (CRM-lite)."""
    __tablename__ = "contacts"
    id = Column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    organization_id = Column(UUID(as_uuid=False), ForeignKey("organizations.id", ondelete="CASCADE"),
                             nullable=False, index=True)
    name = Column(String(255), nullable=False)
    email = Column(String(255), nullable=True)
    phone = Column(String(50), nullable=True)
    title = Column(String(120), nullable=True)
    is_primary = Column(Boolean, default=False, nullable=False)
    zoho_external_id = Column(String(120), nullable=True)
    is_synthetic = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)

    organization = relationship("Organization", back_populates="contacts")


class User(Base):
    __tablename__ = "users"
    id = Column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    auth_user_id = Column(String(255), unique=True, nullable=True, index=True)
    email = Column(String(255), unique=True, nullable=False, index=True)
    full_name = Column(String(255), nullable=False)
    hashed_password = Column(String(255), nullable=False)
    role = Column(String(50), nullable=False)
    company_id = Column(UUID(as_uuid=False), ForeignKey("company_profiles.id", ondelete="SET NULL"),
                        nullable=True, index=True)
    department = Column(String(120))
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)


class Contract(Base):
    __tablename__ = "contracts"
    id = Column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    title = Column(String(500), nullable=False, index=True)
    contract_number = Column(String(120), unique=True, nullable=False, index=True)
    contract_type = Column(String(50), nullable=False)
    # Human name of the contract user the contract is raised for (Admin entry).
    # Kept separate from owner_id / owner_name: it never replaces the logged-in
    # identity or the assigned owner account.
    contract_user_name = Column(String(255), nullable=True)
    # Admin-entered email of the contract user. The assignment is resolved to
    # the registered account by this email, never by the name alone.
    contract_user_email = Column(String(255), nullable=True, index=True)
    # Who performed the upload / provisioning. Normally the Admin acting on
    # behalf of a Contract User, and therefore a different person from
    # ``assigned_user_id``.
    uploaded_by_user_id = Column(UUID(as_uuid=False), ForeignKey("users.id"),
                                 nullable=True, index=True)
    # The user the contract is assigned to. Kept in sync with ``owner_id`` (the
    # single source of truth for existing ownership queries) so the assigned
    # identity survives even if the legacy column is absent from older rows.
    assigned_user_id = Column(UUID(as_uuid=False), ForeignKey("users.id"),
                              nullable=True, index=True)
    # ML contract-type classification. ``contract_type`` above is the
    # user-confirmed value; these columns keep the model's prediction and its
    # provenance so the two can never be confused.
    predicted_contract_type = Column(String(50), nullable=True)
    ml_confidence = Column(Float, nullable=True)
    ml_model_version = Column(String(64), nullable=True)
    ml_classified_at = Column(DateTime(timezone=True), nullable=True)
    status = Column(String(50), default=ContractStatus.DRAFT.value, nullable=False, index=True)
    # Lifecycle tracking dimensions. They are kept separate from ``status`` so
    # the Amazon-style tracker can report document, AI and approval progress
    # independently without overloading a single status column. Every value is
    # written by the tracking service only after the underlying operation
    # actually succeeded.
    lifecycle_status = Column(String(50), default="uploaded", nullable=False, index=True)
    analysis_status = Column(String(40), default="pending", nullable=False, index=True)
    approval_status = Column(String(40), default="not_submitted", nullable=False, index=True)
    current_approval_level = Column(Integer, nullable=True)
    deleted_at = Column(DateTime(timezone=True), nullable=True, index=True)
    counterparty = Column(String(255), index=True)
    # Phase 2: owning company and our role in this deal.
    company_id = Column(UUID(as_uuid=False), ForeignKey("company_profiles.id", ondelete="SET NULL"),
                        nullable=True, index=True)
    company_role = Column(String(30), nullable=True)
    # Nullable only while an assignment is pending: an Admin may provision a
    # contract for an email that has not registered yet, in which case the
    # uploader is the custodian (uploaded_by_user_id) rather than the owner.
    # resolve_pending_assignments() fills this in on registration.
    owner_id = Column(UUID(as_uuid=False), ForeignKey("users.id"), nullable=True, index=True)
    department = Column(String(120))
    value_amount = Column(Float)
    value_currency = Column(String(10), default="INR")
    effective_date = Column(DateTime(timezone=True))
    expiration_date = Column(DateTime(timezone=True), index=True)
    auto_renew = Column(Boolean, default=False)
    renewal_notice_days = Column(Integer, default=60)
    tags = Column(JSONB, default=list)
    description = Column(Text)
    parent_contract_id = Column(UUID(as_uuid=False), ForeignKey("contracts.id"), nullable=True)
    template_id = Column(UUID(as_uuid=False), ForeignKey("contract_templates.id"), nullable=True)
    # Phase 4: CRM-lite links. Nullable; existing contracts stay unlinked.
    organization_id = Column(UUID(as_uuid=False), ForeignKey("organizations.id", ondelete="SET NULL"),
                             nullable=True, index=True)
    primary_contact_id = Column(UUID(as_uuid=False), ForeignKey("contacts.id", ondelete="SET NULL"),
                                nullable=True, index=True)
    risk_score = Column(Float, default=0.0)
    risk_level = Column(String(20), default=RiskLevel.LOW.value)
    is_amendment = Column(Boolean, default=False)
    # Phase 6: true only for synthetic demo rows created by the demo seed.
    is_synthetic = Column(Boolean, default=False, nullable=False)
    processing_status = Column(String(50), default="COMPLETED", nullable=False, index=True)
    processing_step = Column(String(100), default="Completed")
    processing_progress = Column(Integer, default=100)
    processing_error = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)

    versions = relationship("ContractVersion", back_populates="contract",
                            cascade="all,delete-orphan", order_by="ContractVersion.version_number.desc()")
    clauses = relationship("Clause", back_populates="contract",
                           cascade="all,delete-orphan")
    risks = relationship("RiskFinding", back_populates="contract",
                         cascade="all,delete-orphan")
    obligations = relationship("Obligation", back_populates="contract",
                               cascade="all,delete-orphan")
    approvals = relationship("Approval", back_populates="contract",
                             cascade="all,delete-orphan")
    metadata_records = relationship("ContractMetadata", back_populates="contract",
                                    cascade="all,delete-orphan", uselist=False)
    # The owning user. Assigned to the actor on creation, or explicitly by an
    # Admin when provisioning a contract on behalf of a Contract User.
    owner = relationship("User", foreign_keys=[owner_id], lazy="joined")
    organization = relationship("Organization", foreign_keys=[organization_id], lazy="joined")
    primary_contact = relationship("Contact", foreign_keys=[primary_contact_id], lazy="joined")


class ContractVersion(Base):
    __tablename__ = "contract_versions"
    id = Column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    contract_id = Column(UUID(as_uuid=False), ForeignKey("contracts.id", ondelete="CASCADE"),
                         nullable=False, index=True)
    version_number = Column(Integer, nullable=False)
    version_label = Column(String(80), default="")
    storage_key = Column(String(500), nullable=False)
    original_filename = Column(String(500))
    mime_type = Column(String(120))
    size_bytes = Column(BigInteger)
    sha256_hash = Column(String(64), nullable=False, index=True)
    page_count = Column(Integer)
    content_text = Column(Text)
    content_tsv = Column(TSVECTOR)
    embedding = Column(Vector(384))
    change_summary = Column(Text)
    risk_delta = Column(Float, default=0.0)
    created_by = Column(UUID(as_uuid=False), ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False, index=True)

    contract = relationship("Contract", back_populates="versions")
    creator = relationship("User")

    __table_args__ = (
        UniqueConstraint("contract_id", "version_number", name="uq_contract_version"),
        Index("ix_contract_versions_contract_created", "contract_id", "created_at"),
    )


class ContractMetadata(Base):
    __tablename__ = "contract_metadata"
    id = Column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    contract_id = Column(UUID(as_uuid=False), ForeignKey("contracts.id", ondelete="CASCADE"),
                         nullable=False, unique=True)
    effective_date = Column(DateTime(timezone=True))
    expiration_date = Column(DateTime(timezone=True))
    governing_law = Column(String(255))
    payment_terms = Column(String(255))
    termination_notice_days = Column(Integer)
    liability_cap = Column(String(255))
    signatories = Column(JSONB, default=list)
    extracted_at = Column(DateTime(timezone=True), default=_now)
    extractor_version = Column(String(50), default="heuristic-1.0")

    contract = relationship("Contract", back_populates="metadata_records")


class Clause(Base):
    __tablename__ = "clauses"
    id = Column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    contract_id = Column(UUID(as_uuid=False), ForeignKey("contracts.id", ondelete="CASCADE"),
                         nullable=False, index=True)
    version_id = Column(UUID(as_uuid=False), ForeignKey("contract_versions.id", ondelete="CASCADE"),
                         nullable=False, index=True)
    clause_number = Column(String(50))
    heading = Column(String(500))
    body = Column(Text, nullable=False)
    category = Column(String(80), index=True)
    confidence = Column(Float, default=0.0)
    page_number = Column(Integer)
    start_offset = Column(Integer)
    end_offset = Column(Integer)
    risk_level = Column(String(20), default=RiskLevel.LOW.value)
    # How the category was produced and whether a human should look at it.
    # ``classification_source`` is one of: ml | hybrid | prototype | human.
    # It is kept beside ``confidence`` so a reviewer can tell a model label from
    # a person's correction, and risk severity is never derived from it.
    classification_source = Column(String(30), default="prototype")
    needs_review = Column(Boolean, default=False)
    embedding = Column(Vector(384))
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)

    contract = relationship("Contract", back_populates="clauses")


class RiskFinding(Base):
    __tablename__ = "risk_findings"
    id = Column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    contract_id = Column(UUID(as_uuid=False), ForeignKey("contracts.id", ondelete="CASCADE"),
                         nullable=False, index=True)
    version_id = Column(UUID(as_uuid=False), ForeignKey("contract_versions.id", ondelete="CASCADE"),
                         nullable=False, index=True)
    clause_id = Column(UUID(as_uuid=False), ForeignKey("clauses.id", ondelete="SET NULL"),
                       nullable=True)
    finding_type = Column(String(80), nullable=False, index=True)
    severity = Column(String(20), nullable=False, index=True)
    score_rule = Column(Float, default=0.0)
    score_nlp = Column(Float, default=0.0)
    score_llm = Column(Float, default=0.0)
    score_total = Column(Float, default=0.0)
    title = Column(String(500), nullable=False)
    description = Column(Text, nullable=False)
    evidence = Column(Text)
    recommendation = Column(Text)
    source_excerpt = Column(Text)
    source_page = Column(Integer)
    detector_version = Column(String(50), default="hybrid-1.0")
    # Evidence strength (0-1) of the detector that produced this finding. Kept
    # separate from ``severity``: severity is the legal consequence if the
    # clause stands, confidence is how sure the detector is that it read the
    # clause correctly. The two are never multiplied or conflated.
    confidence = Column(Float, default=0.0)
    # Phase 1: where the finding came from and its three reviewer blocks.
    # finding_source is model_prediction | policy_violation | rule_match.
    finding_source = Column(String(30), default="rule_match", nullable=False)
    policy_id = Column(UUID(as_uuid=False), ForeignKey("risk_playbook_policies.id", ondelete="SET NULL"),
                       nullable=True)
    policy_key = Column(String(20), nullable=True)
    clause_evidence = Column(JSONB, nullable=True)
    business_impact = Column(Text, nullable=True)
    mitigation = Column(Text, nullable=True)
    mitigation_steps = Column(JSONB, nullable=True)
    alternative_wording = Column(Text, nullable=True)
    wording_disclaimer = Column(String(120), default="Draft, for legal review", nullable=False)
    viewpoint_role = Column(String(30), nullable=True)
    # open | confirmed | dismissed | corrected | accepted | escalated -- the human review state.
    review_status = Column(String(30), default="open", nullable=False, index=True)
    reviewer_comment = Column(Text)
    reviewed_by = Column(UUID(as_uuid=False), ForeignKey("users.id"), nullable=True)
    reviewed_at = Column(DateTime(timezone=True))
    # Set when a reviewer corrected the category/severity, so retraining can
    # use the human label rather than the model's.
    original_finding_type = Column(String(120), nullable=True)
    original_severity = Column(String(20), nullable=True)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)

    contract = relationship("Contract", back_populates="risks")


class RiskPlaybookPolicy(Base):
    """One organisation-specific contracting policy.

    ``requirement`` is one of ``required`` (the clause must exist),
    ``recommended`` (it should exist) or ``prohibited_terms`` (no clause may
    match ``prohibited_patterns``). ``applies_to_types`` empty means every
    contract type.
    """
    __tablename__ = "risk_playbook_policies"
    id = Column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    name = Column(String(200), nullable=False, unique=True)
    clause_category = Column(String(80), nullable=False, index=True)
    requirement = Column(String(30), nullable=False, default="required")
    applies_to_types = Column(JSONB, default=list)
    prohibited_patterns = Column(JSONB, default=list)
    severity = Column(String(20), default="medium")
    guidance = Column(Text)
    is_active = Column(Boolean, default=True, nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)


class AnalysisFeedback(Base):
    """A human correction of a model output, stored for controlled retraining.

    One row per correction. ``kind`` is ``clause_category`` or ``risk_finding``.
    Nothing in this table changes model behaviour on its own: the application
    applies the correction to the current record, and the rows are exported as
    training data only through the explicit export endpoint/script.
    """
    __tablename__ = "analysis_feedback"
    id = Column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    contract_id = Column(UUID(as_uuid=False), ForeignKey("contracts.id", ondelete="CASCADE"),
                         nullable=False, index=True)
    version_id = Column(UUID(as_uuid=False), ForeignKey("contract_versions.id", ondelete="CASCADE"),
                        nullable=True)
    clause_id = Column(UUID(as_uuid=False), ForeignKey("clauses.id", ondelete="SET NULL"),
                       nullable=True)
    finding_id = Column(UUID(as_uuid=False), ForeignKey("risk_findings.id", ondelete="SET NULL"),
                        nullable=True)
    kind = Column(String(30), nullable=False, index=True)
    model_value = Column(String(120))
    model_confidence = Column(Float)
    corrected_value = Column(String(120))
    corrected_severity = Column(String(20))
    comment = Column(Text)
    status = Column(String(20), default="applied", nullable=False)
    used_in_training = Column(Boolean, default=False, nullable=False, index=True)
    created_by = Column(UUID(as_uuid=False), ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False, index=True)

    contract = relationship("Contract")
    reviewer = relationship("User")


class ApprovalWorkflow(Base):
    __tablename__ = "approval_workflows"
    id = Column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    name = Column(String(200), nullable=False, unique=True)
    description = Column(Text)
    definition = Column(JSONB, nullable=False)
    is_default = Column(Boolean, default=False)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)


class Approval(Base):
    __tablename__ = "approvals"
    id = Column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    contract_id = Column(UUID(as_uuid=False), ForeignKey("contracts.id", ondelete="CASCADE"),
                         nullable=False, index=True)
    workflow_id = Column(UUID(as_uuid=False), ForeignKey("approval_workflows.id"),
                         nullable=False)
    step_index = Column(Integer, nullable=False)
    step_name = Column(String(200), nullable=False)
    required_role = Column(String(50), nullable=False)
    assignee_id = Column(UUID(as_uuid=False), ForeignKey("users.id"), nullable=True)
    decision = Column(String(40), default=ApprovalDecision.PENDING.value, nullable=False)
    comments = Column(Text)
    sla_hours = Column(Integer, default=48)
    due_at = Column(DateTime(timezone=True), nullable=False, index=True)
    decided_at = Column(DateTime(timezone=True))
    # Phase 6: marks approval rows created for synthetic demo scenarios.
    is_synthetic = Column(Boolean, default=False, nullable=False)
    # Who recorded the decision. Nullable only for rows written before migration
    # 0015: the decider of an old row is not recoverable and is not guessed.
    # The partial unique index uq_approvals_contract_decider keeps one person to
    # one decision per contract.
    decided_by = Column(UUID(as_uuid=False), ForeignKey("users.id", ondelete="SET NULL"),
                        nullable=True, index=True)
    # Resubmission keeps the old chain instead of deleting it. Every query that
    # reads the current chain filters ``superseded_at IS NULL``; the partial
    # unique index uq_approvals_current_step enforces one current row per step.
    superseded_at = Column(DateTime(timezone=True), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)

    contract = relationship("Contract", back_populates="approvals")
    # Two foreign keys point at users now, so each relationship names its column.
    assignee = relationship("User", foreign_keys=[assignee_id])
    decider = relationship("User", foreign_keys=[decided_by])
    workflow = relationship("ApprovalWorkflow")


class Obligation(Base):
    __tablename__ = "obligations"
    id = Column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    contract_id = Column(UUID(as_uuid=False), ForeignKey("contracts.id", ondelete="CASCADE"),
                         nullable=False, index=True)
    title = Column(String(500), nullable=False)
    description = Column(Text, nullable=False)
    owner_id = Column(UUID(as_uuid=False), ForeignKey("users.id"), nullable=True, index=True)
    responsible_role = Column(String(50))
    due_date = Column(DateTime(timezone=True), index=True)
    cadence = Column(String(50))
    status = Column(String(40), default="open", index=True)
    priority = Column(String(20), default="medium")
    recurrence_count = Column(Integer, default=0)
    last_completed_at = Column(DateTime(timezone=True))
    # UX pass: recurrence, payment milestone and breach reminder state.
    recurrence_interval = Column(String(20), nullable=True)
    payment_amount = Column(Float, nullable=True)
    payment_currency = Column(String(8), nullable=True)
    is_payment_milestone = Column(Boolean, default=False, nullable=False)
    breach_notified_at = Column(DateTime(timezone=True), nullable=True)
    source_clause_id = Column(UUID(as_uuid=False), ForeignKey("clauses.id", ondelete="SET NULL"),
                              nullable=True)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)

    contract = relationship("Contract", back_populates="obligations")
    owner = relationship("User")

    @property
    def owner_name(self):
        if self.owner is None:
            return None
        return self.owner.full_name or self.owner.email


class ApprovalDelegation(Base):
    """Temporary approval substitute (out-of-office delegation).

    Delegator and delegatee must share the same approval role. This keeps the
    database decider-role trigger, separation of duties and version binding
    fully in force for every decision the substitute makes.
    """
    __tablename__ = "approval_delegations"
    id = Column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    delegator_id = Column(UUID(as_uuid=False), ForeignKey("users.id", ondelete="CASCADE"),
                          nullable=False, index=True)
    delegatee_id = Column(UUID(as_uuid=False), ForeignKey("users.id", ondelete="CASCADE"),
                          nullable=False, index=True)
    reason = Column(Text, nullable=True)
    starts_at = Column(DateTime(timezone=True), nullable=True)
    ends_at = Column(DateTime(timezone=True), nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)
    created_by = Column(UUID(as_uuid=False), ForeignKey("users.id", ondelete="SET NULL"),
                        nullable=True)
    reassigned_approval_ids = Column(JSON, default=list)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)

    delegator = relationship("User", foreign_keys=[delegator_id])
    delegatee = relationship("User", foreign_keys=[delegatee_id])


class ContractTemplate(Base):
    __tablename__ = "contract_templates"
    id = Column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    name = Column(String(200), nullable=False, unique=True)
    contract_type = Column(String(50), nullable=False)
    body = Column(Text, nullable=False)
    required_clauses = Column(JSONB, default=list)
    recommended_clauses = Column(JSONB, default=list)
    description = Column(Text)
    # Phase 3: structured draft template link and form schema. ``template_key``
    # matches app/templates/contract_templates_v1.json; earlier rows stay NULL
    # until the draft service links them by name.
    template_key = Column(String(80), nullable=True, unique=True, index=True)
    company_roles = Column(JSONB, default=list)
    fields_schema = Column(JSONB, default=list)
    is_synthetic = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id = Column(BigInteger, primary_key=True, autoincrement=True)
    sequence = Column(BigInteger, nullable=False, index=True)
    timestamp = Column(DateTime(timezone=True), default=_now, nullable=False)
    actor_id = Column(UUID(as_uuid=False), ForeignKey("users.id"), nullable=True, index=True)
    actor_email = Column(String(255))
    action = Column(String(80), nullable=False, index=True)
    resource_type = Column(String(80), index=True)
    resource_id = Column(String(80), index=True)
    ip_address = Column(String(64))
    user_agent = Column(String(500))
    payload = Column(JSONB, default=dict)
    previous_hash = Column(String(64))
    entry_hash = Column(String(64), nullable=False, index=True)


class AuditAnchor(Base):
    """A published copy of the audit chain head.

    Rows are append-only. Keeping the head outside the audit table (and, in
    deployment, outside the database) means a rewrite of the chain is visible:
    the entry at ``sequence`` no longer hashes to ``entry_hash``.
    """
    __tablename__ = "audit_anchors"
    id = Column(BigInteger, primary_key=True, autoincrement=True)
    sequence = Column(BigInteger, nullable=False, index=True)
    entry_hash = Column(String(64), nullable=False)
    actor_email = Column(String(255))
    note = Column(Text)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)


class RevokedToken(Base):
    """Revoked JWT id (logout). One row per revoked token until its expiry."""
    __tablename__ = "revoked_tokens"
    jti = Column(String(64), primary_key=True)
    actor_id = Column(String(64), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)
    revoked_at = Column(DateTime(timezone=True), default=_now, nullable=False)


class Notification(Base):
    __tablename__ = "notifications"
    id = Column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    user_id = Column(UUID(as_uuid=False), ForeignKey("users.id", ondelete="CASCADE"),
                     nullable=False, index=True)
    contract_id = Column(UUID(as_uuid=False), ForeignKey("contracts.id", ondelete="CASCADE"),
                         nullable=True, index=True)
    # Machine-readable category used for filtering and icons, e.g.
    # contract_assigned, ai_analysis_completed, approval_rejected.
    notification_type = Column(String(60), default="system", nullable=False)
    title = Column(String(500), nullable=False)
    # ``description`` is the tracking-era name; ``body`` is retained for every
    # existing notification writer and reader.
    description = Column(Text)
    body = Column(Text)
    level = Column(String(20), default="info")
    link = Column(String(500))
    is_read = Column(Boolean, default=False, index=True)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False, index=True)


class QASession(Base):
    __tablename__ = "qa_sessions"
    id = Column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    user_id = Column(UUID(as_uuid=False), ForeignKey("users.id"), nullable=False)
    question = Column(Text, nullable=False)
    answer = Column(Text)
    sources = Column(JSONB, default=list)
    contract_ids = Column(JSONB, default=list)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)


class ContractTrackingEvent(Base):
    """Append-only lifecycle history for the live contract tracker.

    One row per real lifecycle operation (upload, analysis stage, approval
    decision, version upload, activation, renewal, ...). Rows are never
    updated or deleted, which is what lets the tracker show an Amazon-style
    timeline that cannot be rewritten by later workflow changes.
    """
    __tablename__ = "contract_tracking_events"
    id = Column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    contract_id = Column(UUID(as_uuid=False), ForeignKey("contracts.id", ondelete="CASCADE"),
                         nullable=False, index=True)
    assigned_user_id = Column(UUID(as_uuid=False), ForeignKey("users.id"),
                              nullable=True, index=True)
    event_type = Column(String(60), nullable=False, index=True)
    # Canonical tracker stage this event completes or activates.
    stage = Column(String(60), nullable=True, index=True)
    previous_status = Column(String(50), nullable=True)
    new_status = Column(String(50), nullable=True)
    event_description = Column(Text)
    performed_by = Column(UUID(as_uuid=False), ForeignKey("users.id"), nullable=True)
    performed_by_name = Column(String(255), nullable=True)
    performed_by_role = Column(String(50), nullable=True)
    department = Column(String(120), nullable=True)
    comments = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False, index=True)

    contract = relationship("Contract")
    actor = relationship("User", foreign_keys=[performed_by])

    __table_args__ = (
        Index("ix_tracking_contract_created", "contract_id", "created_at"),
    )


class ContractStatusHistory(Base):
    __tablename__ = "contract_status_history"
    id = Column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    contract_id = Column(UUID(as_uuid=False), ForeignKey("contracts.id", ondelete="CASCADE"),
                         nullable=False, index=True)
    old_status = Column(String(50), nullable=True)
    new_status = Column(String(50), nullable=False, index=True)
    changed_by = Column(UUID(as_uuid=False), ForeignKey("users.id"), nullable=True)
    reason = Column(Text, nullable=True)
    changed_at = Column(DateTime(timezone=True), default=_now, nullable=False, index=True)

    contract = relationship("Contract")
    user = relationship("User")


class ContractRoleReview(Base):
    """The current role-specific review recorded against a contract.

    One row per (contract, role): the reviewer sees the latest packet and
    decision, while the audit hash chain keeps every earlier submission.
    """
    __tablename__ = "contract_role_reviews"
    id = Column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    contract_id = Column(UUID(as_uuid=False), ForeignKey("contracts.id", ondelete="CASCADE"),
                         nullable=False, index=True)
    role = Column(String(50), nullable=False, index=True)
    reviewer_id = Column(UUID(as_uuid=False), ForeignKey("users.id"), nullable=True, index=True)
    decision = Column(String(40), nullable=False, default="pending")
    comments = Column(Text)
    # Reviewer acknowledgements per checklist item: [{id, acknowledged, note}]
    checklist = Column(JSONB, default=list)
    # Snapshot of the generated packet summary at decision time.
    summary = Column(JSONB, default=dict)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)

    contract = relationship("Contract")
    reviewer = relationship("User")

    __table_args__ = (
        UniqueConstraint("contract_id", "role", name="uq_contract_role_review"),
    )


class AIReviewReport(Base):
    """One AI-generated review report per contract and approval role.

    The report is decision support only. Its human status is deliberately
    separate from the contract's Approval rows: generating or reviewing an AI
    report never approves, rejects or submits a contract.
    """
    __tablename__ = "ai_review_reports"
    id = Column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    contract_id = Column(UUID(as_uuid=False), ForeignKey("contracts.id", ondelete="CASCADE"),
                         nullable=False, index=True)
    version_id = Column(UUID(as_uuid=False), ForeignKey("contract_versions.id", ondelete="SET NULL"),
                        nullable=True)
    reviewer_role = Column(String(50), nullable=False, index=True)
    overall_assessment = Column(Text)
    risk_level = Column(String(20), default="low", nullable=False)
    summary = Column(Text)
    status = Column(String(40), default="PENDING_REVIEW", nullable=False, index=True)
    confidence = Column(Float, default=0.0, nullable=False)
    model = Column(String(80), default="clause-risk-hybrid-v1")
    generated_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)
    reviewed_by = Column(UUID(as_uuid=False), ForeignKey("users.id"), nullable=True)
    reviewed_at = Column(DateTime(timezone=True))
    reviewer_comment = Column(Text)

    contract = relationship("Contract")
    findings = relationship("AIReviewFinding", back_populates="report",
                            cascade="all,delete-orphan", order_by="AIReviewFinding.created_at")
    reviewer = relationship("User", foreign_keys=[reviewed_by])

    __table_args__ = (
        UniqueConstraint("contract_id", "reviewer_role", name="uq_ai_review_contract_role"),
    )


class AIReviewFinding(Base):
    """A single role-specific finding with evidence and a human review state."""
    __tablename__ = "ai_review_findings"
    id = Column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    report_id = Column(UUID(as_uuid=False), ForeignKey("ai_review_reports.id", ondelete="CASCADE"),
                       nullable=False, index=True)
    contract_id = Column(UUID(as_uuid=False), ForeignKey("contracts.id", ondelete="CASCADE"),
                         nullable=False, index=True)
    source_clause_id = Column(UUID(as_uuid=False), ForeignKey("clauses.id", ondelete="SET NULL"),
                              nullable=True)
    # Stable identity across regenerations: check:<id> or risk:<type>:<page>.
    finding_key = Column(String(160), nullable=False)
    finding_type = Column(String(100), nullable=False, index=True)
    clause_name = Column(String(500))
    severity = Column(String(20), default="low", nullable=False)
    # pass | warning | fail | not_evaluated -- drives the UI status colour.
    result = Column(String(20), default="warning", nullable=False, index=True)
    description = Column(Text, nullable=False)
    evidence_text = Column(Text)
    page_number = Column(Integer)
    confidence = Column(Float, default=0.0, nullable=False)
    recommendation = Column(Text)
    human_review_status = Column(String(40), default="PENDING_REVIEW", nullable=False, index=True)
    reviewer_comment = Column(Text)
    corrected_text = Column(Text)
    reviewed_by = Column(UUID(as_uuid=False), ForeignKey("users.id"), nullable=True)
    reviewed_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)

    report = relationship("AIReviewReport", back_populates="findings")
    reviewer = relationship("User", foreign_keys=[reviewed_by])

    __table_args__ = (
        UniqueConstraint("report_id", "finding_key", name="uq_ai_review_finding_key"),
    )


class PendingContractAssignment(Base):
    """Pending contract assignment records for unregistered users.

    When an Admin provisions/uploads a contract with a contract_user_email that
    does not yet have an active registered CLM account, this record holds the
    assignment intent so the contract transfers to the user automatically upon
    registration or sign-in.
    """
    __tablename__ = "pending_contract_assignments"

    id = Column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    contract_id = Column(UUID(as_uuid=False), ForeignKey("contracts.id", ondelete="CASCADE"), nullable=False, index=True)
    email = Column(String(255), nullable=False, index=True)
    name = Column(String(255), nullable=True)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    resolved = Column(Boolean, default=False, nullable=False, index=True)

    contract = relationship("Contract", backref="pending_assignments")

