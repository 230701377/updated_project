"""Deterministic synthetic demo data seed (Phase 6).

Creates clearly marked synthetic business data for local demos and vivas:

* 5 synthetic company profiles (one per policy scenario; roles as data only)
* 10 counterparties (10 organizations, each with 1 primary contact)
* 5 synthetic templates (NDA, MSA, SOW, Vendor, Service)
* 20 synthetic contracts (5 each for supplier, service_provider, customer and
  purchaser)
* 5 approval scenarios: pending Legal, Legal approved / Manager pending,
  fully approved (ready to activate), rejected with comment, changes requested
  with comment.

Every created row is marked with ``is_synthetic=true`` where the table has the
flag and has the ``[SYNTHETIC]`` marker / ``SYN-DEMO-`` number prefix. The seed
is idempotent: it finds rows by deterministic IDs, stable names or contract
numbers, never deletes existing data and never overwrites non-synthetic rows.

The seed makes no network or LLM calls. It uses the existing local parser,
clause classifier, risk detector and workflow engine so the demo needs no
special code path. Synthetic contracts/organizations are placed in the existing
default company so the standard demo logins can see them; the five synthetic
company profiles exist as separate scenario profiles.

Run:

    cd backend
    .venv/Scripts/python.exe -m alembic upgrade head
    .venv/Scripts/python.exe scripts/seed_synthetic_demo.py
"""
from __future__ import annotations

import os
import random
import sys
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import or_

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.db.session import SessionLocal
from app.models.models import (
    Approval,
    ApprovalDecision,
    Clause,
    CompanyProfile,
    Contact,
    Contract,
    ContractTemplate,
    ContractVersion,
    Obligation,
    Organization,
    RiskFinding,
    User,
)
from app.services import company_policy, company_scope
from app.services.ai.clauses import classify_clauses_batch, extract_clauses
from app.services.ai.risk import detect_risks, overall_risk_score
from app.services.audit.chain import append as audit_append
from app.services.parser import parse_document
from app.services.storage import get_storage, sha256_bytes
from app.services.workflow.engine import decide, select_workflow_for, start_workflow

FIXED_SEED = 20261217
PREFIX = "[SYNTHETIC]"
CONTRACT_NUMBER_PREFIX = "SYN-DEMO-"
DEMO_EMAIL_DOMAIN = "synthetic.example.invalid"

EXPECTED_COUNTS = {
    "company_profiles": 5,
    "organizations": 10,
    "contacts": 10,
    "templates": 5,
    "contracts": 20,
    "approval_scenarios": 5,
}

COMPANY_SPECS = [
    {
        "key": "company-1",
        "name": f"{PREFIX} Meridian Manufacturing",
        "industry": "Manufacturing",
        "default_role": "supplier",
        "settings": {"max_payment_days": 45, "liability_cap_months": 12},
    },
    {
        "key": "company-2",
        "name": f"{PREFIX} Harbor Cloud Services",
        "industry": "Technology Services",
        "default_role": "service_provider",
        "settings": {"max_payment_days": 30, "liability_cap_months": 12},
    },
    {
        "key": "company-3",
        "name": f"{PREFIX} Summit Retail Group",
        "industry": "Retail",
        "default_role": "customer",
        "settings": {"max_payment_days": 45, "liability_cap_months": 24},
    },
    {
        "key": "company-4",
        "name": f"{PREFIX} Atlas Procurement Partners",
        "industry": "Procurement",
        "default_role": "purchaser",
        "settings": {"max_payment_days": 60, "liability_cap_months": 12},
    },
    {
        "key": "company-5",
        "name": f"{PREFIX} Orbit Logistics",
        "industry": "Logistics",
        "default_role": "supplier",
        "settings": {"max_payment_days": 30, "liability_cap_months": 6},
    },
]

ORG_SPECS = [
    {
        "key": "org-1",
        "name": f"{PREFIX} Northstar Components Ltd",
        "type": "supplier",
        "registration_ref": "SYN-REG-001",
        "contact_name": f"{PREFIX} Maya Rao",
        "contact_title": "Head of Sales",
        "contact_email": f"maya.rao@{DEMO_EMAIL_DOMAIN}",
        "contact_phone": "+1 555 0101",
    },
    {
        "key": "org-2",
        "name": f"{PREFIX} Harbor Cloud Services",
        "type": "vendor",
        "registration_ref": "SYN-REG-002",
        "contact_name": f"{PREFIX} Daniel Kim",
        "contact_title": "Account Director",
        "contact_email": f"daniel.kim@{DEMO_EMAIL_DOMAIN}",
        "contact_phone": "+1 555 0102",
    },
    {
        "key": "org-3",
        "name": f"{PREFIX} Summit Retail Group",
        "type": "customer",
        "registration_ref": "SYN-REG-003",
        "contact_name": f"{PREFIX} Priya Nair",
        "contact_title": "Procurement Manager",
        "contact_email": f"priya.nair@{DEMO_EMAIL_DOMAIN}",
        "contact_phone": "+1 555 0103",
    },
    {
        "key": "org-4",
        "name": f"{PREFIX} Atlas Procurement Partners",
        "type": "partner",
        "registration_ref": "SYN-REG-004",
        "contact_name": f"{PREFIX} Omar Hassan",
        "contact_title": "Category Lead",
        "contact_email": f"omar.hassan@{DEMO_EMAIL_DOMAIN}",
        "contact_phone": "+1 555 0104",
    },
    {
        "key": "org-5",
        "name": f"{PREFIX} Orbit Logistics",
        "type": "vendor",
        "registration_ref": "SYN-REG-005",
        "contact_name": f"{PREFIX} Elena Petrova",
        "contact_title": "Operations Manager",
        "contact_email": f"elena.petrova@{DEMO_EMAIL_DOMAIN}",
        "contact_phone": "+1 555 0105",
    },
    {
        "key": "org-6",
        "name": f"{PREFIX} BluePeak Consulting",
        "type": "vendor",
        "registration_ref": "SYN-REG-006",
        "contact_name": f"{PREFIX} Samuel Okafor",
        "contact_title": "Engagement Partner",
        "contact_email": f"samuel.okafor@{DEMO_EMAIL_DOMAIN}",
        "contact_phone": "+1 555 0106",
    },
    {
        "key": "org-7",
        "name": f"{PREFIX} Cedar Financial Services",
        "type": "customer",
        "registration_ref": "SYN-REG-007",
        "contact_name": f"{PREFIX} Hannah Lee",
        "contact_title": "Vendor Manager",
        "contact_email": f"hannah.lee@{DEMO_EMAIL_DOMAIN}",
        "contact_phone": "+1 555 0107",
    },
    {
        "key": "org-8",
        "name": f"{PREFIX} Flint Manufacturing Co",
        "type": "supplier",
        "registration_ref": "SYN-REG-008",
        "contact_name": f"{PREFIX} Arjun Mehta",
        "contact_title": "Commercial Manager",
        "contact_email": f"arjun.mehta@{DEMO_EMAIL_DOMAIN}",
        "contact_phone": "+1 555 0108",
    },
    {
        "key": "org-9",
        "name": f"{PREFIX} Alder Security Systems",
        "type": "vendor",
        "registration_ref": "SYN-REG-009",
        "contact_name": f"{PREFIX} Sofia Alvarez",
        "contact_title": "Client Partner",
        "contact_email": f"sofia.alvarez@{DEMO_EMAIL_DOMAIN}",
        "contact_phone": "+1 555 0109",
    },
    {
        "key": "org-10",
        "name": f"{PREFIX} Riverstone Facilities",
        "type": "vendor",
        "registration_ref": "SYN-REG-010",
        "contact_name": f"{PREFIX} David Chen",
        "contact_title": "Regional Manager",
        "contact_email": f"david.chen@{DEMO_EMAIL_DOMAIN}",
        "contact_phone": "+1 555 0110",
    },
]

TEMPLATE_SPECS = [
    {
        "key": "tpl-nda",
        "name": f"{PREFIX} NDA Demo Template",
        "contract_type": "nda",
        "template_key": "synthetic_demo_nda",
        "description": "Synthetic demo mutual non-disclosure agreement template.",
        "required_clauses": ["confidentiality", "term", "governing_law"],
        "recommended_clauses": ["entire_agreement", "notices"],
    },
    {
        "key": "tpl-msa",
        "name": f"{PREFIX} MSA Demo Template",
        "contract_type": "msa",
        "template_key": "synthetic_demo_msa",
        "description": "Synthetic demo master services agreement template.",
        "required_clauses": ["term", "payment_terms", "limitation_of_liability", "confidentiality"],
        "recommended_clauses": ["data_protection", "termination", "governing_law"],
    },
    {
        "key": "tpl-sow",
        "name": f"{PREFIX} SOW Demo Template",
        "contract_type": "sow",
        "template_key": "synthetic_demo_sow",
        "description": "Synthetic demo statement of work template.",
        "required_clauses": ["deliverables", "milestones", "acceptance", "payment_terms"],
        "recommended_clauses": ["change_control", "governing_law"],
    },
    {
        "key": "tpl-vendor",
        "name": f"{PREFIX} Vendor Demo Template",
        "contract_type": "vendor",
        "template_key": "synthetic_demo_vendor",
        "description": "Synthetic demo vendor services agreement template.",
        "required_clauses": ["payment_terms", "term", "limitation_of_liability", "warranty"],
        "recommended_clauses": ["insurance", "compliance", "governing_law"],
    },
    {
        "key": "tpl-service",
        "name": f"{PREFIX} Service Demo Template",
        "contract_type": "service",
        "template_key": "synthetic_demo_service",
        "description": "Synthetic demo service agreement template.",
        "required_clauses": ["deliverables", "service_levels", "data_protection", "payment_terms"],
        "recommended_clauses": ["auto_renewal", "termination", "governing_law"],
    },
]

TYPE_LABELS = {
    "nda": "NDA",
    "msa": "MSA",
    "sow": "SOW",
    "vendor": "Vendor Agreement",
    "service": "Service Agreement",
}

TYPE_SEQUENCE = ["nda", "msa", "sow", "vendor", "service"] * 4
ROLE_SEQUENCE = ["supplier", "service_provider", "customer", "purchaser"] * 5
DEPARTMENTS = [
    "Procurement", "Legal", "Finance", "Operations", "IT", "Marketing",
    "Supply Chain", "Facilities", "Security", "Sales",
]
VALUES = [
    125000.0, 240000.0, 96000.0, 180000.0, 420000.0,
    310000.0, 78000.0, 560000.0, 145000.0, 265000.0,
    89000.0, 735000.0, 152000.0, 205000.0, 338000.0,
    61000.0, 495000.0, 170000.0, 288000.0, 410000.0,
]

# Five approval scenarios. Indices refer to the 20 synthetic contracts.
SCENARIO_SPECS = {
    0: {
        "key": "pending_legal",
        "title_suffix": "pending Legal review",
        "action": "pending_legal",
        "comment": "Synthetic demo: waiting for Legal review.",
    },
    1: {
        "key": "legal_approved_manager_pending",
        "title_suffix": "Legal approved, waiting for Manager",
        "action": "manager_pending",
        "comment": "Synthetic demo: Legal approved; Manager review is next.",
    },
    2: {
        "key": "approved_not_active",
        "title_suffix": "approved, ready to activate",
        "action": "approved",
        "comment": "Synthetic demo: all approval steps approved.",
    },
    3: {
        "key": "rejected_legal",
        "title_suffix": "rejected by Legal",
        "action": "rejected",
        "comment": (
            "Synthetic demo rejection: unlimited liability and one-sided "
            "indemnification are not acceptable. Add a mutual liability cap."
        ),
    },
    4: {
        "key": "changes_requested_legal",
        "title_suffix": "changes requested by Legal",
        "action": "changes_requested",
        "comment": (
            "Synthetic demo change request: change payment terms from Net 5 to "
            "Net 30 and add mutual data-protection commitments."
        ),
    },
}

# Status/expiry plans for the 15 non-approval contracts (indices 5-19).
OTHER_PLAN = {
    5: {"status": "active", "expiry_days": 20, "auto_renew": False},
    6: {"status": "active", "expiry_days": 45, "auto_renew": True},
    7: {"status": "active", "expiry_days": 75, "auto_renew": False},
    8: {"status": "active", "expiry_days": 200, "auto_renew": True},
    9: {"status": "active", "expiry_days": 400, "auto_renew": False},
    10: {"status": "active", "expiry_days": 30, "auto_renew": False},
    11: {"status": "expired", "expiry_days": -10, "auto_renew": False},
    12: {"status": "draft", "expiry_days": 365, "auto_renew": False},
    13: {"status": "draft", "expiry_days": 180, "auto_renew": False},
    14: {"status": "analysis_complete", "expiry_days": 90, "auto_renew": False},
    15: {"status": "active", "expiry_days": 120, "auto_renew": True},
    16: {"status": "active", "expiry_days": 300, "auto_renew": False},
    17: {"status": "active", "expiry_days": 500, "auto_renew": True},
    18: {"status": "active", "expiry_days": 700, "auto_renew": False},
    19: {"status": "active", "expiry_days": 90, "auto_renew": True},
}

REQUIRED_SEED_EMAILS = [
    "admin@acme.io",
    "requester@acme.io",
    "legal@acme.io",
    "manager@acme.io",
    "finance@acme.io",
    "compliance@acme.io",
]


def stable_id(key: str) -> str:
    """Stable UUID for a synthetic seed key (idempotent re-runs)."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"https://synthetic-demo.invalid/{key}"))


def _contract_number(index: int) -> str:
    return f"{CONTRACT_NUMBER_PREFIX}{index + 1:03d}"


def _scenario_body(our_name: str, counterparty: str) -> str:
    """Risky demo text that produces real rule/ML/NLP findings with blocks."""
    return f"""SYNTHETIC DEMO VENDOR SERVICES AGREEMENT - {counterparty}

This Vendor Services Agreement is entered into between {our_name} ("Customer") and {counterparty} ("Vendor"). This is synthetic demo data, not a real contract.

1. Exclusivity.
Vendor is appointed as the exclusive provider of freight services for Customer without additional compensation. Customer shall not engage another provider without Vendor's written consent.

2. Fees and Payment.
All invoices are payable Net 5 from the invoice date. Late payments accrue interest at 2% per month.

3. Limitation of Liability.
In no event shall Vendor's liability exceed the fees paid in the one month preceding the claim. Customer's liability under this Agreement shall be unlimited.

4. Termination.
Vendor may terminate this Agreement at any time at its sole discretion upon written notice.

5. Indemnification.
Customer shall indemnify, defend and hold harmless Vendor from any and all losses, claims and liabilities arising from or related to the Services.

6. Data Protection.
There is no reference to GDPR or CCPA compliance in this Agreement. The parties agree to address data protection as needed.

7. Auto-Renewal.
This Agreement shall automatically renew for additional twelve-month terms unless either party gives thirty (30) days written notice before the end of the term.

8. Governing Law.
This Agreement is governed by the laws of the State of Texas.
"""


def _clean_body(contract_type: str, our_name: str, counterparty: str, expiration: datetime) -> str:
    label = TYPE_LABELS.get(contract_type, contract_type)
    return f"""SYNTHETIC DEMO {label.upper()} - {counterparty}

This synthetic demo {label} is entered into between {our_name} ("Company") and {counterparty} ("Counterparty"). This is synthetic demo data, not a real contract. The Expiration Date is {expiration.strftime('%B %d, %Y')}.

1. Services.
Counterparty shall provide the services described in this agreement in a professional and workmanlike manner.

2. Fees and Payment.
All undisputed invoices are payable Net 30 from the invoice date.

3. Term.
This agreement starts on the Effective Date and ends on the Expiration Date unless renewed in writing.

4. Limitation of Liability.
Each party's liability shall not exceed the fees paid in the twelve months preceding the claim.

5. Termination.
Either party may terminate this agreement for material breach with thirty days written notice and a cure period.

6. Data Protection.
Each party shall comply with applicable data protection laws and protect confidential information.

7. Governing Law.
This agreement is governed by the laws of the State of Delaware.
"""


def _ensure_companies(db, actor, created: Dict[str, int]) -> Dict[str, CompanyProfile]:
    out: Dict[str, CompanyProfile] = {}
    for spec in COMPANY_SPECS:
        sid = stable_id(spec["key"])
        row = db.query(CompanyProfile).filter(CompanyProfile.id == sid).first()
        if row is None:
            row = (
                db.query(CompanyProfile)
                .filter(CompanyProfile.name == spec["name"])
                .first()
            )
        if row is None:
            row = CompanyProfile(
                id=sid,
                name=spec["name"],
                industry=spec["industry"],
                default_role=spec["default_role"],
                settings=company_policy.merge_settings(spec["settings"]),
                is_synthetic=True,
            )
            db.add(row)
            db.flush()
            created["company_profiles"] += 1
            audit_append(
                db,
                actor=actor,
                action="synthetic.seed_company",
                resource_type="company_profile",
                resource_id=str(row.id),
                payload={"name": row.name, "synthetic": True},
            )
        out[spec["key"]] = row
    db.flush()
    return out


def _ensure_organizations(
    db, actor, default_company_id: str, created: Dict[str, int]
) -> Dict[str, Organization]:
    out: Dict[str, Organization] = {}
    for spec in ORG_SPECS:
        sid = stable_id(spec["key"])
        row = db.query(Organization).filter(Organization.id == sid).first()
        if row is None:
            row = (
                db.query(Organization)
                .filter(
                    Organization.company_id == default_company_id,
                    Organization.name == spec["name"],
                )
                .first()
            )
        if row is None:
            row = Organization(
                id=sid,
                company_id=default_company_id,
                name=spec["name"],
                type=spec["type"],
                registration_ref=spec["registration_ref"],
                notes="Synthetic demo counterparty. Not real business data.",
                is_synthetic=True,
            )
            db.add(row)
            db.flush()
            created["organizations"] += 1
            audit_append(
                db,
                actor=actor,
                action="synthetic.seed_organization",
                resource_type="organization",
                resource_id=str(row.id),
                payload={"name": row.name, "synthetic": True},
            )
        out[spec["key"]] = row
    db.flush()
    return out


def _ensure_contacts(
    db, actor, organizations: Dict[str, Organization], created: Dict[str, int]
) -> Dict[str, Contact]:
    out: Dict[str, Contact] = {}
    for spec in ORG_SPECS:
        org = organizations[spec["key"]]
        contact_key = f"{spec['key']}-contact"
        sid = stable_id(contact_key)
        row = db.query(Contact).filter(Contact.id == sid).first()
        if row is None:
            row = (
                db.query(Contact)
                .filter(
                    Contact.organization_id == org.id,
                    Contact.email == spec["contact_email"],
                )
                .first()
            )
        if row is None:
            row = Contact(
                id=sid,
                organization_id=org.id,
                name=spec["contact_name"],
                email=spec["contact_email"],
                phone=spec["contact_phone"],
                title=spec["contact_title"],
                is_primary=True,
                is_synthetic=True,
            )
            db.add(row)
            db.flush()
            created["contacts"] += 1
            audit_append(
                db,
                actor=actor,
                action="synthetic.seed_contact",
                resource_type="contact",
                resource_id=str(row.id),
                payload={"organization_id": str(org.id), "name": row.name, "synthetic": True},
            )
        out[spec["key"]] = row
    db.flush()
    return out


def _ensure_templates(
    db, actor, created: Dict[str, int]
) -> Dict[str, ContractTemplate]:
    out: Dict[str, ContractTemplate] = {}
    for spec in TEMPLATE_SPECS:
        sid = stable_id(spec["key"])
        row = db.query(ContractTemplate).filter(ContractTemplate.id == sid).first()
        if row is None:
            row = (
                db.query(ContractTemplate)
                .filter(
                    ContractTemplate.template_key == spec["template_key"],
                    ContractTemplate.name == spec["name"],
                )
                .first()
            )
        if row is None:
            body = (
                f"{PREFIX} {spec['name']} - synthetic demo template.\n"
                "This is sample text for demonstration only. It is not legal advice.\n\n"
                + "\n\n".join(
                    f"{i + 1}. {clause}.\nSynthetic demo clause text for {clause}."
                    for i, clause in enumerate(spec["required_clauses"])
                )
            )
            row = ContractTemplate(
                id=sid,
                name=spec["name"],
                contract_type=spec["contract_type"],
                body=body,
                required_clauses=spec["required_clauses"],
                recommended_clauses=spec["recommended_clauses"],
                description=spec["description"],
                template_key=spec["template_key"],
                company_roles=list(company_policy.COMPANY_ROLES),
                fields_schema=[],
                is_synthetic=True,
            )
            db.add(row)
            db.flush()
            created["templates"] += 1
            audit_append(
                db,
                actor=actor,
                action="synthetic.seed_template",
                resource_type="template",
                resource_id=str(row.id),
                payload={"name": row.name, "synthetic": True},
            )
        out[spec["contract_type"]] = row
    db.flush()
    return out


def _plan_for_index(index: int, now: datetime) -> Dict[str, Any]:
    if index in SCENARIO_SPECS:
        scenario = SCENARIO_SPECS[index]
        return {
            "status": "draft",
            "expiration": now + timedelta(days=365),
            "auto_renew": scenario["key"] == "approved_not_active",
            "scenario": scenario,
        }
    plan = OTHER_PLAN[index]
    return {
        "status": plan["status"],
        "expiration": now + timedelta(days=plan["expiry_days"]),
        "auto_renew": plan["auto_renew"],
        "scenario": None,
    }


def _ensure_contract(
    db,
    actor,
    users: Dict[str, User],
    default_company_id: str,
    organizations: Dict[str, Organization],
    contacts: Dict[str, Contact],
    templates: Dict[str, ContractTemplate],
    index: int,
    now: datetime,
    created: Dict[str, int],
) -> tuple[Contract, bool]:
    number = _contract_number(index)
    contract_type = TYPE_SEQUENCE[index]
    role = ROLE_SEQUENCE[index]
    org_spec = ORG_SPECS[index % len(ORG_SPECS)]
    org = organizations[org_spec["key"]]
    contact = contacts[org_spec["key"]]
    template = templates[contract_type]
    plan = _plan_for_index(index, now)
    scenario = plan["scenario"]

    sid = stable_id(f"contract:{number}")
    contract = (
        db.query(Contract)
        .filter(or_(Contract.id == sid, Contract.contract_number == number))
        .first()
    )
    is_new = contract is None
    if is_new:
        owner = users["requester@acme.io"]
        suffix = scenario["title_suffix"] if scenario else plan["status"]
        title = f"{PREFIX} {TYPE_LABELS[contract_type]} - {org.name} ({role}, {suffix})"
        contract = Contract(
            id=sid,
            title=title,
            contract_number=number,
            contract_type=contract_type,
            status=plan["status"],
            counterparty=org.name,
            company_id=default_company_id,
            company_role=role,
            organization_id=org.id,
            primary_contact_id=contact.id,
            owner_id=owner.id,
            assigned_user_id=owner.id,
            uploaded_by_user_id=actor.id,
            department=DEPARTMENTS[index % len(DEPARTMENTS)],
            value_amount=VALUES[index],
            value_currency="USD",
            effective_date=now - timedelta(days=60),
            expiration_date=plan["expiration"],
            auto_renew=bool(plan["auto_renew"]),
            renewal_notice_days=60,
            description=(
                f"{PREFIX} Synthetic demo contract for {role.replace('_', ' ')} "
                f"case. Scenario: {scenario['key'] if scenario else plan['status']}. "
                "Not real business data."
            ),
            tags=["synthetic_demo", contract_type, role],
            template_id=template.id,
            is_amendment=False,
            is_synthetic=True,
            processing_status="COMPLETED",
            processing_step="Synthetic demo seed",
            processing_progress=100,
        )
        db.add(contract)
        db.flush()
        created["contracts"] += 1
        audit_append(
            db,
            actor=actor,
            action="contract.synthetic_seed",
            resource_type="contract",
            resource_id=str(contract.id),
            payload={
                "title": contract.title,
                "contract_number": contract.contract_number,
                "synthetic": True,
                "scenario": scenario["key"] if scenario else plan["status"],
            },
        )
    return contract, is_new


def _ensure_version_and_clauses(db, contract: Contract, users: Dict[str, User]) -> ContractVersion:
    existing = (
        db.query(ContractVersion)
        .filter(
            ContractVersion.contract_id == contract.id,
            ContractVersion.version_number == 1,
        )
        .first()
    )
    if existing is not None:
        return existing

    if contract.contract_number in {_contract_number(i) for i in SCENARIO_SPECS}:
        body = _scenario_body(f"{PREFIX} Meridian Manufacturing", contract.counterparty or "Counterparty")
    else:
        body = _clean_body(
            contract.contract_type,
            f"{PREFIX} Meridian Manufacturing",
            contract.counterparty or "Counterparty",
            contract.expiration_date or datetime.now(timezone.utc),
        )
    filename = f"synthetic_demo_{contract.contract_number.lower()}.txt"
    data = body.encode("utf-8")
    sha = sha256_bytes(data)
    storage_key = f"synthetic-demo/{contract.id}/v1_{sha[:10]}_{filename}"
    try:
        get_storage().put(storage_key, data)
    except Exception as exc:  # local storage can be absent in minimal test setups
        print(f"warning: could not store synthetic demo file for {contract.contract_number}: {exc}")

    text, page_count, page_text, mime = parse_document(filename, data)
    version = ContractVersion(
        contract_id=contract.id,
        version_number=1,
        version_label="synthetic-demo-v1",
        storage_key=storage_key,
        original_filename=filename,
        mime_type=mime,
        size_bytes=len(data),
        sha256_hash=sha,
        page_count=page_count,
        content_text=text,
        change_summary="Synthetic demo document (not real business data).",
        created_by=users["requester@acme.io"].id,
    )
    db.add(version)
    db.flush()

    raw_clauses = extract_clauses(page_text)
    classifications = classify_clauses_batch(raw_clauses)
    clause_rows: List[Clause] = []
    for raw, (category, confidence) in zip(raw_clauses, classifications):
        clause = Clause(
            contract_id=contract.id,
            version_id=version.id,
            clause_number=raw.get("clause_number"),
            heading=raw.get("heading"),
            body=raw["body"],
            category=category,
            confidence=float(confidence),
            page_number=raw.get("page_number"),
            start_offset=raw.get("start_offset"),
            end_offset=raw.get("end_offset"),
        )
        db.add(clause)
        clause_rows.append(clause)
    db.flush()

    # Real deterministic risk detection for the 5 scenario contracts. Findings
    # include the Phase 1/2 mitigation blocks via risk_playbook enrichment.
    if contract.contract_number in {_contract_number(i) for i in SCENARIO_SPECS}:
        clause_dicts = [
            {
                "clause_number": c.clause_number,
                "heading": c.heading,
                "body": c.body,
                "page_number": c.page_number,
                "category": c.category,
                "risk_level": c.risk_level,
            }
            for c in clause_rows
        ]
        company = (
            db.query(CompanyProfile).filter(CompanyProfile.id == contract.company_id).first()
            if contract.company_id else None
        )
        settings = company_policy.merge_settings(company.settings if company else None)
        hits = detect_risks(
            clause_dicts,
            company_role=contract.company_role,
            settings=settings,
        )
        for hit in hits:
            finding = RiskFinding(
                contract_id=contract.id,
                version_id=version.id,
                finding_type=hit.finding_type,
                severity=hit.severity,
                score_rule=hit.score_rule,
                score_nlp=hit.score_nlp,
                score_llm=hit.score_llm,
                score_total=hit.score_total,
                title=hit.title,
                description=hit.description,
                evidence=hit.evidence,
                recommendation=hit.recommendation,
                source_excerpt=hit.source_excerpt,
                source_page=hit.source_page,
                confidence=hit.confidence,
                finding_source=hit.finding_source,
                policy_key=hit.policy_key,
                clause_evidence=hit.clause_evidence,
                business_impact=hit.business_impact,
                mitigation=hit.mitigation,
                mitigation_steps=hit.mitigation_steps,
                alternative_wording=hit.alternative_wording,
                wording_disclaimer=hit.wording_disclaimer or "Draft, for legal review",
                viewpoint_role=hit.viewpoint_role,
                review_status="open",
            )
            for clause in clause_rows:
                if clause.page_number == hit.source_page and hit.source_excerpt:
                    if hit.source_excerpt[:80] in (clause.body or ""):
                        finding.clause_id = clause.id
                        break
            db.add(finding)
        db.flush()
        contract.risk_score, contract.risk_level = overall_risk_score(hits)
    else:
        contract.risk_score = 0.0
        contract.risk_level = "low"
    return version


def _ensure_obligations(db, contract: Contract, now: datetime) -> None:
    if contract.status not in {"active", "approved"}:
        return
    scenario_text = {
        "msa": ("Pay monthly service invoice", "Monthly invoice review and payment under the synthetic MSA."),
        "sow": ("Confirm milestone acceptance", "Review deliverables and confirm milestone acceptance."),
        "vendor": ("Vendor insurance certificate check", "Collect and check the vendor insurance certificate."),
        "service": ("Review service-level report", "Review the monthly service-level report and credits."),
        "nda": ("Review confidentiality obligations", "Confirm confidentiality obligations and return or destroy data."),
    }
    base_title, base_desc = scenario_text.get(contract.contract_type, ("Review contract obligation", "Synthetic demo obligation."))
    specs = [
        (f"{PREFIX} {base_title}", base_desc, now + timedelta(days=7), "high", "open"),
        (f"{PREFIX} Renewal / termination notice check", "Check notice deadline and renewal decision.", now + timedelta(days=30), "medium", "open"),
        (f"{PREFIX} Compliance evidence review", "Review compliance evidence for this synthetic demo contract.", now - timedelta(days=5), "low", "completed"),
    ]
    for i, (title, desc, due, priority, status) in enumerate(specs):
        oid = stable_id(f"obligation:{contract.contract_number}:{i}")
        row = db.query(Obligation).filter(Obligation.id == oid).first()
        if row is None:
            row = Obligation(
                id=oid,
                contract_id=contract.id,
                title=title,
                description=desc,
                owner_id=contract.owner_id,
                responsible_role="legal" if i == 2 else "finance",
                due_date=due,
                cadence="monthly" if i == 0 else "one_time",
                status=status,
                priority=priority,
            )
            db.add(row)
    db.flush()


def _seed_scenario_approvals(
    db, contract: Contract, users: Dict[str, User], now: datetime, created: Dict[str, int]
) -> None:
    scenario = SCENARIO_SPECS.get(int(contract.contract_number.rsplit("-", 1)[-1]) - 1)
    if scenario is None:
        return
    existing = (
        db.query(Approval)
        .filter(Approval.contract_id == contract.id, Approval.superseded_at.is_(None))
        .first()
    )
    if existing is not None:
        return

    workflow = select_workflow_for(db, contract)
    admin = users["admin@acme.io"]
    approvals = start_workflow(db, contract, admin, workflow)
    for ap in approvals:
        ap.is_synthetic = True
    db.flush()

    created["approval_scenarios"] += 1

    def act(step_index: int, actor: User, decision: str, comments: Optional[str] = None) -> None:
        ap = (
            db.query(Approval)
            .filter(
                Approval.contract_id == contract.id,
                Approval.superseded_at.is_(None),
                Approval.step_index == step_index,
            )
            .first()
        )
        if ap is None:
            raise RuntimeError(f"missing approval step {step_index} for {contract.contract_number}")
        decide(db, ap, actor, decision, comments)
        audit_append(
            db,
            actor=actor,
            action=f"approval.{decision}",
            resource_type="approval",
            resource_id=str(ap.id),
            payload={
                "contract_id": str(contract.id),
                "step": ap.step_name,
                "role": ap.required_role,
                "decision": decision,
                "comments": comments,
                "synthetic": True,
            },
        )
        db.commit()
        db.refresh(contract)

    action = scenario["action"]
    if action == "pending_legal":
        first = (
            db.query(Approval)
            .filter(Approval.contract_id == contract.id, Approval.superseded_at.is_(None))
            .order_by(Approval.step_index.asc())
            .first()
        )
        if first is not None:
            first.comments = scenario["comment"]
        db.commit()
    elif action == "manager_pending":
        act(0, users["legal@acme.io"], ApprovalDecision.APPROVED.value,
            "Synthetic demo: Legal review complete.")
        # Leave step 1 pending with a clear waiting note.
        waiting = (
            db.query(Approval)
            .filter(
                Approval.contract_id == contract.id,
                Approval.superseded_at.is_(None),
                Approval.step_index == 1,
            )
            .first()
        )
        if waiting is not None:
            waiting.comments = scenario["comment"]
        db.commit()
    elif action == "approved":
        for idx, email in enumerate(
            ["legal@acme.io", "manager@acme.io", "finance@acme.io", "compliance@acme.io"]
        ):
            act(idx, users[email], ApprovalDecision.APPROVED.value,
                "Synthetic demo: approved in seeded example.")
    elif action == "rejected":
        act(0, users["legal@acme.io"], ApprovalDecision.REJECTED.value, scenario["comment"])
    elif action == "changes_requested":
        act(0, users["legal@acme.io"], ApprovalDecision.CHANGES_REQUESTED.value, scenario["comment"])
    db.flush()


def seed(db, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Idempotently seed synthetic demo data into ``db`` and commit."""
    now = now or datetime.now(timezone.utc).replace(microsecond=0)
    rng = random.Random(FIXED_SEED)  # reserved for deterministic future extensions
    _ = rng

    users: Dict[str, User] = {}
    for email in REQUIRED_SEED_EMAILS:
        user = (
            db.query(User)
            .filter(User.email == email, User.is_active == True)  # noqa: E712
            .first()
        )
        if user is None:
            raise RuntimeError(
                f"seed user {email} is missing or inactive; run scripts/seed.py first"
            )
        users[email] = user
    actor = users["admin@acme.io"]

    default_company = company_scope.ensure_default_company(db)
    db.flush()
    default_company_id = str(default_company.id)

    created = {key: 0 for key in EXPECTED_COUNTS}
    companies = _ensure_companies(db, actor, created)
    organizations = _ensure_organizations(db, actor, default_company_id, created)
    contacts = _ensure_contacts(db, actor, organizations, created)
    templates = _ensure_templates(db, actor, created)

    contracts: List[Contract] = []
    for index in range(20):
        contract, _is_new = _ensure_contract(
            db, actor, users, default_company_id, organizations, contacts,
            templates, index, now, created,
        )
        contracts.append(contract)
    db.commit()

    # Artifacts and obligations (idempotent per contract).
    for contract in contracts:
        _ensure_version_and_clauses(db, contract, users)
        _ensure_obligations(db, contract, now)
    db.commit()

    # Approval scenarios last, using the real workflow engine.
    for contract in contracts:
        _seed_scenario_approvals(db, contract, users, now, created)

    db.commit()
    return {
        "fixed_seed": FIXED_SEED,
        "counts": dict(EXPECTED_COUNTS),
        "created": dict(created),
        "company_ids": {key: str(row.id) for key, row in companies.items()},
        "contract_numbers": [c.contract_number for c in contracts],
    }


def main() -> int:
    db = SessionLocal()
    try:
        result = seed(db)
    except RuntimeError as exc:
        print(f"seed error: {exc}", file=sys.stderr)
        return 2
    finally:
        db.close()

    print("Synthetic demo seed complete.")
    print("Counts:", result["counts"])
    print("Created this run:", result["created"])
    print("Company profiles:", ", ".join(result["company_ids"].values()))
    print("Contracts:", ", ".join(result["contract_numbers"]))
    print("All rows are synthetic demo data with the [SYNTHETIC] prefix and is_synthetic=true.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
