"""r10 part 3c: false-block measurement on a read-only copy of live data.

Connects to the disposable restore ``contracts_exp_r10_data`` (restored from
backups_contracts_pre_r9_20261225.dump) in a READ ONLY transaction. Counts
contracts that would have had their final approval blocked by R2: the final
approval step is approved, and at that decision time the contract had an open
critical risk finding (severity='critical', created_at <= decision time and
not reviewed before that time).

No row is written. Run from backend/:
  .venv/Scripts/python.exe scripts/exp_r10_false_block.py \
      --dsn postgresql://contracts:contracts@localhost:5432/contracts_exp_r10_data
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import psycopg2
import psycopg2.extras

OUT_DIR = Path(__file__).resolve().parents[2] / "results" / "exp-r10-risk-gate"

QUERIES = {
    "contracts_total": "SELECT count(*) FROM contracts",
    "contracts_with_approvals": "SELECT count(DISTINCT contract_id) FROM approvals",
    "contracts_with_final_step_approved": """
        WITH final_step AS (
            SELECT DISTINCT ON (a.contract_id)
                   a.contract_id, a.id, a.step_index, a.decision, a.decided_at
              FROM approvals a
             WHERE a.superseded_at IS NULL
             ORDER BY a.contract_id, a.step_index DESC
        )
        SELECT count(*) FROM final_step WHERE decision = 'approved'
    """,
    # Main R2 false-block count: final step approved and open critical finding
    # at the decision time.
    "false_block_final_step_open_critical_at_decision": """
        WITH final_step AS (
            SELECT DISTINCT ON (a.contract_id)
                   a.contract_id, a.id, a.step_index, a.decision, a.decided_at
              FROM approvals a
             WHERE a.superseded_at IS NULL
             ORDER BY a.contract_id, a.step_index DESC
        )
        SELECT count(DISTINCT f.contract_id)
          FROM final_step f
          JOIN risk_findings r ON r.contract_id = f.contract_id
         WHERE f.decision = 'approved'
           AND f.decided_at IS NOT NULL
           AND r.severity = 'critical'
           AND r.created_at <= f.decided_at
           AND (r.reviewed_at IS NULL OR r.reviewed_at > f.decided_at)
    """,
    # Variant: final step approved and the contract currently has an open
    # critical finding.
    "final_step_current_open_critical": """
        WITH final_step AS (
            SELECT DISTINCT ON (a.contract_id)
                   a.contract_id, a.id, a.step_index, a.decision, a.decided_at
              FROM approvals a
             WHERE a.superseded_at IS NULL
             ORDER BY a.contract_id, a.step_index DESC
        )
        SELECT count(DISTINCT f.contract_id)
          FROM final_step f
          JOIN risk_findings r ON r.contract_id = f.contract_id
         WHERE f.decision = 'approved'
           AND r.severity = 'critical'
           AND r.review_status = 'open'
    """,
    # Variant: any approved step (not only the final step) had an open critical
    # finding at that step's decision time.
    "false_block_any_approved_step_at_decision": """
        WITH approved_steps AS (
            SELECT DISTINCT ON (a.contract_id, a.step_index)
                   a.contract_id, a.id, a.step_index, a.decision, a.decided_at
              FROM approvals a
             WHERE a.superseded_at IS NULL AND a.decision = 'approved'
               AND a.decided_at IS NOT NULL
             ORDER BY a.contract_id, a.step_index, a.decided_at DESC
        )
        SELECT count(DISTINCT s.contract_id)
          FROM approved_steps s
          JOIN risk_findings r ON r.contract_id = s.contract_id
         WHERE r.severity = 'critical'
           AND r.created_at <= s.decided_at
           AND (r.reviewed_at IS NULL OR r.reviewed_at > s.decided_at)
    """,
}

DETAIL_SQL = """
WITH final_step AS (
    SELECT DISTINCT ON (a.contract_id)
           a.contract_id, a.id, a.step_index, a.decision, a.decided_at
      FROM approvals a
     WHERE a.superseded_at IS NULL
     ORDER BY a.contract_id, a.step_index DESC
)
SELECT f.contract_id::text AS contract_id,
       f.step_index,
       f.decided_at,
       count(r.id) AS open_critical_at_decision
  FROM final_step f
  JOIN risk_findings r ON r.contract_id = f.contract_id
 WHERE f.decision = 'approved'
   AND f.decided_at IS NOT NULL
   AND r.severity = 'critical'
   AND r.created_at <= f.decided_at
   AND (r.reviewed_at IS NULL OR r.reviewed_at > f.decided_at)
 GROUP BY f.contract_id, f.step_index, f.decided_at
 ORDER BY f.contract_id
"""


DETAIL_ANY_SQL = """
WITH approved_steps AS (
    SELECT DISTINCT ON (a.contract_id, a.step_index)
           a.contract_id, a.step_index, a.decided_at,
           (a.step_index = (SELECT max(a2.step_index) FROM approvals a2
                            WHERE a2.contract_id = a.contract_id
                              AND a2.superseded_at IS NULL)) AS is_final_step
      FROM approvals a
     WHERE a.superseded_at IS NULL AND a.decision = 'approved'
       AND a.decided_at IS NOT NULL
     ORDER BY a.contract_id, a.step_index, a.decided_at DESC
)
SELECT s.contract_id::text AS contract_id, s.step_index, s.decided_at, s.is_final_step,
       count(r.id) AS open_critical_at_decision
  FROM approved_steps s
  JOIN risk_findings r ON r.contract_id = s.contract_id
 WHERE r.severity = 'critical'
   AND r.created_at <= s.decided_at
   AND (r.reviewed_at IS NULL OR r.reviewed_at > s.decided_at)
 GROUP BY s.contract_id, s.step_index, s.decided_at, s.is_final_step
 ORDER BY s.contract_id, s.step_index
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dsn", required=True)
    ap.add_argument("--out-dir", default=str(OUT_DIR))
    args = ap.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    conn = psycopg2.connect(args.dsn)
    try:
        conn.set_session(readonly=True, autocommit=True)
        result = {"dsn_database": args.dsn.rsplit("/", 1)[-1],
                  "read_only": True,
                  "counts": {}}
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            for name, sql in QUERIES.items():
                cur.execute(sql)
                result["counts"][name] = int(cur.fetchone()["count"])
            cur.execute(DETAIL_SQL)
            result["detail"] = [
                {"contract_id": r["contract_id"], "step_index": r["step_index"],
                 "decided_at": r["decided_at"].isoformat() if r["decided_at"] else None,
                 "open_critical_at_decision": int(r["open_critical_at_decision"])}
                for r in cur.fetchall()]
            cur.execute(DETAIL_ANY_SQL)
            result["detail_any_approved_step"] = [
                {"contract_id": r["contract_id"], "step_index": r["step_index"],
                 "decided_at": r["decided_at"].isoformat() if r["decided_at"] else None,
                 "open_critical_at_decision": int(r["open_critical_at_decision"]),
                 "is_final_step": bool(r["is_final_step"])}
                for r in cur.fetchall()]
            cur.execute(
                "SELECT count(DISTINCT contract_id) AS n FROM risk_findings "
                "WHERE severity='critical' AND review_status='open'")
            result["counts"]["contracts_current_open_critical"] = int(cur.fetchone()["n"])
        result["generated_at"] = datetime.now(timezone.utc).isoformat()
        result["note"] = (
            "Counts are from a read-only copy restored from "
            "backups_contracts_pre_r9_20261225.dump. No row was changed. "
            "Open at decision time means severity='critical', created_at <= "
            "final step decided_at, and reviewed_at is null or later than "
            "decided_at. The live schema has no override table, so no override "
            "is assumed for any contract."
        )
    finally:
        conn.close()

    (out_dir / "false_block.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result["counts"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
