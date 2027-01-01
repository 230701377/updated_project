from datetime import datetime
from typing import Optional, List, Dict, Any
from pydantic import BaseModel, EmailStr, Field, ConfigDict, field_validator


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------- User ----------
class UserCreate(BaseModel):
    email: EmailStr
    full_name: str
    password: str = Field(min_length=8)
    role: str
    department: Optional[str] = None


class UserUpdate(BaseModel):
    full_name: Optional[str] = None
    role: Optional[str] = None
    department: Optional[str] = None
    is_active: Optional[bool] = None


class UserOut(ORMModel):
    id: str
    # Plain str on output: stored accounts created before validation tightened
    # (for example probe accounts at reserved domains) must not fail the whole
    # user list. Input schemas still validate with EmailStr.
    email: str
    full_name: str
    role: str
    company_id: Optional[str] = None
    department: Optional[str] = None
    is_active: bool
    created_at: datetime


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenOut(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user: UserOut


# ---------- Contract ----------
class ContractCreate(BaseModel):
    title: str
    contract_type: str
    # Admin-only contract user details. The email resolves to the registered
    # account (Supabase auth id + local user id) on the server; the name alone
    # never grants ownership.
    contract_user_name: Optional[str] = None
    contract_user_email: Optional[str] = None
    counterparty: Optional[str] = None
    department: Optional[str] = None
    value_amount: Optional[float] = None
    value_currency: Optional[str] = "USD"
    effective_date: Optional[datetime] = None
    expiration_date: Optional[datetime] = None
    auto_renew: Optional[bool] = False
    renewal_notice_days: Optional[int] = 60
    description: Optional[str] = None
    tags: Optional[List[str]] = None
    template_id: Optional[str] = None
    parent_contract_id: Optional[str] = None
    # Phase 2: our company role in this contract.
    company_role: Optional[str] = None
    # Phase 4: optional CRM-lite organization and contact links.
    organization_id: Optional[str] = None
    primary_contact_id: Optional[str] = None
    # Owner assignment. Admin-only: lets a contract be provisioned on behalf of
    # a Contract User so that user can then see, version and submit it. Any
    # other role is always the owner of what they create.
    owner_id: Optional[str] = None


class ContractUpdate(BaseModel):
    owner_id: Optional[str] = None
    contract_user_name: Optional[str] = None
    contract_user_email: Optional[str] = None
    title: Optional[str] = None
    counterparty: Optional[str] = None
    department: Optional[str] = None
    value_amount: Optional[float] = None
    value_currency: Optional[str] = None
    effective_date: Optional[datetime] = None
    expiration_date: Optional[datetime] = None
    auto_renew: Optional[bool] = None
    renewal_notice_days: Optional[int] = None
    description: Optional[str] = None
    tags: Optional[List[str]] = None
    company_role: Optional[str] = None
    organization_id: Optional[str] = None
    primary_contact_id: Optional[str] = None


class ApprovalStepSummary(BaseModel):
    id: str
    step_index: int
    step_name: str
    required_role: str
    decision: str
    sla_hours: int = 48
    due_at: Optional[datetime] = None
    decided_at: Optional[datetime] = None


class ContractOut(ORMModel):
    id: str
    title: str
    contract_number: str
    contract_type: str
    contract_user_name: Optional[str] = None
    contract_user_email: Optional[str] = None
    uploaded_by_user_id: Optional[str] = None
    assigned_user_id: Optional[str] = None
    # ML prediction kept separately from the user-confirmed contract_type.
    predicted_contract_type: Optional[str] = None
    ml_confidence: Optional[float] = None
    ml_model_version: Optional[str] = None
    ml_classified_at: Optional[datetime] = None
    status: str
    counterparty: Optional[str] = None
    company_id: Optional[str] = None
    company_role: Optional[str] = None
    organization_id: Optional[str] = None
    primary_contact_id: Optional[str] = None
    organization_name: Optional[str] = None
    primary_contact_name: Optional[str] = None
    # None while the assignment is pending (see PendingContractAssignment).
    owner_id: Optional[str] = None
    # "assigned" | "pending"; only set on create/update responses.
    assignment_status: Optional[str] = None
    department: Optional[str] = None
    value_amount: Optional[float] = None
    value_currency: Optional[str] = "USD"
    effective_date: Optional[datetime] = None
    expiration_date: Optional[datetime] = None
    auto_renew: bool = False
    renewal_notice_days: int = 60
    risk_score: Optional[float] = None
    risk_level: str = "not_assessed"
    is_amendment: bool = False
    # Phase 6: synthetic demo data marker.
    is_synthetic: bool = False
    processing_status: str = "COMPLETED"

    @field_validator("is_synthetic", mode="before")
    @classmethod
    def _default_synthetic(cls, value):
        return False if value is None else value
    processing_step: Optional[str] = "Completed"
    processing_progress: int = 100
    processing_error: Optional[str] = None
    tags: List[str] = []
    description: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    approval_steps: List[ApprovalStepSummary] = []
    current_approval_step: Optional[str] = None
    # Resolved owner details, so the UI can show who a contract belongs to
    # without a second lookup. Populated in _enrich_contract_out.
    owner_name: Optional[str] = None
    owner_email: Optional[str] = None
    owner_role: Optional[str] = None


class ProcessingStatusOut(ORMModel):
    contract_id: str
    processing_status: str
    processing_step: Optional[str] = None
    processing_progress: int = 0
    processing_error: Optional[str] = None
    updated_at: datetime


# ---------- Version ----------
class VersionOut(ORMModel):
    id: str
    contract_id: str
    version_number: int
    version_label: Optional[str] = None
    original_filename: Optional[str] = None
    mime_type: Optional[str] = None
    size_bytes: Optional[int] = None
    sha256_hash: str
    page_count: Optional[int] = None
    change_summary: Optional[str] = None
    risk_delta: float = 0.0
    created_by: str
    created_at: datetime


class VersionDiffOut(BaseModel):
    from_version: int
    to_version: int
    added_clauses: List[Dict[str, Any]]
    removed_clauses: List[Dict[str, Any]]
    modified_clauses: List[Dict[str, Any]]
    risk_delta: float
    summary: str
    # Risk-specific diff: what the new version introduces, resolves or worsens.
    new_risks: List[Dict[str, Any]] = []
    resolved_risks: List[Dict[str, Any]] = []
    escalated_risks: List[Dict[str, Any]] = []
    risk_summary: Optional[str] = None


# ---------- Clause ----------
class ClauseOut(ORMModel):
    id: str
    contract_id: str
    version_id: str
    clause_number: Optional[str] = None
    heading: Optional[str] = None
    body: str
    category: Optional[str] = None
    confidence: float = 0.0
    # Provenance and review state of the category label. Classification
    # confidence is not a risk score; risk_level is separate.
    classification_source: Optional[str] = None
    needs_review: bool = False
    page_number: Optional[int] = None
    risk_level: str = "low"
    # Task I: reviewer-facing review reason and priority (computed on read).
    review_reason: Optional[str] = None
    review_priority: Optional[int] = None
    touches_policies: List[str] = []
    created_at: datetime


# ---------- Risk ----------
class RiskOut(ORMModel):
    id: str
    contract_id: str
    version_id: str
    clause_id: Optional[str] = None
    finding_type: str
    severity: str
    score_rule: float
    score_nlp: float
    score_llm: float
    score_total: float
    title: str
    description: str
    evidence: Optional[str] = None
    recommendation: Optional[str] = None
    source_excerpt: Optional[str] = None
    source_page: Optional[int] = None
    # Evidence strength, kept separate from severity.
    confidence: float = 0.0
    review_status: str = "open"
    reviewer_comment: Optional[str] = None
    reviewed_at: Optional[datetime] = None
    detector_version: Optional[str] = None
    created_at: datetime
    # Phase 1: source and mitigation columns.
    finding_source: Optional[str] = "rule_match"
    policy_id: Optional[str] = None
    policy_key: Optional[str] = None
    clause_evidence: Optional[Dict[str, Any]] = None
    business_impact: Optional[str] = None
    mitigation: Optional[str] = None
    mitigation_steps: Optional[List[str]] = None
    alternative_wording: Optional[str] = None
    wording_disclaimer: Optional[str] = None
    viewpoint_role: Optional[str] = None


# ---------- AI Analysis ----------
class AnalysisOut(BaseModel):
    contract_id: str
    version_id: str
    status: str
    summary: Optional[str] = None
    metadata: Dict[str, Any] = {}
    clauses: List[ClauseOut] = []
    risks: List[RiskOut] = []
    risk_score: Optional[float] = None
    risk_level: str = "not_assessed"
    missing_clauses: List[Dict[str, Any]] = []
    template_deviation: List[Dict[str, Any]] = []
    obligations: List[Dict[str, Any]] = []
    version_comparison: Optional[VersionDiffOut] = None


# ---------- Approvals ----------
class ApprovalOut(ORMModel):
    id: str
    contract_id: str
    workflow_id: str
    step_index: int
    step_name: str
    required_role: str
    assignee_id: Optional[str] = None
    decision: str
    comments: Optional[str] = None
    sla_hours: int
    due_at: Optional[datetime] = None
    decided_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    # Optional Contract metadata fields
    contract_title: Optional[str] = None
    contract_number: Optional[str] = None
    counterparty: Optional[str] = None
    contract_type: Optional[str] = None
    value_amount: Optional[float] = None
    value_currency: Optional[str] = "USD"
    risk_level: Optional[str] = "low"
    risk_score: Optional[float] = 0.0
    # Findings the approver must see at the decision point. The UI renders these
    # beside the Approve/Reject controls, so the coupling is part of the API
    # contract and can be tested without a browser.
    risk_findings: Optional[list] = None
    blocking_risk_count: Optional[int] = 0


class ApprovalDecisionRequest(BaseModel):
    # Optional because the /approve, /reject and /request-changes routes derive
    # the decision from the path; /decide uses the body value.
    decision: Optional[str] = None
    comments: Optional[str] = None


class WorkflowCreate(BaseModel):
    name: str
    description: Optional[str] = None
    definition: Dict[str, Any]
    is_default: Optional[bool] = False


class WorkflowOut(ORMModel):
    id: str
    name: str
    description: Optional[str] = None
    definition: Dict[str, Any]
    is_default: bool
    is_active: bool
    created_at: datetime


# ---------- Obligations ----------
class ObligationOut(ORMModel):
    id: str
    contract_id: str
    title: str
    description: str
    owner_id: Optional[str] = None
    owner_name: Optional[str] = None
    responsible_role: Optional[str] = None
    due_date: Optional[datetime] = None
    cadence: Optional[str] = None
    status: str
    priority: str
    recurrence_count: int = 0
    last_completed_at: Optional[datetime] = None
    recurrence_interval: Optional[str] = None
    payment_amount: Optional[float] = None
    payment_currency: Optional[str] = None
    is_payment_milestone: bool = False
    created_at: datetime


class ObligationComplete(BaseModel):
    notes: Optional[str] = None


class ObligationUpdate(BaseModel):
    owner_id: Optional[str] = None
    due_date: Optional[datetime] = None
    priority: Optional[str] = None
    status: Optional[str] = None
    recurrence_interval: Optional[str] = None
    payment_amount: Optional[float] = None
    payment_currency: Optional[str] = None
    is_payment_milestone: Optional[bool] = None


class WorkflowUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    definition: Optional[Dict[str, Any]] = None
    is_default: Optional[bool] = None
    is_active: Optional[bool] = None


class DelegationCreate(BaseModel):
    delegatee_id: str
    delegator_id: Optional[str] = None
    reason: Optional[str] = None
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None


# ---------- Audit ----------
class AuditOut(ORMModel):
    id: int
    sequence: int
    timestamp: datetime
    actor_email: Optional[str] = None
    action: str
    resource_type: Optional[str] = None
    resource_id: Optional[str] = None
    ip_address: Optional[str] = None
    payload: Dict[str, Any] = {}
    entry_hash: str
    previous_hash: Optional[str] = None


class AuditVerifyResult(BaseModel):
    valid: bool
    total_entries: int
    broken_at_sequence: Optional[int] = None
    message: str
    # Result of comparing the chain with the most recently published head.
    anchored: Optional[bool] = None
    anchor_matches: Optional[bool] = None
    anchored_sequence: Optional[int] = None
    anchored_at: Optional[datetime] = None


# ---------- QA ----------
class QARequest(BaseModel):
    question: str
    contract_ids: Optional[List[str]] = None
    top_k: Optional[int] = 5


class QASource(BaseModel):
    contract_id: str
    contract_title: str
    clause_id: Optional[str] = None
    heading: Optional[str] = None
    page_number: Optional[int] = None
    excerpt: str
    score: float


class QAResponse(BaseModel):
    question: str
    answer: str
    sources: List[QASource] = []
    confidence: float


# ---------- Role reviews ----------
class ReviewEvidence(BaseModel):
    kind: str
    label: str
    detail: Optional[str] = None
    page: Optional[int] = None
    clause_id: Optional[str] = None
    severity: Optional[str] = None
    recommendation: Optional[str] = None


class ReviewCheck(BaseModel):
    id: str
    label: str
    question: str
    status: str
    severity: str
    finding: str
    evidence: List[ReviewEvidence] = []
    recommendation: Optional[str] = None


class ReviewPacketSummary(BaseModel):
    readiness_score: int
    recommendation: str
    headline: str
    passed: int
    attention: int
    failed: int
    total: int
    blockers: List[str] = []
    warnings: List[str] = []


class RoleReviewState(BaseModel):
    decision: str
    comments: Optional[str] = None
    reviewer_name: Optional[str] = None
    reviewer_role: Optional[str] = None
    updated_at: datetime
    checklist: List[Dict[str, Any]] = []


class ReviewPacketOut(BaseModel):
    contract_id: str
    role: str
    role_label: str
    contract_title: str
    contract_number: str
    status: str
    risk_level: str
    risk_score: float
    value_amount: Optional[float] = None
    value_currency: Optional[str] = None
    counterparty: Optional[str] = None
    analysis_ready: bool
    generated_at: datetime
    summary: ReviewPacketSummary
    checks: List[ReviewCheck] = []
    focus_risks: List[Dict[str, Any]] = []
    review: Optional[RoleReviewState] = None
    approval_step: Optional[Dict[str, Any]] = None
    can_submit: bool = False
    is_own_role: bool = False
    approval_applied: bool = False
    approval_note: Optional[str] = None


class RoleReviewSubmit(BaseModel):
    decision: str
    comments: Optional[str] = None
    checklist: List[Dict[str, Any]] = []


# ---------- AI review reports ----------
class AIReviewFindingOut(BaseModel):
    id: str
    report_id: str
    contract_id: str
    finding_key: str
    finding_type: str
    clause_name: Optional[str] = None
    severity: str
    result: str
    description: str
    evidence_text: Optional[str] = None
    page_number: Optional[int] = None
    confidence: float
    recommendation: Optional[str] = None
    human_review_status: str
    reviewer_comment: Optional[str] = None
    corrected_text: Optional[str] = None
    reviewed_by_name: Optional[str] = None
    reviewed_at: Optional[datetime] = None


class AIReviewReportOut(BaseModel):
    id: str
    contract_id: str
    contract_title: Optional[str] = None
    contract_number: Optional[str] = None
    version_id: Optional[str] = None
    reviewer_role: str
    role_label: str
    overall_assessment: Optional[str] = None
    risk_level: str
    summary: Optional[str] = None
    status: str
    confidence: float
    # 0-100, higher is riskier; derived from the persisted findings.
    risk_score: float = 0.0
    model: Optional[str] = None
    generated_at: datetime
    updated_at: datetime
    reviewed_by_name: Optional[str] = None
    reviewed_at: Optional[datetime] = None
    reviewer_comment: Optional[str] = None
    stats: Dict[str, int] = {}
    findings: List[AIReviewFindingOut] = []


class AIReviewListOut(BaseModel):
    contract_id: str
    reports: List[AIReviewReportOut] = []


class AIReviewFindingUpdate(BaseModel):
    human_review_status: str
    reviewer_comment: Optional[str] = None
    corrected_text: Optional[str] = None


class AIReviewCommentIn(BaseModel):
    comment: str


class AIReviewMarkReviewedIn(BaseModel):
    comment: Optional[str] = None


# ---------- Analytics ----------
class AnalyticsOverview(BaseModel):
    total_contracts: int
    draft: int = 0
    processing: int = 0
    ready_for_review: int = 0
    pending_approval: int = 0
    approved: int = 0
    active: int = 0
    rejected: int = 0
    changes_requested: int = 0
    high_risk: int = 0
    expiring_soon: int = 0
    expired: int = 0
    # Backward compatibility
    active_contracts: int = 0
    pending_approvals: int = 0
    overdue_approvals: int = 0
    high_risk_count: int = 0
    obligations_due_30d: int = 0
    renewals_due_60d: int = 0
    total_value: float = 0.0


class RiskDistribution(BaseModel):
    level: str
    count: int


class ContractByType(BaseModel):
    contract_type: str
    # Human-readable name, so the chart renders "Non-Disclosure Agreement"
    # rather than the raw "nda" slug. Mirrors frontend CONTRACT_TYPES.
    label: Optional[str] = None
    count: int


class BottleneckStep(BaseModel):
    step_name: str
    average_hours: float
    pending_count: int


class ApprovalTimelinePoint(BaseModel):
    date: str
    submitted: int
    approved: int
    rejected: int
