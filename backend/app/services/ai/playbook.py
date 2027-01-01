"""Configurable enterprise risk playbook.

A playbook turns the organisation's contracting policy into data: which clauses
are required for which contract types, which terms are unacceptable, and what
remediation to ask for. The detectors stay generic; the playbook says what *this*
organisation accepts.

Storage is the ``risk_playbook_policies`` table so legal/admin users can edit the
policy through the API instead of a redeploy. The defaults below are seeded once
and can then be changed or deactivated; they are deliberately conservative and
cover the five areas customers ask about first (liability, indemnity, payment,
termination, renewal).

Evaluation is deterministic: a prohibited-term policy matches regular
expressions against the clause body, and a missing-clause policy feeds the
requirement map used by ``missing_clauses``.
"""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, Optional, Sequence

from sqlalchemy.orm import Session

from app.services.ai.risk import RiskHit
from app.services.ai.risk_signals import has_liability_cap, is_mutual
from app.services import company_policy, risk_playbook

REQUIRED = "required"
RECOMMENDED = "recommended"
PROHIBITED_TERMS = "prohibited_terms"

DEFAULT_POLICIES: List[Dict] = [
    {
        "name": "Liability must be capped",
        "clause_category": "limitation_of_liability",
        "requirement": PROHIBITED_TERMS,
        "applies_to_types": [],
        "prohibited_patterns": [
            r"\bunlimited liability\b",
            r"\bliability\b[^.]{0,60}\buncapped\b",
            r"\bno limitation of liability\b",
            r"\bshall not be subject to any (?:limitation|cap)\b",
        ],
        "severity": "critical",
        "guidance": "Liability must be limited to fees paid in the trailing 12 months; carve-outs only for IP, confidentiality and gross negligence.",
    },
    {
        "name": "Liability cap clause required",
        "clause_category": "limitation_of_liability",
        "requirement": REQUIRED,
        "applies_to_types": ["msa", "vendor", "supplier", "service"],
        "prohibited_patterns": [],
        "severity": "high",
        "guidance": "Every master agreement and vendor contract must contain an express liability cap.",
    },
    {
        "name": "Indemnity must be mutual",
        "clause_category": "indemnification",
        "requirement": REQUIRED,
        "applies_to_types": ["msa", "vendor", "supplier"],
        "prohibited_patterns": [],
        "severity": "medium",
        "guidance": "Prefer mutual indemnities limited to third-party claims and fault-based losses.",
    },
    {
        "name": "Payment terms not longer than Net 45",
        "clause_category": "payment_terms",
        "requirement": PROHIBITED_TERMS,
        "applies_to_types": [],
        "prohibited_patterns": [
            r"\bnet\s*(?:4[6-9]|[5-9]\d|\d{3,})\b",
            r"within\s+(?:4[6-9]|[5-9]\d)\s+days",
        ],
        "severity": "medium",
        "guidance": "Standard terms are Net 30 to Net 45. Longer terms need finance approval.",
    },
    {
        "name": "Auto-renewal needs a 60-day opt-out",
        "clause_category": "auto_renewal",
        "requirement": PROHIBITED_TERMS,
        "applies_to_types": [],
        "prohibited_patterns": [
            r"automatic(?:ally)?\s+renew[^.]{0,160}?(?:ten|fifteen|twenty|thirty|forty[- ]?five|10|15|20|30|45)\s*(?:\(\d{1,2}\)\s*)?days",
        ],
        "severity": "high",
        "guidance": "Auto-renewal is acceptable only with at least 60 days' written opt-out notice.",
    },
    {
        "name": "No unilateral termination for convenience",
        "clause_category": "termination",
        "requirement": PROHIBITED_TERMS,
        "applies_to_types": [],
        "prohibited_patterns": [
            r"\b(?:may|can)\s+terminate[^.]{0,80}(?:for convenience|at any time|without cause)\b",
        ],
        "severity": "high",
        "guidance": "Termination for convenience must be mutual, or carry a defined termination fee.",
    },
    {
        "name": "Data protection required for services and licences",
        "clause_category": "data_protection",
        "requirement": REQUIRED,
        "applies_to_types": ["service", "license", "software"],
        "prohibited_patterns": [],
        "severity": "high",
        "guidance": "Add a data processing addendum with GDPR/CCPA terms and 72-hour breach notification.",
    },
    {
        "name": "No exclusive licence grant",
        "clause_category": "intellectual_property",
        "requirement": PROHIBITED_TERMS,
        "applies_to_types": [],
        "prohibited_patterns": [
            r"\bexclusive\s+(?:licen[cs]e|rights?)\b",
            r"\birrevocable\b[^.]{0,60}\bexclusive\b",
        ],
        "severity": "medium",
        "guidance": "Grant non-exclusive rights only; exclusivity requires a separate commercial case.",
    },
]


def _model():
    from app.models.models import RiskPlaybookPolicy

    return RiskPlaybookPolicy


def ensure_default_policies(db: Session) -> int:
    """Insert any missing default policy, without touching edited ones."""
    Policy = _model()
    existing = {row.name for row in db.query(Policy.name).all()}
    added = 0
    for definition in DEFAULT_POLICIES:
        if definition["name"] in existing:
            continue
        db.add(Policy(**definition, is_active=True))
        added += 1
    if added:
        db.flush()
    return added


def list_policies(db: Session, active_only: bool = True) -> List:
    Policy = _model()
    query = db.query(Policy)
    if active_only:
        query = query.filter(Policy.is_active == True)  # noqa: E712
    return query.order_by(Policy.clause_category.asc(), Policy.name.asc()).all()


#: Policies are usually written for the broader commercial family ("service",
#: "vendor") while the stored type is the classifier's own class ("consulting",
#: "sla", "supplier", ...). Compare on the family so narrowing the stored type
#: does not silently drop a contract out of its playbook.
_TYPE_FAMILY = {
    "consulting": "service",
    "sla": "service",
    "maintenance": "service",
    "software": "license",
    "supplier": "vendor",
    "procurement": "vendor",
    "purchase": "vendor",
    "insurance": "other",
}


def _type_family(value: Optional[str]) -> str:
    key = str(value or "").strip().lower().replace(" ", "_").replace("-", "_")
    return _TYPE_FAMILY.get(key, key)


def _applies(policy, contract_type: Optional[str]) -> bool:
    types = policy.applies_to_types or []
    if not types:
        return True
    return _type_family(contract_type) in {_type_family(t) for t in types}


def required_requirements_from(policies: Sequence, contract_type: Optional[str]) -> Dict[str, str]:
    """Pure requirement map, independent of the database session."""
    out: Dict[str, str] = {}
    for policy in policies:
        if policy.requirement not in {REQUIRED, RECOMMENDED}:
            continue
        if not _applies(policy, contract_type):
            continue
        category = (policy.clause_category or "").strip().lower()
        if not category:
            continue
        # A required policy wins over a recommended one for the same category.
        if out.get(category) == REQUIRED:
            continue
        out[category] = policy.requirement
    return out


def required_requirements(db: Session, contract_type: Optional[str]) -> Dict[str, str]:
    """Requirement map contributed by the playbook for one contract type."""
    return required_requirements_from(list_policies(db), contract_type)


def _clause_text(clause) -> str:
    if isinstance(clause, dict):
        return clause.get("body") or ""
    return getattr(clause, "body", "") or ""


def _clause_category(clause) -> str:
    if isinstance(clause, dict):
        return (clause.get("category") or "").strip().lower()
    return (getattr(clause, "category", None) or "").strip().lower()


def _clause_page(clause) -> Optional[int]:
    if isinstance(clause, dict):
        return clause.get("page_number")
    return getattr(clause, "page_number", None)


def _clause_heading(clause) -> str:
    if isinstance(clause, dict):
        return clause.get("heading") or clause.get("clause_number") or "Clause"
    return getattr(clause, "heading", None) or getattr(clause, "clause_number", None) or "Clause"


def evaluate_policies(
    db: Session,
    contract_type: Optional[str],
    clauses: Sequence,
    company_role: Optional[str] = None,
    settings: Optional[Dict] = None,
) -> List[RiskHit]:
    """Return one finding per clause that breaches a prohibited-term policy."""
    return evaluate_policies_with(
        list_policies(db), contract_type, clauses,
        company_role=company_role, settings=settings,
    )


def evaluate_policies_with(
    policies: Sequence,
    contract_type: Optional[str],
    clauses: Sequence,
    company_role: Optional[str] = None,
    settings: Optional[Dict] = None,
) -> List[RiskHit]:
    """Pure policy evaluation, so it can be tested without a database.

    ``company_role`` and ``settings`` are optional. When present, the same
    clause can get a different severity (or no finding) from each side of the
    deal, and payment terms follow the company's ``max_payment_days`` setting.
    """
    findings: List[RiskHit] = []
    merged_settings = company_policy.merge_settings(settings)
    for policy in policies:
        if policy.requirement != PROHIBITED_TERMS:
            continue
        if not _applies(policy, contract_type):
            continue
        patterns = [re.compile(p, re.IGNORECASE) for p in (policy.prohibited_patterns or [])]
        if not patterns:
            continue
        file_policy_meta = risk_playbook.policy_by_name(policy.name)
        policy_key = (file_policy_meta or {}).get("key")
        if file_policy_meta and not company_policy.policy_applies_to_role(
            file_policy_meta.get("applies_to_company_roles") or [], company_role
        ):
            continue
        is_payment = policy_key == "P4" or (
            (policy.clause_category or "").strip().lower() == "payment_terms"
        )
        policy_category = (policy.clause_category or "").strip().lower()
        for clause in clauses:
            text = _clause_text(clause)
            if not text:
                continue
            if policy_category and _clause_category(clause) != policy_category:
                continue
            match = next((m for pattern in patterns for m in [pattern.search(text)] if m), None)
            if match:
                match_start, match_end = match.span()
                match_label = f"/{match.re.pattern}/"
            else:
                match_start, match_end = 0, 0
                match_label = ""
            if is_payment:
                days = company_policy.payment_days(text)
                limit = int(merged_settings["max_payment_days"])
                if days is not None and days <= limit:
                    # Within the company's payment limit, so not a breach.
                    continue
                if not match:
                    if days is not None and days > limit:
                        # Stricter company setting catches terms the default
                        # regex did not cover.
                        match_start, match_end = 0, len(text)
                        match_label = f"payment days {days} > limit {limit}"
                    else:
                        continue
            elif not match:
                continue
            # A cap in the same clause means the "unlimited liability" policy is
            # satisfied; do not report it as a breach.
            if policy.clause_category == "limitation_of_liability" and has_liability_cap(text):
                continue
            # "No unilateral termination for convenience" is about one-sided
            # rights. "Either party may terminate ... without cause" is mutual
            # and symmetric, so it satisfies the policy.
            if policy.clause_category == "termination" and is_mutual(text):
                continue
            file_policy = file_policy_meta
            finding_type = f"playbook:{re.sub(r'[^a-z0-9]+', '_', policy.name.lower()).strip('_')}"
            severity = policy.severity or "medium"
            new_severity, viewpoint = company_policy.side_aware_severity(
                finding_type, text, company_role, merged_settings, policy_key=policy_key,
            )
            if new_severity:
                severity = new_severity
            hit = RiskHit(
                finding_type=finding_type,
                severity=severity,
                score_rule=3.5 if (policy.severity or "") in {"high", "critical"} else 2.0,
                score_nlp=0.0,
                score_llm=0.0,
                title=f"Playbook: {policy.name}",
                description=(
                    f"Clause '{_clause_heading(clause)}' conflicts with the organisation "
                    f"policy '{policy.name}'. {policy.guidance or ''}".strip()
                ),
                evidence=f"Matched policy pattern: {match_label}",
                recommendation=policy.guidance or "Renegotiate the clause to match policy.",
                source_excerpt=text[:320],
                source_page=_clause_page(clause),
                confidence=0.9,
                finding_source="policy_violation",
                policy_key=(file_policy or {}).get("key"),
                clause_evidence={
                    "text": text[max(0, match_start):min(len(text), match_end)].strip() or text[:320],
                    "page": _clause_page(clause),
                    "clause_id": clause.get("id") if isinstance(clause, dict) else getattr(clause, "id", None),
                    "heading": _clause_heading(clause),
                    "clause_number": clause.get("clause_number") if isinstance(clause, dict) else getattr(clause, "clause_number", None),
                    "start_offset": match_start,
                    "end_offset": match_end,
                },
                viewpoint_role=viewpoint,
            )
            enrichment = risk_playbook.enrichment_for_policy_name(policy.name)
            hit.policy_key = (file_policy or {}).get("key")
            for field in (
                "business_impact", "mitigation", "mitigation_steps",
                "alternative_wording", "alternative_wordings", "wording_disclaimer",
            ):
                setattr(hit, field, enrichment.get(field))
            findings.append(hit)
    return findings
