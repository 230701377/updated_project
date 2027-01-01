"""Measure one foreign-key index directly, on the scale database.

The 19 indexes from migration 0018 mostly serve foreign-key checks and joins,
not the contract-scoped retrieval query (which already had an index on
``clauses.contract_id``). This probe shows the effect on
``risk_findings.clause_id``: 30,000 findings, one clause id.

Usage (from backend/):
    .venv/Scripts/python.exe scripts/bench_fk_index.py \
        --url postgresql://contracts:contracts@localhost:5432/contracts_scale \
        --output ../results/task-3.2-scale/fk_index_effect.json
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

import psycopg2
import psycopg2.extras

INDEX = "ix_risk_findings_clause_id"


def timed(cur, sql, params, repeat):
    times = []
    for _ in range(repeat):
        start = time.perf_counter()
        cur.execute(sql, params)
        cur.fetchall()
        times.append((time.perf_counter() - start) * 1000)
    times.sort()
    return {"n": len(times), "p50_ms": round(times[len(times) // 2], 3),
            "p95_ms": round(times[int(0.95 * (len(times) - 1))], 3)}


def plan(cur, sql, params):
    cur.execute("EXPLAIN (ANALYZE, FORMAT JSON) " + sql, params)
    data = list(cur.fetchone().values())[0][0]["Plan"]
    node = data
    while node.get("Plans"):
        node = node["Plans"][0]
    return {"execution_ms": round(data.get("Actual Total Time", 0), 3),
            "top_node": data.get("Node Type"), "leaf_node": node.get("Node Type"),
            "relation": node.get("Relation Name")}


def run(cur, sql, params, repeat):
    with_index = {"timing": timed(cur, sql, params, repeat),
                  "plan": plan(cur, sql, params)}
    cur.execute(f"DROP INDEX IF EXISTS {INDEX}")
    cur.connection.commit()
    without_index = {"timing": timed(cur, sql, params, repeat),
                     "plan": plan(cur, sql, params)}
    cur.execute(f"CREATE INDEX {INDEX} ON risk_findings (clause_id)")
    cur.connection.commit()
    return with_index, without_index


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--repeat", type=int, default=50)
    args = parser.parse_args()

    conn = psycopg2.connect(args.url)
    conn.autocommit = False
    report = {"generated_at": datetime.now(timezone.utc).isoformat(),
              "index": INDEX, "table": "risk_findings"}
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT count(*) AS n FROM risk_findings")
            report["rows"] = cur.fetchone()["n"]
            cur.execute("""SELECT clause_id FROM risk_findings
                           WHERE clause_id IS NOT NULL LIMIT 1""")
            clause_id = str(cur.fetchone()["clause_id"])
            sql = "SELECT count(*) AS n FROM risk_findings WHERE clause_id = %s"
            with_index, without = run(cur, sql, (clause_id,), args.repeat)
        conn.rollback()
    finally:
        conn.close()

    report["with_index"] = with_index
    report["without_index"] = without
    report["speedup_p50"] = round(
        without["timing"]["p50_ms"] / max(0.001, with_index["timing"]["p50_ms"]), 1)
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
