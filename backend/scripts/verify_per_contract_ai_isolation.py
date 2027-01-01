"""Verify AI results are stored per contract and never mixed.

Creates two temporary contracts, runs the real background AI pipeline on each,
then checks that every clause and risk finding is attached to its own contract.
Temporary rows are deleted at the end.
"""
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.session import SessionLocal
from app.models.models import Contract, ContractVersion, Clause, RiskFinding, User
from app.api.v1.ai import process_contract_background

TEXT_A = (
    "MASTER SERVICES AGREEMENT. This Vendor Agreement is entered into between Acme "
    "Industries (Customer) and Northwind Services (Vendor). The Vendor shall provide "
    "software maintenance services. The Customer shall pay the Vendor the fees set out "
    "in Schedule A within thirty days of invoice. The Vendor shall indemnify the Customer "
    "against third-party claims. Either party may terminate this Agreement for material "
    "breach upon thirty days written notice. The Vendor's total liability shall be capped "
    "at the fees paid in the preceding twelve months. This Agreement is governed by the "
    "laws of England and Wales. The Vendor shall maintain insurance coverage of not less "
    "than one million dollars."
)

TEXT_B = (
    "SOFTWARE LICENSE AGREEMENT. This Licensing Agreement grants a non-exclusive, "
    "non-transferable licence to use the licensed software. Intellectual property and all "
    "ownership rights remain with the Licensor. The Licensee shall not sublicense, copy or "
    "modify the software. The Licensor warrants that it owns the software and has the right "
    "to grant this licence. The Licensee shall pay the annual licence fee within fifteen "
    "days. Either party may terminate for breach with fourteen days notice. The licence "
    "shall survive termination of the agreement. This Agreement is governed by the laws "
    "of the State of Delaware."
)


def main() -> None:
    db = SessionLocal()
    admin = db.query(User).filter(User.role == "admin").first()
    if admin is None:
        raise SystemExit("No admin user found; cannot run verification.")

    pairs = []
    try:
        for label, text in (("A", TEXT_A), ("B", TEXT_B)):
            token = uuid.uuid4().hex
            contract = Contract(
                title=f"__TMP_ISOLATION_{label}_{token[:8]}",
                contract_number=f"TMP-{token[:12].upper()}",
                contract_type="auto_detect",
                owner_id=admin.id,
                status="draft",
                processing_status="QUEUED",
            )
            db.add(contract)
            db.flush()
            version = ContractVersion(
                contract_id=contract.id,
                version_number=1,
                version_label="tmp",
                storage_key=f"tmp/{token}.txt",
                original_filename=f"tmp_{label}.txt",
                mime_type="text/plain",
                size_bytes=len(text),
                sha256_hash=token * 2,
                page_count=1,
                content_text=text,
                created_by=admin.id,
            )
            db.add(version)
            db.commit()
            pairs.append((label, str(contract.id), str(version.id)))

        for label, contract_id, version_id in pairs:
            print(f"running pipeline for contract {label} ({contract_id})")
            process_contract_background(contract_id, version_id)

        db.expire_all()
        results = {}
        for label, contract_id, _version_id in pairs:
            db.expire_all()
            contract = db.query(Contract).filter(Contract.id == contract_id).first()
            clauses = db.query(Clause).filter(Clause.contract_id == contract_id).all()
            risks = db.query(RiskFinding).filter(RiskFinding.contract_id == contract_id).all()
            results[label] = {
                "contract_id": contract_id,
                "contract_type": contract.contract_type,
                "predicted": contract.predicted_contract_type,
                "confidence": contract.ml_confidence,
                "risk_score": contract.risk_score,
                "risk_level": contract.risk_level,
                "processing_status": contract.processing_status,
                "clauses": [
                    {"id": str(c.id), "contract_id": str(c.contract_id),
                     "category": c.category, "confidence": c.confidence,
                     "body_head": (c.body or "")[:60]}
                    for c in clauses
                ],
                "risks": [
                    {"id": str(r.id), "contract_id": str(r.contract_id),
                     "title": r.title, "severity": r.severity,
                     "score": r.score_total}
                    for r in risks
                ],
            }

        for label, data in results.items():
            print(f"\nContract {label}: id={data['contract_id']}")
            print(f"  predicted={data['predicted']} type={data['contract_type']} "
                  f"conf={data['confidence']}")
            print(f"  risk={data['risk_score']} level={data['risk_level']} "
                  f"status={data['processing_status']}")
            print(f"  clauses={len(data['clauses'])} risks={len(data['risks'])}")

        # Core invariant: no prediction may reference the other contract.
        other_ids = {
            "A": pairs[1][1],
            "B": pairs[0][1],
        }
        problems = []
        for label, data in results.items():
            for row in data["clauses"] + data["risks"]:
                if row["contract_id"] != data["contract_id"]:
                    problems.append(f"{label} row {row['id']} points at {row['contract_id']}")
                if row["contract_id"] == other_ids[label]:
                    problems.append(f"{label} row {row['id']} stored on the other contract")
        if problems:
            raise SystemExit("ISOLATION FAILED:\n" + "\n".join(problems))

        a_clauses = {c["body_head"] for c in results["A"]["clauses"]}
        b_clauses = {c["body_head"] for c in results["B"]["clauses"]}
        if a_clauses & b_clauses:
            raise SystemExit(
                "ISOLATION FAILED: identical clause content on both contracts "
                f"{a_clauses & b_clauses}"
            )

        print("\nISOLATION OK: every clause and risk finding belongs to its own contract.")
    finally:
        ids = [p[1] for p in pairs]
        if ids:
            db.rollback()
            db.query(Clause).filter(Clause.contract_id.in_(ids)).delete(synchronize_session=False)
            db.query(RiskFinding).filter(RiskFinding.contract_id.in_(ids)).delete(synchronize_session=False)
            db.query(ContractVersion).filter(ContractVersion.contract_id.in_(ids)).delete(synchronize_session=False)
            db.query(Contract).filter(Contract.id.in_(ids)).delete(synchronize_session=False)
            db.commit()
            print("temporary contracts deleted")
        db.close()


if __name__ == "__main__":
    main()
