"""Task I: mitigation coverage on the 60-contract real study, read-only.

For every stored risk finding of the 60 operational contracts this script checks
what the current code returns for the three reviewer blocks.  It writes nothing:
it only reads clauses and findings from the study database.

Reported:
  * stored rows that already carry a non-empty mitigation (the old run);
  * rows that get all three blocks from the current playbook / generic fallback;
  * rows with a policy mapping versus a generic block (using the current
    ``risk_playbook.finding_blocks`` result, including the supplementary
    mitigation map P9-P15, not only the stored policy_key column);
  * the finding types that still get the generic fallback.

Usage (from backend/):
    .venv/Scripts/python.exe scripts/task_i_mitigation_coverage.py \
        --db-url postgresql+psycopg2://contracts:contracts@localhost:5432/contracts_realstudy \
        --contracts ../results/task-h-real/operational_contracts.json \
        --out ../results/task-i-mitigation/mitigation_coverage_after_map.json
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from sqlalchemy import create_engine, text  # noqa: E402

from app.services import risk_playbook  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db-url", required=True)
    ap.add_argument("--contracts", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    contract_ids = [
        row["contract_id"]
        for row in json.loads(Path(args.contracts).read_text(encoding="utf-8"))
        if row.get("contract_id")
    ]
    engine = create_engine(args.db_url)
    findings: list[dict] = []
    clauses = 0

    with engine.connect() as conn:
        for cid in contract_ids:
            version_id = conn.execute(
                text(
                    "SELECT id FROM contract_versions WHERE contract_id = :c "
                    "ORDER BY version_number DESC LIMIT 1"
                ),
                {"c": cid},
            ).scalar()
            if not version_id:
                continue
            clauses += conn.execute(
                text("SELECT count(*) FROM clauses WHERE version_id = :v"),
                {"v": version_id},
            ).scalar()
            rows = conn.execute(
                text(
                    "SELECT id, finding_type, severity, policy_key, business_impact, "
                    "mitigation, mitigation_steps, recommendation FROM risk_findings "
                    "WHERE version_id = :v"
                ),
                {"v": version_id},
            ).mappings().all()
            for row in rows:
                blocks = risk_playbook.finding_blocks(row)
                impact = (blocks.get("business_impact") or "").strip()
                mitigation = (blocks.get("mitigation") or "").strip()
                steps = blocks.get("mitigation_steps") or []
                findings.append(
                    {
                        "finding_type": row["finding_type"],
                        "severity": row["severity"],
                        "policy_key": blocks["policy"]["key"] if blocks.get("policy") else None,
                        "stored_policy_key": row["policy_key"],
                        "stored_mitigation": bool((row["mitigation"] or "").strip()),
                        "blocks_complete": bool(impact and mitigation and steps),
                        "generic": bool(blocks.get("mitigation_is_generic")),
                    }
                )

    total = len(findings)
    complete = sum(1 for f in findings if f["blocks_complete"])
    stored = sum(1 for f in findings if f["stored_mitigation"])
    generic = sum(1 for f in findings if f["generic"])
    generic_types = Counter(f["finding_type"] for f in findings if f["generic"])
    generic_stored_key = sum(1 for f in findings if not f["stored_policy_key"])
    mapped_by_key = Counter(
        f["policy_key"] for f in findings if f["policy_key"]
    )
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "database": "contracts_realstudy",
        "contracts": len(contract_ids),
        "clauses": clauses,
        "findings_total": total,
        "stored_with_mitigation": stored,
        "stored_with_mitigation_share": round(stored / total, 4) if total else None,
        "blocks_complete_now": complete,
        "blocks_complete_share_now": round(complete / total, 4) if total else None,
        "generic_no_policy": generic,
        "generic_no_policy_share": round(generic / total, 4) if total else None,
        "mapped_to_policy": total - generic,
        "mapped_to_policy_share": round((total - generic) / total, 4) if total else None,
        "generic_by_type": dict(generic_types.most_common()),
        "mapped_by_policy_key": dict(sorted(mapped_by_key.items())),
        "stored_rows_without_policy_key": generic_stored_key,
        "supplementary_policy_keys": [
            p.get("key") for p in risk_playbook.supplementary_policies()
        ],
        "note": (
            "Read-only check: current risk_playbook.finding_blocks is applied to the "
            "stored finding rows, including the supplementary mitigation map. No row "
            "is updated."
        ),
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
