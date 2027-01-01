"""Role-specific pre-review packets for contract approvers.

Turns the analysis already persisted for a contract's latest version --
extracted clauses, hybrid risk findings, obligations and contract metadata --
into a short, explainable checklist per reviewer role. No new AI call is made,
so opening a packet is instant, reproducible and always traceable to evidence.

The packet is decision support: each check reports what was found, what risk
findings touch that area, and what the reviewer should confirm. The reviewer
still records the decision; approval workflow state is updated separately by
the reviews API when an active step exists for that role.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

ROLE_LABELS: Dict[str, str] = {
    "legal": "Legal",
    "manager": "Manager",
    "finance": "Finance",
    "compliance_security": "Compliance & Security",
}
REVIEW_ROLES: List[str] = list(ROLE_LABELS.keys())
# Executives may read every role packet, but may not record a review.
REVIEW_VIEW_ROLES: List[str] = REVIEW_ROLES + ["executive"]

SEVERITY_RANK = {"low": 1, "medium": 2, "high": 3, "critical": 4}

NO_DELIVERABLES_TYPES = {"nda", "employment", "lease", "insurance"}


# ---------------------------------------------------------------------------
# Matching and evidence
# ---------------------------------------------------------------------------
def _match_clauses(
    clauses: Sequence[Any],
    categories: Sequence[str],
    keywords: Sequence[str] = (),
    limit: int = 4,
) -> List[Any]:
    cats = set(categories)
    pattern = re.compile("|".join(keywords), re.IGNORECASE) if keywords else None
    out: List[Any] = []
    for clause in clauses:
        heading = getattr(clause, "heading", None) or ""
        body = (getattr(clause, "body", None) or "")[:3000]
        if getattr(clause, "category", None) in cats or (
            pattern and pattern.search(f"{heading}\n{body}")
        ):
            out.append(clause)
            if len(out) >= limit:
                break
    return out


def _match_risks(
    risks: Sequence[Any],
    finding_types: Sequence[str],
    keywords: Sequence[str] = (),
    limit: int = 6,
) -> List[Any]:
    types = set(finding_types)
    pattern = re.compile("|".join(keywords), re.IGNORECASE) if keywords else None
    out: List[Any] = []
    for risk in risks:
        title = getattr(risk, "title", None) or ""
        if getattr(risk, "finding_type", None) in types or (pattern and pattern.search(title)):
            out.append(risk)
            if len(out) >= limit:
                break
    return out


def _excerpt(text: Optional[str], limit: int = 320) -> str:
    clean = re.sub(r"\s+", " ", text or "").strip()
    if len(clean) <= limit:
        return clean
    return clean[: limit - 1].rstrip() + "…"


def _clause_evidence(clauses: Sequence[Any]) -> List[Dict[str, Any]]:
    evidence: List[Dict[str, Any]] = []
    for clause in clauses:
        number = getattr(clause, "clause_number", None)
        heading = getattr(clause, "heading", None)
        label = f"Clause {number}" if number else "Clause"
        if heading:
            label = f"{label} — {heading}"
        clause_id = getattr(clause, "id", None)
        evidence.append(
            {
                "kind": "clause",
                "label": label,
                "detail": _excerpt(getattr(clause, "body", None)),
                "page": getattr(clause, "page_number", None),
                "clause_id": str(clause_id) if clause_id else None,
                "severity": None,
                "recommendation": None,
            }
        )
    return evidence


def _risk_evidence(risks: Sequence[Any]) -> List[Dict[str, Any]]:
    evidence: List[Dict[str, Any]] = []
    for risk in risks:
        evidence.append(
            {
                "kind": "risk",
                "label": getattr(risk, "title", None) or "Risk finding",
                "detail": _excerpt(
                    getattr(risk, "evidence", None)
                    or getattr(risk, "description", None)
                ),
                "page": getattr(risk, "source_page", None),
                "clause_id": None,
                "severity": getattr(risk, "severity", None),
                "recommendation": getattr(risk, "recommendation", None),
            }
        )
    return evidence


def _meta_evidence(label: str, detail: str) -> Dict[str, Any]:
    return {
        "kind": "metadata",
        "label": label,
        "detail": detail,
        "page": None,
        "clause_id": None,
        "severity": None,
        "recommendation": None,
    }


def _obligation_evidence(obligations: Sequence[Any]) -> List[Dict[str, Any]]:
    evidence: List[Dict[str, Any]] = []
    for obligation in obligations[:4]:
        clause_id = getattr(obligation, "source_clause_id", None)
        evidence.append(
            {
                "kind": "obligation",
                "label": getattr(obligation, "title", None) or "Obligation",
                "detail": _excerpt(getattr(obligation, "description", None)),
                "page": None,
                "clause_id": str(clause_id) if clause_id else None,
                "severity": getattr(obligation, "priority", None),
                "recommendation": None,
            }
        )
    return evidence


# ---------------------------------------------------------------------------
# Check construction
# ---------------------------------------------------------------------------
def _make(
    check_id: str,
    label: str,
    question: str,
    severity: str,
    status: str,
    finding: str,
    recommendation: Optional[str] = None,
    evidence: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    return {
        "id": check_id,
        "label": label,
        "question": question,
        "status": status,
        "severity": severity,
        "finding": finding,
        "evidence": evidence or [],
        "recommendation": recommendation if status != "pass" else None,
    }


def _assess(
    check_id: str,
    label: str,
    question: str,
    severity: str,
    clause_matches: Sequence[Any],
    risk_matches: Sequence[Any],
    missing_reason: str,
    present_finding: str,
    recommendation: str,
    analysis_ready: bool,
    missing_status: str = "fail",
) -> Dict[str, Any]:
    evidence = _clause_evidence(clause_matches) + _risk_evidence(risk_matches)

    if risk_matches:
        worst = max(SEVERITY_RANK.get(getattr(r, "severity", ""), 1) for r in risk_matches)
        status = "fail" if severity == "blocking" and worst >= 4 else "attention"
        titles = ", ".join(getattr(r, "title", "risk finding") for r in risk_matches[:3])
        finding = f"{len(risk_matches)} risk finding(s) touch this area: {titles}."
        rec = next(
            (getattr(r, "recommendation", None) for r in risk_matches if getattr(r, "recommendation", None)),
            recommendation,
        )
        return _make(check_id, label, question, severity, status, finding, rec, evidence)

    if not clause_matches:
        if not analysis_ready:
            return _make(
                check_id,
                label,
                question,
                severity,
                "attention",
                "AI analysis has not produced extracted clauses for this contract yet.",
                "Run AI analysis, then re-open this checklist to review the evidence.",
                evidence,
            )
        return _make(
            check_id, label, question, severity, missing_status, missing_reason, recommendation, evidence
        )

    return _make(
        check_id,
        label,
        question,
        severity,
        "pass",
        present_finding or f"{len(clause_matches)} relevant clause(s) found and extracted.",
        None,
        evidence,
    )


def _risk_only_check(
    check_id: str,
    label: str,
    question: str,
    severity: str,
    risk_matches: Sequence[Any],
    clear_finding: str,
    recommendation: str,
    analysis_ready: bool,
) -> Dict[str, Any]:
    evidence = _risk_evidence(risk_matches)

    if not analysis_ready:
        return _make(
            check_id,
            label,
            question,
            severity,
            "attention",
            "AI analysis has not produced risk findings for this contract yet.",
            "Run AI analysis, then re-open this checklist.",
            evidence,
        )

    if not risk_matches:
        return _make(check_id, label, question, severity, "pass", clear_finding, None, evidence)

    worst = max(SEVERITY_RANK.get(getattr(r, "severity", ""), 1) for r in risk_matches)
    status = "fail" if severity == "blocking" and worst >= 4 else "attention"
    titles = ", ".join(getattr(r, "title", "risk finding") for r in risk_matches[:3])
    rec = next(
        (getattr(r, "recommendation", None) for r in risk_matches if getattr(r, "recommendation", None)),
        recommendation,
    )
    return _make(
        check_id,
        label,
        question,
        severity,
        status,
        f"{len(risk_matches)} high-signal finding(s) detected: {titles}.",
        rec,
        evidence,
    )


def _fmt_date(value: Any) -> Optional[str]:
    if not value:
        return None
    try:
        return value.strftime("%Y-%m-%d")
    except Exception:
        return str(value)[:10]


def _days_until(value: Any) -> Optional[int]:
    if not value:
        return None
    try:
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return (value - datetime.now(timezone.utc)).days
    except Exception:
        return None


def _money(contract: Any) -> str:
    amount = getattr(contract, "value_amount", None)
    if amount is None:
        return "Not recorded"
    currency = getattr(contract, "value_currency", None) or "USD"
    try:
        return f"{currency} {float(amount):,.0f}"
    except Exception:
        return f"{currency} {amount}"


# ---------------------------------------------------------------------------
# Role checklists
# ---------------------------------------------------------------------------
def _legal_checks(contract, clauses, risks, obligations, analysis_ready):
    return [
        _assess(
            "liability",
            "Liability cap",
            "Is liability capped, mutual, and are the carve-outs acceptable?",
            "blocking",
            _match_clauses(
                clauses,
                ["limitation_of_liability"],
                [r"liabilit(?:y|ies)", r"cap on liabilit", r"consequential damage"],
            ),
            _match_risks(
                risks,
                ["unlimited_liability", "uncapped_damages", "missing_limitation_of_liability"],
            ),
            "No limitation-of-liability or liability-cap clause was found.",
            "A liability limitation clause is present. Confirm the cap amount, mutuality and carve-outs.",
            "Insert a mutual liability cap tied to fees paid, with narrow carve-outs.",
            analysis_ready,
        ),
        _assess(
            "indemnity",
            "Indemnification",
            "Is the indemnity mutual, scoped and backed by clear procedures?",
            "blocking",
            _match_clauses(
                clauses,
                ["indemnification"],
                [r"indemnif", r"hold harmless", r"defend and hold"],
            ),
            _match_risks(risks, ["broad_indemnification"]),
            "No indemnification clause was found.",
            "An indemnification clause is present. Check whether it is mutual and limited to third-party claims.",
            "Limit indemnification to third-party IP claims and losses caused by the indemnifying party.",
            analysis_ready,
        ),
        _assess(
            "termination",
            "Termination & cure rights",
            "Can either party exit for breach, and is there a cure period and notice?",
            "blocking",
            _match_clauses(
                clauses,
                ["termination"],
                [r"terminat", r"cure period", r"notice of breach"],
            ),
            _match_risks(risks, ["unilateral_termination"]),
            "No termination clause was found.",
            "Termination rights are documented. Confirm notice periods, cure rights and termination-for-convenience terms.",
            "Limit immediate termination to material breach and add a cure period.",
            analysis_ready,
            missing_status="attention",
        ),
        _assess(
            "governing_law",
            "Governing law & disputes",
            "Is the governing law acceptable, with a clear forum or arbitration clause?",
            "advisory",
            _match_clauses(
                clauses,
                ["governing_law", "jurisdiction", "dispute_resolution"],
                [r"governing law", r"jurisdiction", r"arbitrat", r"venue"],
            ),
            _match_risks(risks, ["foreign_jurisdiction"]),
            "No governing-law or dispute-resolution clause was found.",
            "Governing law and dispute resolution are specified.",
            "Confirm the forum, governing law and enforcement implications.",
            analysis_ready,
            missing_status="attention",
        ),
        _assess(
            "ip",
            "IP ownership & licensing",
            "Does each party retain its background IP, with clearly scoped licences?",
            "advisory",
            _match_clauses(
                clauses,
                ["intellectual_property"],
                [r"intellectual property", r"copyright", r"licen[cs]e", r"work product"],
            ),
            _match_risks(
                risks, ["ip_assignment_employee", "perpetual_license", "ip_warranty_missing"]
            ),
            "No intellectual-property or licensing clause was found.",
            "IP ownership or licensing terms are present. Confirm ownership of deliverables and background IP.",
            "Limit assignment to in-scope work product and preserve pre-existing IP.",
            analysis_ready,
            missing_status="attention",
        ),
        _assess(
            "confidentiality",
            "Confidentiality",
            "Are confidentiality obligations mutual, time-bound and workable?",
            "advisory",
            _match_clauses(
                clauses,
                ["confidentiality", "data_protection"],
                [r"confidential", r"non-disclosure", r"personal data", r"GDPR"],
            ),
            _match_risks(risks, ["missing_data_protection"]),
            "No confidentiality or data-protection clause was found.",
            "Confidentiality obligations are documented.",
            "Confirm the definition, duration, permitted disclosures and return/destruction duties.",
            analysis_ready,
            missing_status="attention",
        ),
        _risk_only_check(
            "legal_risk",
            "Residual legal-risk findings",
            "Are there any remaining legal-risk patterns the reviewer must accept or negotiate?",
            "blocking",
            _match_risks(
                risks,
                [
                    "non_compete_overbroad",
                    "exclusivity_without_compensation",
                    "assignment_without_consent",
                    "force_majeure_overbroad",
                    "liquidated_damages_excessive",
                    "waiver_of_jury_trial",
                    "perpetual_license",
                ],
            ),
            "No further legal-risk patterns were detected.",
            "Negotiate or explicitly accept the residual findings before sign-off.",
            analysis_ready,
        ),
    ]


def _finance_checks(contract, clauses, risks, obligations, analysis_ready):
    value = getattr(contract, "value_amount", None)
    if value is None:
        value_check = _make(
            "value",
            "Contract value",
            "Is the contract value and currency recorded and within budget?",
            "blocking",
            "fail",
            "The contract value is not recorded, so financial exposure cannot be quantified.",
            "Confirm the commercial value and currency before committing spend.",
            [_meta_evidence("Contract value", "Not recorded")],
        )
    elif float(value) <= 0:
        value_check = _make(
            "value",
            "Contract value",
            "Is the contract value and currency recorded and within budget?",
            "blocking",
            "fail",
            "The contract value is zero or negative.",
            "Correct the contract value before financial sign-off.",
            [_meta_evidence("Contract value", _money(contract))],
        )
    else:
        value_check = _make(
            "value",
            "Contract value",
            "Is the contract value and currency recorded and within budget?",
            "blocking",
            "pass",
            f"Recorded contract value is {_money(contract)}.",
            None,
            [_meta_evidence("Contract value", _money(contract))],
        )

    return [
        value_check,
        _assess(
            "payment_terms",
            "Payment terms",
            "Are payment terms, invoicing and late-payment interest acceptable?",
            "blocking",
            _match_clauses(
                clauses,
                ["payment_terms", "pricing"],
                [r"payment", r"invoice", r"net\s*\d+", r"late payment", r"interest"],
            ),
            _match_risks(risks, ["short_payment_terms", "onerous_payment_terms"]),
            "No payment or invoicing terms were found.",
            "Payment terms are documented. Confirm the payment window, invoicing process and late-payment treatment.",
            "Standardise payment terms to Net 30 or longer and cap late-payment interest.",
            analysis_ready,
            missing_status="attention",
        ),
        _assess(
            "liability_exposure",
            "Liability exposure",
            "Is financial exposure capped, and are carve-outs quantified?",
            "blocking",
            _match_clauses(
                clauses,
                ["limitation_of_liability"],
                [r"liabilit(?:y|ies)", r"cap on liabilit"],
            ),
            _match_risks(
                risks,
                ["unlimited_liability", "uncapped_damages", "missing_limitation_of_liability"],
            ),
            "No liability cap was found; financial exposure may be uncapped.",
            "A liability limitation clause is present.",
            "Negotiate a liability cap tied to fees paid before financial sign-off.",
            analysis_ready,
        ),
        _auto_renewal_check(contract, risks),
        _dates_check(contract, "advisory", "attention"),
        _assess(
            "taxes",
            "Taxes, expenses & withholdings",
            "Are taxes, expenses and withholding obligations allocated correctly?",
            "advisory",
            _match_clauses(
                clauses,
                ["taxes", "expenses"],
                [r"\btax(?:es)?\b", r"\bVAT\b", r"\bGST\b", r"withhold", r"expenses"],
            ),
            _match_risks(risks, []),
            "No tax, expense or withholding clause was found.",
            "Tax and expense responsibilities are documented.",
            "Confirm withholding, GST/VAT and reimbursable-expense treatment.",
            analysis_ready,
            missing_status="attention",
        ),
    ]


def _manager_checks(contract, clauses, risks, obligations, analysis_ready):
    owner_id = getattr(contract, "owner_id", None)
    department = getattr(contract, "department", None)
    ownership_evidence = [
        _meta_evidence("Contract owner", "Assigned" if owner_id else "Unassigned"),
        _meta_evidence("Department", department or "Not recorded"),
    ]
    if not owner_id:
        ownership = _make(
            "ownership",
            "Business ownership",
            "Is a business owner and department accountable for this contract?",
            "blocking",
            "fail",
            "No contract owner is assigned.",
            "Assign a contract owner before operational sign-off.",
            ownership_evidence,
        )
    elif not department:
        ownership = _make(
            "ownership",
            "Business ownership",
            "Is a business owner and department accountable for this contract?",
            "advisory",
            "attention",
            "An owner is assigned but no department is recorded.",
            "Set the owning department so obligations and renewals can be routed.",
            ownership_evidence,
        )
    else:
        ownership = _make(
            "ownership",
            "Business ownership",
            "Is a business owner and department accountable for this contract?",
            "advisory",
            "pass",
            f"Owner and {department} department are recorded.",
            None,
            ownership_evidence,
        )

    scope_matches = _match_clauses(
        clauses,
        ["deliverables", "milestones", "acceptance", "change_control", "service_levels"],
        [r"\bscope\b", r"deliverable", r"statement of work", r"\bmilestone", r"acceptance criteria"],
    )
    if not scope_matches and getattr(contract, "contract_type", None) in NO_DELIVERABLES_TYPES:
        scope = _make(
            "scope",
            "Scope & deliverables",
            "Is the business scope, deliverables and acceptance process unambiguous?",
            "blocking",
            "pass",
            "Deliverable scope is not typical for this contract type.",
            None,
            [],
        )
    else:
        scope = _assess(
            "scope",
            "Scope & deliverables",
            "Is the business scope, deliverables and acceptance process unambiguous?",
            "blocking",
            scope_matches,
            _match_risks(risks, []),
            "No scope, deliverables or acceptance clause was found.",
            "Scope and acceptance terms are documented.",
            "Attach or reference a statement of work with measurable deliverables and acceptance criteria.",
            analysis_ready,
        )

    return [
        ownership,
        scope,
        _assess(
            "service_levels",
            "Performance & service levels",
            "Are performance standards measurable, with remedies if they are missed?",
            "advisory",
            _match_clauses(
                clauses,
                ["service_levels", "warranty"],
                [r"service level", r"\bSLA\b", r"performance standard", r"service credit", r"remedy"],
            ),
            _match_risks(risks, ["service_level_missing"]),
            "No service-level or performance-standard clause was found.",
            "Performance standards are documented.",
            "Add measurable SLAs with service credits or other remedies.",
            analysis_ready,
            missing_status="attention",
        ),
        _auto_renewal_check(contract, risks),
        _dates_check(contract, "blocking", "fail"),
        _obligations_check(obligations, analysis_ready),
        _risk_only_check(
            "commercial_risk",
            "Commercial & operational risks",
            "Which operational risks need a business decision before approval?",
            "blocking",
            _match_risks(
                risks,
                [
                    "service_level_missing",
                    "auto_renewal_short_notice",
                    "unilateral_termination",
                    "force_majeure_overbroad",
                    "exclusivity_without_compensation",
                    "onerous_payment_terms",
                ],
            ),
            "No additional commercial or operational risk patterns were detected.",
            "Decide whether to accept or negotiate the flagged commercial terms.",
            analysis_ready,
        ),
    ]


def _compliance_checks(contract, clauses, risks, obligations, analysis_ready):
    return [
        _assess(
            "data_protection",
            "Data protection",
            "If personal data is processed, are GDPR/CCPA terms and a DPA in place?",
            "advisory",
            _match_clauses(
                clauses,
                ["data_protection"],
                [r"personal data", r"GDPR", r"CCPA", r"data processing", r"\bDPA\b"],
            ),
            _match_risks(risks, ["missing_data_protection"]),
            "No data-protection or data-processing language was found. Confirm whether personal data is involved.",
            "Data-protection commitments are documented.",
            "Add GDPR/CCPA-aligned processing terms and a DPA if personal data is involved.",
            analysis_ready,
            missing_status="attention",
        ),
        _assess(
            "confidentiality",
            "Confidentiality & NDA",
            "Are confidentiality obligations sufficient and enforceable?",
            "advisory",
            _match_clauses(
                clauses,
                ["confidentiality"],
                [r"confidential", r"non-disclosure", r"trade secret"],
            ),
            _match_risks(risks, []),
            "No confidentiality clause was found.",
            "Confidentiality obligations are documented.",
            "Add mutual confidentiality obligations with a defined term and permitted disclosures.",
            analysis_ready,
            missing_status="attention",
        ),
        _assess(
            "security",
            "Security & audit rights",
            "Are security controls and audit rights proportionate and verifiable?",
            "advisory",
            _match_clauses(
                clauses,
                ["audit_rights", "insurance", "compliance"],
                [r"\bsecurity\b", r"audit right", r"penetration test", r"ISO 27001", r"SOC 2", r"encrypt"],
            ),
            _match_risks(risks, ["audit_rights_unlimited"]),
            "No security, insurance or audit-right clause was found.",
            "Security and audit obligations are documented.",
            "Limit audits to reasonable notice and scope, and require evidence-based security controls.",
            analysis_ready,
            missing_status="attention",
        ),
        _assess(
            "regulatory",
            "Regulatory obligations",
            "Are applicable anti-bribery, sanctions and export-control obligations addressed?",
            "advisory",
            _match_clauses(
                clauses,
                ["compliance"],
                [r"anti[- ]bribery", r"FCPA", r"sanction", r"export control", r"\bAML\b", r"regulatory"],
            ),
            _match_risks(risks, []),
            "No regulatory-compliance clause was found.",
            "Regulatory obligations are documented.",
            "Confirm the applicable regimes and add flow-down obligations where required.",
            analysis_ready,
            missing_status="attention",
        ),
        _assess(
            "third_party",
            "Third parties & assignment",
            "Are subcontractors, affiliates and assignment controlled with consent?",
            "advisory",
            _match_clauses(
                clauses,
                ["assignment"],
                [r"subprocessor", r"subcontract", r"third[- ]party", r"assignment", r"affiliate"],
            ),
            _match_risks(risks, ["assignment_without_consent"]),
            "No assignment or third-party/subprocessor clause was found.",
            "Assignment and third-party controls are documented.",
            "Require written consent for assignment and flow-down obligations to subprocessors.",
            analysis_ready,
            missing_status="attention",
        ),
        _assess(
            "breach_notification",
            "Breach notification",
            "Is there a defined incident-notification timeline and response process?",
            "advisory",
            _match_clauses(
                clauses,
                ["data_protection"],
                [r"breach notification", r"security incident", r"incident response", r"notify.*breach"],
            ),
            _match_risks(risks, ["missing_data_protection"]),
            "No breach-notification or incident-response obligation was found.",
            "Incident-notification obligations are documented.",
            "Require notification without undue delay and within a defined maximum window.",
            analysis_ready,
            missing_status="attention",
        ),
        _risk_only_check(
            "compliance_risk",
            "Residual compliance-risk findings",
            "Are any remaining compliance or security findings acceptable?",
            "blocking",
            _match_risks(
                risks,
                [
                    "missing_data_protection",
                    "audit_rights_unlimited",
                    "assignment_without_consent",
                    "foreign_jurisdiction",
                ],
            ),
            "No additional compliance or security risk patterns were detected.",
            "Resolve or formally accept the flagged compliance findings.",
            analysis_ready,
        ),
    ]


def _auto_renewal_check(contract: Any, risks: Sequence[Any]) -> Dict[str, Any]:
    auto_renew = bool(getattr(contract, "auto_renew", False))
    notice = getattr(contract, "renewal_notice_days", None)
    expiration = getattr(contract, "expiration_date", None)
    evidence = [
        _meta_evidence("Auto-renewal", "Yes" if auto_renew else "No"),
        _meta_evidence(
            "Renewal notice",
            f"{notice} days" if notice is not None else "Not recorded",
        ),
    ]
    if expiration:
        evidence.append(_meta_evidence("Expiration date", _fmt_date(expiration) or "Not recorded"))

    risk_matches = _match_risks(risks, ["auto_renewal_short_notice"])
    if not auto_renew:
        detail = "No automatic renewal commitment is recorded"
        if expiration:
            detail += f"; the contract expires on {_fmt_date(expiration)}"
        return _make(
            "auto_renewal",
            "Auto-renewal & notice",
            "Will the contract renew automatically, and is the notice window manageable?",
            "advisory",
            "pass",
            detail + ".",
            None,
            evidence + _risk_evidence(risk_matches),
        )

    if risk_matches or notice is None or int(notice) < 60:
        if notice is None:
            finding = "The contract auto-renews and no renewal notice period is recorded."
        else:
            finding = f"The contract auto-renews; only {notice} days' notice is required to stop it."
        return _make(
            "auto_renewal",
            "Auto-renewal & notice",
            "Will the contract renew automatically, and is the notice window manageable?",
            "advisory",
            "attention",
            finding,
            "Diarise the cancellation deadline and confirm the notice window is long enough to act.",
            evidence + _risk_evidence(risk_matches),
        )

    finding = f"The contract auto-renews with {notice} days' notice."
    if expiration:
        finding += f" The cancellation deadline falls before {_fmt_date(expiration)}."
    return _make(
        "auto_renewal",
        "Auto-renewal & notice",
        "Will the contract renew automatically, and is the notice window manageable?",
        "advisory",
        "pass",
        finding,
        None,
        evidence,
    )


def _dates_check(contract: Any, severity: str, missing_status: str) -> Dict[str, Any]:
    effective = getattr(contract, "effective_date", None)
    expiration = getattr(contract, "expiration_date", None)
    evidence = [
        _meta_evidence("Effective date", _fmt_date(effective) or "Not recorded"),
        _meta_evidence("Expiration date", _fmt_date(expiration) or "Not recorded"),
    ]

    if not expiration:
        return _make(
            "term_dates",
            "Term & expiry",
            "Are the effective and expiration dates recorded and realistic?",
            severity,
            missing_status,
            "No expiration date is recorded, so the commitment cannot be scheduled.",
            "Record the expiration date and renewal window.",
            evidence,
        )
    if effective and expiration <= effective:
        return _make(
            "term_dates",
            "Term & expiry",
            "Are the effective and expiration dates recorded and realistic?",
            severity,
            "fail",
            "The expiration date is on or before the effective date.",
            "Correct the contract dates before sign-off.",
            evidence,
        )
    days = _days_until(expiration)
    if days is not None and days < 0:
        return _make(
            "term_dates",
            "Term & expiry",
            "Are the effective and expiration dates recorded and realistic?",
            severity,
            "attention",
            f"The contract expired {abs(days)} day(s) ago.",
            "Confirm whether the contract has expired or a renewal/extension is required.",
            evidence,
        )
    if days is not None and days <= 60:
        return _make(
            "term_dates",
            "Term & expiry",
            "Are the effective and expiration dates recorded and realistic?",
            severity,
            "attention",
            f"Only {days} day(s) remain before expiry.",
            "Decide whether to renew, renegotiate or let the contract expire.",
            evidence,
        )
    suffix = f" ({days} days left)" if days is not None else ""
    return _make(
        "term_dates",
        "Term & expiry",
        "Are the effective and expiration dates recorded and realistic?",
        severity,
        "pass",
        f"The contract runs until {_fmt_date(expiration)}{suffix}.",
        None,
        evidence,
    )


def _obligations_check(obligations: Sequence[Any], analysis_ready: bool) -> Dict[str, Any]:
    evidence = _obligation_evidence(obligations)
    if not obligations:
        return _make(
            "obligations",
            "Operational obligations",
            "Are delivery, reporting and other ongoing obligations captured and owned?",
            "advisory",
            "attention",
            "No operational obligations were extracted for this contract.",
            "Confirm the ongoing duties manually and record any missing obligations.",
            evidence,
        )

    high_priority = [
        o for o in obligations if (getattr(o, "priority", None) or "").lower() == "high"
    ]
    unowned = [o for o in obligations if not getattr(o, "owner_id", None)]
    if high_priority:
        finding = (
            f"{len(obligations)} obligation(s) detected, including {len(high_priority)} high-priority item(s)."
        )
        if unowned:
            finding += f" {len(unowned)} are not yet assigned to an owner."
        return _make(
            "obligations",
            "Operational obligations",
            "Are delivery, reporting and other ongoing obligations captured and owned?",
            "advisory",
            "attention",
            finding,
            "Assign owners and due dates for the high-priority obligations.",
            evidence,
        )

    return _make(
        "obligations",
        "Operational obligations",
        "Are delivery, reporting and other ongoing obligations captured and owned?",
        "advisory",
        "pass",
        f"{len(obligations)} obligation(s) detected and available for tracking.",
        None,
        evidence,
    )


_BUILDERS = {
    "legal": _legal_checks,
    "finance": _finance_checks,
    "manager": _manager_checks,
    "compliance_security": _compliance_checks,
}

ROLE_RISK_TYPES = {
    "legal": [
        "unlimited_liability",
        "uncapped_damages",
        "missing_limitation_of_liability",
        "broad_indemnification",
        "non_compete_overbroad",
        "ip_assignment_employee",
        "perpetual_license",
        "unilateral_termination",
        "assignment_without_consent",
        "foreign_jurisdiction",
        "liquidated_damages_excessive",
        "ip_warranty_missing",
        "exclusivity_without_compensation",
        "waiver_of_jury_trial",
        "force_majeure_overbroad",
    ],
    "finance": [
        "unlimited_liability",
        "uncapped_damages",
        "missing_limitation_of_liability",
        "short_payment_terms",
        "onerous_payment_terms",
        "auto_renewal_short_notice",
        "liquidated_damages_excessive",
        "exclusivity_without_compensation",
    ],
    "manager": [
        "service_level_missing",
        "auto_renewal_short_notice",
        "unilateral_termination",
        "force_majeure_overbroad",
        "exclusivity_without_compensation",
        "onerous_payment_terms",
        "high_risk_language_density",
    ],
    "compliance_security": [
        "missing_data_protection",
        "audit_rights_unlimited",
        "assignment_without_consent",
        "foreign_jurisdiction",
        "high_risk_language_density",
    ],
}


def _risk_payload(risk: Any) -> Dict[str, Any]:
    risk_id = getattr(risk, "id", None)
    return {
        "id": str(risk_id) if risk_id else "",
        "title": getattr(risk, "title", None) or "Risk finding",
        "severity": getattr(risk, "severity", None) or "medium",
        "score_total": round(float(getattr(risk, "score_total", 0) or 0), 2),
        "description": getattr(risk, "description", None) or "",
        "recommendation": getattr(risk, "recommendation", None),
        "source_excerpt": _excerpt(getattr(risk, "source_excerpt", None), 400),
        "source_page": getattr(risk, "source_page", None),
        "finding_type": getattr(risk, "finding_type", None),
    }


def build_packet(
    contract: Any,
    role: str,
    clauses: Sequence[Any],
    risks: Sequence[Any],
    obligations: Sequence[Any],
    analysis_ready: bool,
) -> Dict[str, Any]:
    """Build the role packet for a contract. Pure: no database writes."""
    if role not in REVIEW_ROLES:
        raise ValueError(f"Unknown review role: {role}")

    checks = _BUILDERS[role](contract, clauses, risks, obligations, analysis_ready)
    passed = sum(1 for c in checks if c["status"] == "pass")
    attention = sum(1 for c in checks if c["status"] == "attention")
    failed = sum(1 for c in checks if c["status"] == "fail")
    total = len(checks)
    score = round(100 * (passed + 0.5 * attention) / total) if total else 0

    if failed:
        recommendation = "block"
        headline = (
            f"{failed} blocking check(s) need resolution before this contract can be approved."
        )
        blockers = [c["label"] for c in checks if c["status"] == "fail"]
    elif attention:
        recommendation = "review"
        headline = (
            f"{passed} of {total} checks passed; {attention} need reviewer judgement."
        )
        blockers = []
    else:
        recommendation = "proceed"
        headline = f"All {total} automated checks passed. This contract is ready for sign-off."
        blockers = []

    focus_types = set(ROLE_RISK_TYPES.get(role, []))
    focus_risks = [r for r in risks if getattr(r, "finding_type", None) in focus_types]
    focus_risks.sort(
        key=lambda r: (
            SEVERITY_RANK.get(getattr(r, "severity", ""), 0),
            float(getattr(r, "score_total", 0) or 0),
        ),
        reverse=True,
    )

    return {
        "contract_id": str(getattr(contract, "id", "")),
        "role": role,
        "role_label": ROLE_LABELS[role],
        "contract_title": getattr(contract, "title", "") or "",
        "contract_number": getattr(contract, "contract_number", "") or "",
        "status": getattr(contract, "status", "") or "",
        "risk_level": getattr(contract, "risk_level", "") or "low",
        "risk_score": round(float(getattr(contract, "risk_score", 0) or 0), 1),
        "value_amount": getattr(contract, "value_amount", None),
        "value_currency": getattr(contract, "value_currency", None),
        "counterparty": getattr(contract, "counterparty", None),
        "analysis_ready": analysis_ready,
        "generated_at": datetime.now(timezone.utc),
        "summary": {
            "readiness_score": score,
            "recommendation": recommendation,
            "headline": headline,
            "passed": passed,
            "attention": attention,
            "failed": failed,
            "total": total,
            "blockers": blockers,
            "warnings": [c["label"] for c in checks if c["status"] == "attention"],
        },
        "checks": checks,
        "focus_risks": [_risk_payload(r) for r in focus_risks[:6]],
    }
