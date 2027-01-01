"""Build a clean, disposable demo database (Task F5).

Creates a fresh database (default ``contracts_demo``), migrates it to alembic
head, runs the standard seed (demo users, workflows, templates, 6 demo
contracts + 1 amendment), runs the deterministic synthetic seeder (20 synthetic
contracts, 10 counterparties, 5 scenario company profiles, 5 approval
scenarios), then runs the risk analysis on the synthetic contracts that do not
have findings yet (the 5 approval-scenario contracts already have the seeded
detector findings). Finally it measures the counts that may be cited and saves
them to ``results/task-f5-demo-counts.json``.

Safety: the target database name must start with ``contracts_demo``. The live
``contracts`` database is never touched. The script refuses to run unless the
target is fresh, or with ``--recreate`` it drops and recreates only the
disposable demo database.

Usage (from backend/):
    .venv/Scripts/python.exe scripts/make_demo_db.py
    .venv/Scripts/python.exe scripts/make_demo_db.py --recreate
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

BACKEND_DIR = Path(__file__).resolve().parents[1]
ROOT_DIR = BACKEND_DIR.parent
RESULTS_PATH = ROOT_DIR / "results" / "task-f5-demo-counts.json"

sys.path.insert(0, str(BACKEND_DIR))


def _base_url():
    from sqlalchemy.engine import make_url

    from app.core.config import settings

    return make_url(settings.DATABASE_URL)


def _demo_url(db_name: str, drivername: str = "postgresql+psycopg2"):
    base = _base_url()
    return base.set(drivername=drivername, database=db_name).render_as_string(
        hide_password=False
    )


def _admin_connect():
    import psycopg2

    base = _base_url()
    dsn = (
        f"host={base.host or 'localhost'} port={base.port or 5432} "
        f"user={base.username} password={base.password or ''} dbname=postgres"
    )
    conn = psycopg2.connect(dsn)
    conn.autocommit = True
    return conn


def _validate_db_name(db_name: str) -> None:
    if not db_name.startswith("contracts_demo"):
        raise SystemExit(
            f"refusing database name {db_name!r}: must start with 'contracts_demo'"
        )
    if db_name == "contracts":
        raise SystemExit("refusing to touch the live 'contracts' database")


def ensure_database(db_name: str, recreate: bool) -> None:
    _validate_db_name(db_name)
    conn = _admin_connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db_name,))
            exists = cur.fetchone() is not None
            if exists:
                if not recreate:
                    raise SystemExit(
                        f"database {db_name} already exists; pass --recreate to rebuild it \
(this drops only disposable contracts_demo* databases)"
                    )
                cur.execute(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = %s AND pid <> pg_backend_pid()",
                    (db_name,),
                )
                cur.execute(f'DROP DATABASE IF EXISTS "{db_name}"')
            cur.execute(
                f'CREATE DATABASE "{db_name}" '
                f"OWNER \"{_base_url().username}\" ENCODING 'UTF8'"
            )
    finally:
        conn.close()


def _run(cmd, env, cwd=BACKEND_DIR) -> None:
    print("$", " ".join(cmd), flush=True)
    proc = subprocess.run(cmd, cwd=str(cwd), env=env)
    if proc.returncode != 0:
        raise SystemExit(f"command failed with exit code {proc.returncode}: {' '.join(cmd)}")


def _run_analysis(actor_email: str = "admin@acme.io") -> dict:
    """Run analyze_clauses/persist_findings on synthetic contracts with no findings."""
    from app.db.session import SessionLocal
    from app.models.models import Contract, ContractVersion, Clause, RiskFinding, User
    from app.services import company_scope
    from app.services.ai.finding_store import analyze_clauses, persist_findings
    from app.services.ai.risk import overall_risk_score
    from app.services.audit.chain import append as audit_append

    db = SessionLocal()
    analyzed = 0
    skipped_existing = 0
    new_findings = 0
    try:
        actor = db.query(User).filter(User.email == actor_email).first()
        contracts = (
            db.query(Contract)
            .filter(Contract.is_synthetic == True)  # noqa: E712
            .order_by(Contract.contract_number.asc())
            .all()
        )
        for contract in contracts:
            version = (
                db.query(ContractVersion)
                .filter(ContractVersion.contract_id == contract.id)
                .order_by(ContractVersion.version_number.desc())
                .first()
            )
            if version is None:
                continue
            existing = (
                db.query(RiskFinding)
                .filter(RiskFinding.contract_id == contract.id)
                .count()
            )
            if existing:
                skipped_existing += 1
                continue
            clauses = db.query(Clause).filter(Clause.version_id == version.id).all()
            if not clauses:
                continue
            clause_dicts = [
                {
                    "clause_number": c.clause_number,
                    "heading": c.heading,
                    "body": c.body,
                    "category": c.category,
                    "confidence": c.confidence,
                    "page_number": c.page_number,
                    "risk_level": c.risk_level,
                }
                for c in clauses
            ]
            company_role, policy_settings = company_scope.contract_policy_context(db, contract)
            hits = analyze_clauses(
                db, contract.contract_type, clause_dicts,
                company_role=company_role, settings=policy_settings,
            )
            rows = persist_findings(db, contract, version, hits, clauses)
            score, level = overall_risk_score(hits)
            contract.risk_score = score
            contract.risk_level = level
            audit_append(
                db, actor=actor, action="contract.demo_analysis",
                resource_type="contract", resource_id=str(contract.id),
                payload={"findings": len(rows), "synthetic": True},
            )
            db.commit()
            analyzed += 1
            new_findings += len(rows)
        return {
            "synthetic_contracts_analyzed": analyzed,
            "synthetic_contracts_with_seeded_findings": skipped_existing,
            "findings_created": new_findings,
        }
    finally:
        db.close()


def _measure_counts() -> dict:
    from sqlalchemy import func

    from app.db.session import SessionLocal
    from app.models.models import (
        Approval, ApprovalWorkflow, AuditLog, Clause, CompanyProfile, Contact,
        Contract, ContractTemplate, ContractVersion, Notification, Obligation,
        Organization, RiskFinding, User,
    )

    db = SessionLocal()
    try:
        counts = {}

        def count(model, *filters):
            q = db.query(func.count()).select_from(model)
            for f in filters:
                q = q.filter(f)
            return int(q.scalar() or 0)

        counts["users"] = count(User)
        counts["organizations"] = count(Organization)
        counts["contacts"] = count(Contact)
        counts["company_profiles"] = count(CompanyProfile)
        counts["templates"] = count(ContractTemplate)
        counts["workflows"] = count(ApprovalWorkflow)
        counts["contracts"] = count(Contract)
        counts["contracts_synthetic"] = count(Contract, Contract.is_synthetic == True)  # noqa: E712
        counts["contract_versions"] = count(ContractVersion)
        counts["clauses"] = count(Clause)
        counts["risk_findings"] = count(RiskFinding)
        counts["risk_findings_synthetic_contracts"] = (
            db.query(func.count(RiskFinding.id))
            .join(Contract, Contract.id == RiskFinding.contract_id)
            .filter(Contract.is_synthetic == True)  # noqa: E712
            .scalar()
            or 0
        )
        counts["open_findings"] = count(RiskFinding, RiskFinding.review_status == "open")
        counts["approvals"] = count(Approval)
        counts["obligations"] = count(Obligation)
        counts["notifications"] = count(Notification)
        counts["audit_entries"] = count(AuditLog)
        counts["audit_entries_synthetic"] = (
            db.query(func.count(AuditLog.id))
            .filter(AuditLog.action.like("%synthetic%"))
            .scalar()
            or 0
        )

        contracts_by_status = dict(
            db.query(Contract.status, func.count(Contract.id))
            .group_by(Contract.status)
            .all()
        )
        contracts_by_type = dict(
            db.query(Contract.contract_type, func.count(Contract.id))
            .group_by(Contract.contract_type)
            .all()
        )
        approvals_by_decision = {
            (str(k) if k is not None else "pending"): int(v)
            for k, v in db.query(Approval.decision, func.count(Approval.id))
            .group_by(Approval.decision)
            .all()
        }
        findings_by_severity = dict(
            db.query(RiskFinding.severity, func.count(RiskFinding.id))
            .group_by(RiskFinding.severity)
            .all()
        )
        emails = [
            row[0]
            for row in db.query(User.email).order_by(User.email.asc()).all()
        ]
        return {
            "counts": counts,
            "breakdowns": {
                "contracts_by_status": contracts_by_status,
                "contracts_by_type": contracts_by_type,
                "approvals_by_decision": approvals_by_decision,
                "findings_by_severity": findings_by_severity,
            },
            "users": emails,
        }
    finally:
        db.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db-name", default="contracts_demo")
    parser.add_argument("--recreate", action="store_true",
                        help="drop and recreate the disposable demo database first")
    parser.add_argument("--skip-analysis", action="store_true")
    args = parser.parse_args()

    _validate_db_name(args.db_name)
    print(f"Preparing clean demo database: {args.db_name}", flush=True)
    ensure_database(args.db_name, args.recreate)

    demo_url = _demo_url(args.db_name)
    env = os.environ.copy()
    env["DATABASE_URL"] = demo_url
    # This builder runs migrations, seeding and analysis as the owner role.
    env["DB_TENANT_RLS"] = "off"
    env.pop("APP_DATABASE_URL", None)
    py = sys.executable
    # Child processes read DATABASE_URL from env.
    _run([py, "-m", "alembic", "upgrade", "head"], env)
    _run([py, "scripts/seed.py"], env)
    _run([py, "scripts/seed_synthetic_demo.py"], env)

    analysis = {"skipped": True}
    if not args.skip_analysis:
        os.environ["DATABASE_URL"] = demo_url
        os.environ["DB_TENANT_RLS"] = "off"
        os.environ.pop("APP_DATABASE_URL", None)
        # Reload settings/session against the demo DB in this process too.
        from app.core.config import settings

        settings.DATABASE_URL = demo_url
        settings.DB_TENANT_RLS = False
        analysis = _run_analysis()
        print("Analysis:", analysis, flush=True)

    measured = _measure_counts()
    payload = {
        "database": args.db_name,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "note": (
            "Clean demo database built by backend/scripts/make_demo_db.py: fresh DB, "
            "alembic head, standard seed, deterministic synthetic seed, risk analysis "
            "on synthetic contracts. Live database was not modified."
        ),
        "analysis": analysis,
        **measured,
    }
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    print(json.dumps(payload["counts"], indent=2))
    print(f"Saved: {RESULTS_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
