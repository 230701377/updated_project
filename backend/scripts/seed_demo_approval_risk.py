"""Create one screenshot-ready contract for the approval screen.

The contract is left at step 0 (Legal) PENDING, with at least two high or
critical risk findings attached to real clauses. The Approvals screen then shows
Approve / Reject next to the inline risk list, which is the view the paper
needs.

Idempotent: if ``DEMO-RISK-001`` already exists, nothing is created and the
script just reports the existing ids. Findings come from the served detector,
``app.services.ai.risk.detect_risks``; nothing is invented here.

    .venv/Scripts/python.exe scripts/seed_demo_approval_risk.py
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.db.session import SessionLocal
from app.models.models import (
    Approval, ApprovalDecision, Clause, Contract, ContractVersion, RiskFinding, User,
)
from app.services.ai.clauses import classify_clauses_batch, extract_clauses
from app.services.ai.embeddings import encode
from app.services.ai.risk import detect_risks, overall_risk_score
from app.services.parser import parse_document
from app.services.storage import get_storage, sha256_bytes
from app.services.workflow.engine import select_workflow_for, start_workflow

CONTRACT_NUMBER = "DEMO-RISK-001"
OUT_DIR = Path(__file__).resolve().parents[2] / "results" / "task-1.4-demo"

BODY = """VENDOR SERVICES AGREEMENT - NORTHWIND FREIGHT (DEMO)

This Vendor Services Agreement is entered into between Acme Robotics, Inc. ("Customer")
and Northwind Freight Ltd. ("Vendor").

1. Exclusivity.
Vendor is appointed as the exclusive provider of freight services for Customer for the
entire term. Customer shall not engage any other provider without Vendor's written consent.

2. Fees and Payment.
Customer shall pay the fees set out in Exhibit A. Invoices are due within five days of
receipt. Late payments accrue interest at 2% per month.

3. Limitation of Liability.
In no event shall Vendor's liability exceed the fees paid in the one month preceding the
claim. Customer's liability under this Agreement shall be unlimited.

4. Termination.
Vendor may terminate this Agreement at any time at its sole discretion upon written notice.
Customer may terminate only for material breach that remains uncured after sixty days.

5. Indemnification.
Customer shall indemnify, defend and hold harmless Vendor from any and all losses, claims
and liabilities arising from or related to the Services.

6. Data Protection.
There is no reference to GDPR or CCPA compliance in this Agreement. The parties agree to
address data protection as needed.

7. Liquidated Damages.
If Customer terminates early, Customer shall pay liquidated damages of INR 5,00,00,000
(five crore rupees).

8. Governing Law.
This Agreement is governed by the laws of the State of Texas.
"""


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    db = SessionLocal()
    try:
        existing = db.query(Contract).filter(Contract.contract_number == CONTRACT_NUMBER).first()
        if existing:
            print(f"already exists: {existing.id} ({existing.title})")
            contract = existing
        else:
            owner = db.query(User).filter(User.email == "requester@acme.io").first()
            legal = db.query(User).filter(User.email == "legal@acme.io", User.is_active == True).first()
            if owner is None or legal is None:
                print("seed users are missing; run scripts/seed.py first", file=sys.stderr)
                return 2

            contract = Contract(
                title="Vendor Agreement - Northwind Freight (DEMO, pending Legal)",
                contract_number=CONTRACT_NUMBER,
                contract_type="vendor",
                status="in_review",
                counterparty="Northwind Freight Ltd.",
                owner_id=owner.id,
                department="Supply Chain",
                value_amount=12500000.0,
                value_currency="INR",
                effective_date=datetime.now(timezone.utc),
                expiration_date=datetime.now(timezone.utc) + timedelta(days=365),
                description="Demo contract: one pending Legal step and two or more high risk findings.",
                tags=["demo", "screenshot", "risk"],
            )
            db.add(contract)
            db.flush()

            data = BODY.encode("utf-8")
            sha = sha256_bytes(data)
            storage_key = f"contracts/{contract.id}/v1_{sha[:10]}_demo_northwind.txt"
            get_storage().put(storage_key, data)
            text, page_count, page_text, _mime = parse_document("demo_northwind.txt", data)

            version = ContractVersion(
                contract_id=contract.id, version_number=1, version_label="initial",
                storage_key=storage_key, original_filename="demo_northwind.txt",
                mime_type="text/plain", size_bytes=len(data), sha256_hash=sha,
                page_count=page_count, content_text=text, created_by=owner.id,
            )
            db.add(version)
            db.flush()

            raw_clauses = extract_clauses(page_text)
            classifications = classify_clauses_batch(raw_clauses)
            clauses: list[Clause] = []
            for raw, (category, confidence) in zip(raw_clauses, classifications):
                clause = Clause(
                    contract_id=contract.id, version_id=version.id,
                    clause_number=raw.get("clause_number"), heading=raw.get("heading"),
                    body=raw["body"], category=category, confidence=float(confidence),
                    page_number=raw.get("page_number"),
                    start_offset=raw.get("start_offset"), end_offset=raw.get("end_offset"),
                )
                clause.embedding = encode([raw["body"]])[0].tolist()
                db.add(clause)
                clauses.append(clause)
            db.flush()

            clause_dicts = [
                {"clause_number": c.clause_number, "heading": c.heading, "body": c.body,
                 "page_number": c.page_number, "risk_level": c.risk_level}
                for c in clauses
            ]
            hits = detect_risks(clause_dicts)
            for hit in hits:
                finding = RiskFinding(
                    contract_id=contract.id, version_id=version.id,
                    finding_type=hit.finding_type, severity=hit.severity,
                    score_rule=hit.score_rule, score_nlp=hit.score_nlp, score_llm=hit.score_llm,
                    score_total=hit.score_total, title=hit.title, description=hit.description,
                    evidence=hit.evidence, recommendation=hit.recommendation,
                    source_excerpt=hit.source_excerpt, source_page=hit.source_page,
                )
                for clause in clauses:
                    if clause.page_number == hit.source_page and hit.source_excerpt:
                        if hit.source_excerpt[:80] in (clause.body or ""):
                            finding.clause_id = clause.id
                            break
                db.add(finding)
            db.flush()
            contract.risk_score, contract.risk_level = overall_risk_score(hits)

            workflow = select_workflow_for(db, contract)
            approvals = start_workflow(db, contract, owner, workflow)
            if approvals:
                approvals[0].assignee_id = legal.id
                approvals[0].comments = "Awaiting Legal review."
            db.commit()

        db.refresh(contract)
        approvals = (db.query(Approval).filter(Approval.contract_id == contract.id)
                     .order_by(Approval.step_index.asc()).all())
        findings = (db.query(RiskFinding).filter(RiskFinding.contract_id == contract.id).all())
        high = [f for f in findings if f.severity in {"high", "critical"}]
        pending = [a for a in approvals if a.decision == ApprovalDecision.PENDING.value]

        payload = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "contract_id": str(contract.id),
            "contract_number": contract.contract_number,
            "title": contract.title,
            "status": contract.status,
            "risk_level": contract.risk_level,
            "risk_findings_total": len(findings),
            "risk_findings_high_or_critical": len(high),
            "high_findings": [
                {"id": str(f.id), "severity": f.severity, "title": f.title,
                 "clause_id": str(f.clause_id) if f.clause_id else None}
                for f in high
            ],
            "approvals": [
                {"step_index": a.step_index, "step_name": a.step_name,
                 "required_role": a.required_role, "decision": a.decision,
                 "assignee_id": str(a.assignee_id) if a.assignee_id else None}
                for a in approvals
            ],
            "pending_step": pending[0].step_name if pending else None,
            "login": "legal@acme.io / legal1234!",
            "urls": {
                "approvals": "/approvals",
                "contract": f"/contracts/{contract.id}",
                "tracking": f"/tracking/{contract.id}",
            },
        }
        (OUT_DIR / "demo_contract.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")

        print(f"contract: {contract.id}  {contract.contract_number}")
        print(f"status: {contract.status}  pending step: {payload['pending_step']}")
        print(f"findings: {len(findings)} total, {len(high)} high/critical")
        for f in high:
            print(f"  - [{f.severity}] {f.title}")
        print(f"login: {payload['login']}")
        print(f"open: /approvals  (then select '{contract.title}')")
        print(f"wrote {OUT_DIR / 'demo_contract.json'}")
        return 0 if len(high) >= 2 and pending else 1
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
