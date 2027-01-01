"""Seed five representative contracts with document versions.

Idempotent: re-running updates the existing rows rather than creating
duplicates, keyed on contract title.

Contracts are spread across the canonical type taxonomy so the analytics
"Contracts by type" chart exercises several buckets, and are distributed
across the active contract users so ownership filtering is observable.

Usage:
    python scripts/seed_five_contracts.py
"""
import os
import secrets
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.db.session import SessionLocal
from app.models.models import (
    Contract, ContractVersion, ContractStatus, User,
)
from app.services.storage import get_storage, sha256_bytes
from app.services.parser import parse_document
from app.services.audit.chain import append as audit_append

NOW = datetime.now(timezone.utc)


def gen_number() -> str:
    return f"CT-{NOW.strftime('%Y%m%d')}-{secrets.token_hex(3).upper()}"


# Five contracts covering distinct canonical types and varied lifecycle states.
# owner_email picks the Contract User who will own the contract.
CONTRACTS = [
    {
        "title": "Master Services Agreement - Northwind Logistics",
        "contract_type": "msa",
        "counterparty": "Northwind Logistics Ltd",
        "owner_email": "alice@acme.io",
        "department": "Procurement",
        "value_amount": 480000.0,
        "value_currency": "USD",
        "status": ContractStatus.ACTIVE.value,
        "effective_date": NOW - timedelta(days=420),
        "expiration_date": NOW + timedelta(days=310),
        "auto_renew": True,
        "renewal_notice_days": 60,
        "risk_level": "medium",
        "risk_score": 48.0,
        "description": "Umbrella MSA governing all statements of work with Northwind.",
        "tags": ["strategic", "logistics", "msa"],
        "filename": "northwind_msa.txt",
        "body": """MASTER SERVICES AGREEMENT

This Master Services Agreement (the "Agreement") is entered into by and
between Acme Corporation ("Customer") and Northwind Logistics Ltd ("Supplier").

1. SERVICES. Supplier shall provide freight forwarding, warehousing and
   last-mile delivery services as described in each Statement of Work.

2. TERM AND TERMINATION. This Agreement commences on the Effective Date and
   continues for an initial term of twenty-four (24) months, renewing
   automatically for successive twelve (12) month periods unless either party
   gives sixty (60) days written notice of non-renewal.

3. PAYMENT TERMS. Customer shall pay undisputed invoices within net forty-five
   (45) days of receipt. Late payments accrue interest at 1.5% per month.

4. LIABILITY. Each party's aggregate liability shall not exceed the fees paid
   in the twelve (12) months preceding the claim. Neither party is liable for
   indirect or consequential damages, including loss of profit.

5. INDEMNIFICATION. Supplier shall indemnify Customer against third-party
   claims arising from Supplier's negligence, wilful misconduct, or violation
   of applicable data protection law.

6. DATA PROTECTION. Supplier shall process personal data only on documented
   Customer instructions and shall implement appropriate technical and
   organisational safeguards, including encryption at rest and in transit.

7. INSURANCE. Supplier shall maintain commercial general liability insurance
   of not less than USD 2,000,000 per occurrence.

8. GOVERNING LAW. This Agreement is governed by the laws of the State of
   Delaware, without regard to conflict of laws principles.
""",
    },
    {
        "title": "Mutual Non-Disclosure Agreement - Helios Biotech",
        "contract_type": "nda",
        "counterparty": "Helios Biotech Inc.",
        "owner_email": "bob@acme.io",
        "department": "Research",
        "value_amount": 0.0,
        "value_currency": "USD",
        "status": ContractStatus.PENDING_APPROVAL.value
        if hasattr(ContractStatus, "PENDING_APPROVAL") else "pending_approval",
        "effective_date": NOW - timedelta(days=12),
        "expiration_date": NOW + timedelta(days=1093),
        "auto_renew": False,
        "renewal_notice_days": 30,
        "risk_level": "low",
        "risk_score": 18.0,
        "description": "Mutual NDA covering pre-clinical research collaboration.",
        "tags": ["nda", "research", "confidential"],
        "filename": "helios_nda.txt",
        "body": """MUTUAL NON-DISCLOSURE AGREEMENT

This Mutual Non-Disclosure Agreement is made between Acme Corporation and
Helios Biotech Inc. for the purpose of evaluating a research collaboration.

1. CONFIDENTIAL INFORMATION. "Confidential Information" means any non-public
   information disclosed by either party, whether oral, written, or electronic,
   that is designated confidential or that reasonably should be understood to be
   confidential, including trade secrets, research data, and clinical results.

2. OBLIGATIONS. The receiving party shall (a) use Confidential Information
   solely for the Purpose, (b) protect it with at least the same degree of care
   used for its own confidential information, and no less than reasonable care,
   and (c) limit access to employees who have a need to know and are bound by
   obligations at least as protective.

3. EXCLUSIONS. Obligations do not apply to information that is or becomes
   publicly available through no fault of the receiving party, was rightfully
   known prior to disclosure, is independently developed, or is rightfully
   obtained from a third party without restriction.

4. COMPELLED DISCLOSURE. If legally compelled to disclose, the receiving party
   shall provide prompt notice and disclose only the portion legally required.

5. RETURN OR DESTRUCTION. Upon written request, each party shall promptly return
   or destroy all Confidential Information, except one archival copy retained
   solely for legal compliance.

6. TERM. This Agreement remains in effect for three (3) years. Confidentiality
   obligations survive for five (5) years from the date of disclosure, and
   indefinitely for trade secrets.

7. NO LICENSE. No rights are granted under any intellectual property except as
   expressly set forth herein. This Agreement is non-binding with respect to any
   transaction between the parties.
""",
    },
    {
        "title": "Commercial Lease Agreement - 42 Meridian Plaza",
        "contract_type": "lease",
        "counterparty": "Meridian Property Holdings",
        "owner_email": "charlie@acme.io",
        "department": "Facilities",
        "value_amount": 1250000.0,
        "value_currency": "USD",
        "status": ContractStatus.ACTIVE.value,
        "effective_date": NOW - timedelta(days=700),
        "expiration_date": NOW + timedelta(days=45),
        "auto_renew": False,
        "renewal_notice_days": 90,
        "risk_level": "high",
        "risk_score": 72.0,
        "description": "Office lease expiring shortly; renewal notice window open.",
        "tags": ["lease", "facilities", "renewal-due"],
        "filename": "meridian_lease.txt",
        "body": """COMMERCIAL LEASE AGREEMENT

Lease between Meridian Property Holdings ("Landlord") and Acme Corporation
("Tenant") for premises at 42 Meridian Plaza, consisting of approximately
18,400 rentable square feet.

1. PREMISES. Landlord leases to Tenant the Premises together with the right to
   use common areas and parking as set forth in Exhibit A.

2. TERM. The term begins on the Commencement Date and continues for sixty (60)
   months, expiring on the Expiration Date unless earlier terminated.

3. BASE RENT. Tenant shall pay monthly base rent of USD 34,722, escalating three
   percent (3%) annually on each anniversary of the Commencement Date.

4. ADDITIONAL RENT. Tenant shall pay its proportionate share of operating
   expenses, taxes, and insurance in excess of the Base Year.

5. RENEWAL OPTION. Provided Tenant is not in default, Tenant may renew for one
   additional five (5) year term by giving Landlord written notice not less than
   ninety (90) days prior to the Expiration Date. Failure to give timely notice
   shall render this Agreement non-renewable.

6. MAINTENANCE. Landlord shall maintain the structural elements and building
   systems. Tenant shall maintain the interior of the Premises in good order.

7. ASSIGNMENT AND SUBLETTING. Tenant may sublease with Landlord's prior written
   consent, not to be unreasonably withheld.

8. INSURANCE. Tenant shall maintain general liability insurance of not less
   than USD 5,000,000 and shall name Landlord as an additional insured.

9. DEFAULT AND REMEDIES. Failure to pay rent within five (5) days after written
   notice constitutes an event of default, entitling Landlord to terminate and
   to recover damages.

10. GOVERNING LAW. The laws of the State of New York govern this Agreement.
""",
    },
    {
        "title": "Independent Contractor Agreement - Jordan Ellis",
        "contract_type": "employment",
        "counterparty": "Jordan Ellis (Independent Contractor)",
        "owner_email": "alice@acme.io",
        "department": "Engineering",
        "value_amount": 96000.0,
        "value_currency": "USD",
        "status": ContractStatus.ACTIVE.value,
        "effective_date": NOW - timedelta(days=200),
        "expiration_date": NOW + timedelta(days=165),
        "auto_renew": False,
        "renewal_notice_days": 30,
        "risk_level": "medium",
        "risk_score": 55.0,
        "description": "Senior platform engineer engaged as an independent contractor.",
        "tags": ["contractor", "engineering", "ip"],
        "filename": "jordan_ellis_contractor.txt",
        "body": """INDEPENDENT CONTRACTOR AGREEMENT

This Agreement is between Acme Corporation ("Company") and Jordan Ellis
("Contractor"), engaged to provide senior platform engineering services.

1. SERVICES. Contractor shall design, build and maintain Company platform
   infrastructure, and shall perform such other duties as reasonably assigned.

2. COMPENSATION. Company shall pay Contractor USD 8,000 per month, payable in
   arrears on the first business day of each month, against a valid invoice.

3. INDEPENDENT CONTRACTOR STATUS. Contractor is an independent contractor and
   not an employee. Contractor controls the manner and means of performing
   services, may work for other clients, and is not eligible for employee
   benefits, paid leave, or employer-sponsored retirement contributions.

4. WORK HOURS. Contractor shall maintain approximately forty (40) hours per week
   but retains sole discretion over scheduling and location of work.

5. INTELLECTUAL PROPERTY. All work product created by Contractor in the
   performance of services is a "work made for hire" and shall be owned
   exclusively by Company. To the extent any rights do not vest automatically,
   Contractor irrevocably assigns all such rights to Company.

6. CONFIDENTIALITY. Contractor shall not disclose Company confidential
   information and shall use it solely to perform services.

7. NON-SOLICITATION. During the term and for twelve (12) months thereafter,
   Contractor shall not solicit Company employees or customers.

8. LIMITATIONS. Contractor shall not be liable for consequential damages. Total
   liability shall not exceed fees paid in the six (6) months preceding a claim.

9. TERMINATION. Either party may terminate on thirty (30) days written notice.
   Company shall pay for services satisfactorily performed through termination.

10. INDEPENDENT TAX PRACTITIONER. Contractor is solely responsible for all taxes.
""",
    },
    {
        "title": "Software License Agreement - Nimbus Cloud Platform",
        "contract_type": "license",
        "counterparty": "Nimbus Cloud Systems",
        "owner_email": "bob@acme.io",
        "department": "Engineering",
        "value_amount": 264000.0,
        "value_currency": "USD",
        "status": ContractStatus.DRAFT.value,
        "effective_date": None,
        "expiration_date": None,
        "auto_renew": True,
        "renewal_notice_days": 45,
        "risk_level": "high",
        "risk_score": 61.0,
        "description": "Enterprise SaaS subscription; draft awaiting final legal review.",
        "tags": ["saas", "license", "software", "draft"],
        "filename": "nimbus_license.txt",
        "body": """SOFTWARE LICENSE SUBSCRIPTION AGREEMENT

This Software License Agreement is between Acme Corporation ("Customer") and
Nimbus Cloud Systems ("Provider") for access to the Nimbus Cloud Platform.

1. LICENSE GRANT. Provider grants Customer a non-exclusive, non-transferable
   right to access and use the Platform for internal business purposes,
   limited to 2,500 named user seats.

2. SUBSCRIPTION FEES. Fees are USD 22,000 per month, billed annually in advance.
   Fees for additional seats are USD 12 per user per month.

3. SERVICE LEVELS. Provider shall maintain 99.9% monthly uptime. Service credits
   are Customer's sole remedy for failure to meet the availability commitment,
   capped at one month of fees.

4. DATA. Customer retains all right, title and interest in Customer Data.
   Provider shall not use Customer Data except to provide the services, and
   shall not permit third-party access without Customer's prior written consent.

5. SECURITY. Provider shall maintain SOC 2 Type II certification, encrypt
   Customer Data at rest using AES-256 and in transit using TLS 1.2 or higher,
   and shall notify Customer of any security incident within seventy-two (72)
   hours of becoming aware of it.

6. TERM AND RENEWAL. The initial term is twenty-four (24) months, renewing
   automatically for successive twelve (12) month periods unless Customer gives
   written notice of non-renewal at least forty-five (45) days before renewal.

7. SUSPENSION. Provider may suspend access for material breach that threatens
   the security of the Platform, upon ten (10) days written notice.

8. LIMITATIONS OF LIABILITY. Provider's aggregate liability shall not exceed
   fees paid in the twelve (12) months preceding the claim. Provider is not
   liable for indirect, incidental or consequential damages.

9. TERMINATION FOR CONVENIENCE. Customer may terminate for convenience after
   the initial term on sixty (60) days written notice, subject to payment of
   fees accrued through the effective date of termination.

10. GOVERNING LAW. The laws of the State of California govern this Agreement.
""",
    },
]


def main() -> int:
    db = SessionLocal()
    storage = get_storage()
    created, updated, skipped = [], [], []

    try:
        # Resolve owners up front.
        owners = {}
        for spec in CONTRACTS:
            email = spec["owner_email"]
            if email not in owners:
                user = db.query(User).filter(User.email == email).first()
                if not user:
                    print(f"  ! owner {email} not found - skipping {spec['title']!r}")
                    spec["_skip"] = True
                else:
                    owners[email] = user

        for spec in CONTRACTS:
            if spec.get("_skip"):
                skipped.append(spec["title"])
                continue

            owner = owners[spec["owner_email"]]
            existing = db.query(Contract).filter(Contract.title == spec["title"]).first()

            body = spec["body"]
            data = body.encode("utf-8")
            sha = sha256_bytes(data)
            text, pages, _page_text, mime = parse_document(spec["filename"], data)

            if existing:
                contract = existing
                for k, v in spec.items():
                    if k in ("body", "filename"):
                        continue
                    setattr(contract, k, v)
                contract.owner_id = owner.id
                updated.append(contract.title)
                action = "updated"
            else:
                contract = Contract(
                    contract_number=gen_number(),
                    owner_id=owner.id,
                    processing_status="COMPLETED",
                    processing_step="Completed",
                    processing_progress=100,
                    created_at=NOW,
                    updated_at=NOW,
                )
                for k, v in spec.items():
                    if k in ("body", "filename"):
                        continue
                    setattr(contract, k, v)
                db.add(contract)
                db.flush()
                created.append(contract.title)
                action = "created"

            # Version 1, only when the contract has none yet.
            has_version = db.query(ContractVersion).filter(
                ContractVersion.contract_id == contract.id
            ).first()
            if not has_version:
                storage_key = f"contracts/{contract.id}/v1_{sha[:10]}_{spec['filename']}"
                storage.put(storage_key, data)
                db.add(ContractVersion(
                    contract_id=contract.id,
                    version_number=1,
                    version_label="v1.0",
                    storage_key=storage_key,
                    original_filename=spec["filename"],
                    mime_type=mime,
                    size_bytes=len(data),
                    sha256_hash=sha,
                    page_count=pages,
                    content_text=text,
                    change_summary=f"Initial {spec['contract_type'].upper()} document",
                    created_by=owner.id,
                ))

            audit_append(db, actor=owner, action=f"contract.seed_{action}",
                         resource_type="contract", resource_id=str(contract.id),
                         payload={"title": contract.title, "type": contract.contract_type})

        db.commit()

        print(f"Created: {len(created)}")
        for t in created:
            print(f"  + {t}")
        print(f"Updated: {len(updated)}")
        for t in updated:
            print(f"  ~ {t}")
        if skipped:
            print(f"Skipped (missing owner): {len(skipped)}")
        return 0
    except Exception as exc:
        db.rollback()
        print(f"ERROR: {exc}")
        raise
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())