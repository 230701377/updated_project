"""Missing-clause detection by contract type.

A contract can be free of risky wording and still be unacceptable because it
lacks a clause the organisation requires for that kind of agreement: an MSA with
no liability cap, a lease with no insurance obligation, an NDA with no
confidentiality definition. This module checks the categories actually present
in the extracted clauses against a per-type requirement set.

Requirements come from two places, in order:

1. the organisation's playbook (rows marked ``required``/``recommended``), which
   is what an enterprise configures; and
2. the built-in defaults below, used when no playbook row covers the type.

Each missing category becomes one finding with a stable ``finding_type`` of the
form ``missing_clause:<category>`` so it survives regeneration and can be
acknowledged or waived by a reviewer.
"""
from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Sequence

from app.services.ai.risk import RiskHit

#: category -> (display label, why it matters)
CLAUSE_LABELS: Dict[str, str] = {
    "confidentiality": ("Confidentiality", "Protects information exchanged under the agreement."),
    "term": ("Term and duration", "Defines when obligations start and end."),
    "payment_terms": ("Payment terms", "Sets invoicing, due dates and late-payment rules."),
    "termination": ("Termination", "Defines how either party can exit and on what notice."),
    "limitation_of_liability": ("Limitation of liability", "Caps financial exposure and excludes consequential loss."),
    "indemnification": ("Indemnification", "Allocates third-party claim risk between the parties."),
    "intellectual_property": ("Intellectual property", "States who owns deliverables and background IP."),
    "governing_law": ("Governing law", "Determines which law applies to the agreement."),
    "jurisdiction": ("Jurisdiction", "Determines the forum for disputes."),
    "data_protection": ("Data protection", "Covers personal data handling, security and breach notice."),
    "insurance": ("Insurance", "Requires cover appropriate to the risk being taken on."),
    "warranty": ("Warranty", "Sets the standard the deliverables must meet."),
    "service_levels": ("Service levels", "Makes performance measurable and gives remedies."),
    "acceptance": ("Acceptance", "Defines when deliverables are accepted."),
    "deliverables": ("Deliverables", "Identifies what is being provided."),
    "audit_rights": ("Audit rights", "Allows verification of compliance and records."),
    "renewal": ("Renewal", "Defines whether and how the agreement continues."),
    "non_compete": ("Non-compete", "Restricts competing activity during and after the term."),
    "non_solicitation": ("Non-solicitation", "Restricts poaching of staff or customers."),
    "exclusivity": ("Exclusivity", "Defines any exclusive supply or purchase obligation."),
    "force_majeure": ("Force majeure", "Excuses performance for events beyond control."),
    "assignment": ("Assignment", "Controls transfer of the agreement to another entity."),
    "notices": ("Notices", "Sets how formal communications must be delivered."),
    "compliance": ("Compliance", "Commits the parties to applicable laws and regulations."),
    "expenses": ("Expenses", "Defines reimbursable costs."),
    "pricing": ("Pricing", "Establishes the fees payable."),
}

#: contract type -> {category: requirement level}. ``required`` findings are
#: high/medium severity; ``recommended`` ones are low.
TYPE_REQUIREMENTS: Dict[str, Dict[str, str]] = {
    "nda": {
        "confidentiality": "required",
        "term": "required",
        "governing_law": "recommended",
        "termination": "recommended",
    },
    "msa": {
        "payment_terms": "required",
        "termination": "required",
        "limitation_of_liability": "required",
        "indemnification": "required",
        "confidentiality": "required",
        "governing_law": "recommended",
    },
    "sow": {
        "deliverables": "required",
        "payment_terms": "required",
        "acceptance": "required",
        "term": "recommended",
    },
    "vendor": {
        "payment_terms": "required",
        "termination": "required",
        "limitation_of_liability": "required",
        "indemnification": "recommended",
        "warranty": "recommended",
        "governing_law": "recommended",
    },
    "supplier": {
        "payment_terms": "required",
        "termination": "required",
        "limitation_of_liability": "required",
        "indemnification": "recommended",
        "warranty": "recommended",
    },
    "customer": {
        "payment_terms": "required",
        "termination": "required",
        "limitation_of_liability": "required",
        "confidentiality": "recommended",
    },
    "service": {
        "service_levels": "required",
        "payment_terms": "required",
        "termination": "required",
        "limitation_of_liability": "recommended",
        "data_protection": "recommended",
    },
    "license": {
        "intellectual_property": "required",
        "limitation_of_liability": "required",
        "warranty": "recommended",
        "termination": "recommended",
        "governing_law": "recommended",
    },
    "software": {
        "intellectual_property": "required",
        "limitation_of_liability": "required",
        "warranty": "recommended",
        "data_protection": "recommended",
    },
    "lease": {
        "term": "required",
        "payment_terms": "required",
        "termination": "required",
        "insurance": "required",
        "indemnification": "recommended",
    },
    "employment": {
        "term": "required",
        "payment_terms": "required",
        "confidentiality": "required",
        "intellectual_property": "required",
        "termination": "recommended",
    },
    "partnership": {
        "term": "required",
        "confidentiality": "required",
        "termination": "required",
        "governing_law": "recommended",
    },
    # Common upload-form slugs that are not DB contract types.
    "independent_contractor": {
        "term": "required",
        "payment_terms": "required",
        "confidentiality": "required",
        "intellectual_property": "required",
    },
    "business_partner": {
        "term": "required",
        "confidentiality": "required",
        "termination": "required",
    },
    "commercial_lease": {
        "term": "required",
        "payment_terms": "required",
        "insurance": "required",
        "termination": "required",
    },
    "licensing": {
        "intellectual_property": "required",
        "limitation_of_liability": "required",
        "termination": "recommended",
    },
}

#: A missing cap, payment term or termination right is materially worse than a
#: missing notice clause, so required findings start higher for these.
_CRITICAL_CATEGORIES = {
    "limitation_of_liability",
    "indemnification",
    "payment_terms",
    "termination",
    "confidentiality",
    "insurance",
}


def normalize_type(contract_type: Optional[str]) -> str:
    value = (contract_type or "").strip().lower().replace(" ", "_").replace("-", "_")
    if value in TYPE_REQUIREMENTS:
        return value
    aliases = {
        "non_disclosure_agreement": "nda",
        "master_service_agreement": "msa",
        "master_services_agreement": "msa",
        "statement_of_work": "sow",
        "consulting": "service",
        "services": "service",
        "rental": "lease",
        "licence": "license",
        # Residual model classes: a contract stored with one of these must still
        # get the right requirement set, not an empty one.
        "sla": "service",
        "maintenance": "service",
        "procurement": "vendor",
        "purchase": "vendor",
        "software": "license",
        "insurance": "other",
        "other": "",
    }
    return aliases.get(value, value)


def requirements_for(contract_type: Optional[str]) -> Dict[str, str]:
    return dict(TYPE_REQUIREMENTS.get(normalize_type(contract_type), {}))


def _present_categories(clauses: Iterable) -> set[str]:
    present: set[str] = set()
    for clause in clauses:
        category = (
            clause.get("category") if isinstance(clause, dict) else getattr(clause, "category", None)
        )
        if category:
            present.add(str(category).strip().lower())
    return present


def detect_missing_clauses(
    clauses: Sequence,
    contract_type: Optional[str],
    requirements: Optional[Dict[str, str]] = None,
) -> List[RiskHit]:
    """Return one finding per required category that has no clause."""
    if not clauses:
        return []

    required = requirements if requirements is not None else requirements_for(contract_type)
    if not required:
        return []

    present = _present_categories(clauses)
    findings: List[RiskHit] = []

    for category, level in sorted(required.items()):
        if category in present:
            continue
        label, why = CLAUSE_LABELS.get(category, (category.replace("_", " ").title(), "Required clause."))
        if level == "required":
            severity = "high" if category in _CRITICAL_CATEGORIES else "medium"
        else:
            severity = "low"
        findings.append(
            RiskHit(
                finding_type=f"missing_clause:{category}",
                severity=severity,
                score_rule=3.0 if level == "required" else 1.0,
                score_nlp=0.0,
                score_llm=0.0,
                title=f"Missing {label.lower()} clause",
                description=(
                    f"This {normalize_type(contract_type) or 'contract'} has no clause classified as "
                    f"'{category}'. {why}"
                ),
                evidence=f"Absent category: {category} (requirement: {level})",
                recommendation=(
                    f"Add a {label.lower()} clause. "
                    + (
                        "It is required by the playbook for this contract type."
                        if level == "required"
                        else "It is recommended for this contract type."
                    )
                ),
                source_excerpt=None,
                source_page=None,
                confidence=0.95,
            )
        )
    return findings
