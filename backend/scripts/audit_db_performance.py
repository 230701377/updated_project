"""Read-only database performance audit.

Answers the reviewer question "where will this system slow down when the data
grows?" with measurements from PostgreSQL, not guesses.

It runs only SELECT statements. It never creates an index, sends a hint, or
changes a setting: an index decision needs a maintenance window and a load test,
so this script produces the evidence and leaves the change to the operator.

Checks
------
1. Sequential scans per table (a large table with many seq scans is a missing
   index or a query that cannot use one).
2. Foreign keys without a leading index on the child column. Missing indexes on
   ``risk_findings.contract_id`` and friends turn a delete or a scoped query into
   a full scan.
3. Indexes that were never used since the last statistics reset.
4. Table and index sizes, largest first.
5. Connection usage against ``max_connections``.
6. Slow statements from ``pg_stat_statements`` when the extension is installed.

Usage (from backend/):
    .venv/Scripts/python.exe scripts/audit_db_performance.py
    .venv/Scripts/python.exe scripts/audit_db_performance.py --url postgresql://...
"""
from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
REPORT = BACKEND_ROOT / "ml" / "reports" / "db_performance_audit.json"
DEFAULT_URL = os.environ.get(
    "DATABASE_URL", "postgresql://contracts:contracts@localhost:5432/contracts"
)

SEQ_SCANS = """
SELECT relname,
       seq_scan,
       COALESCE(idx_scan, 0) AS idx_scan,
       n_live_tup,
       pg_size_pretty(pg_total_relation_size(relid)) AS total_size
FROM pg_stat_user_tables
WHERE n_live_tup > 0
ORDER BY seq_scan DESC, n_live_tup DESC
LIMIT 20
"""

MISSING_FK_INDEXES = """
SELECT conrelid::regclass::text AS child_table,
       confrelid::regclass::text AS parent_table,
       conname AS constraint_name,
       a.attname AS child_column
FROM pg_constraint c
JOIN pg_attribute a
  ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
WHERE c.contype = 'f'
  AND NOT EXISTS (
      SELECT 1
      FROM pg_index i
      WHERE i.indrelid = c.conrelid
        AND i.indkey[0] = c.conkey[1]
  )
ORDER BY child_table
"""

UNUSED_INDEXES = """
SELECT schemaname, relname AS table_name, indexrelname AS index_name,
       pg_size_pretty(pg_relation_size(indexrelid)) AS size
FROM pg_stat_user_indexes
WHERE idx_scan = 0
  AND indexrelname NOT LIKE '%_pkey'
ORDER BY pg_relation_size(indexrelid) DESC
LIMIT 25
"""

SIZES = """
SELECT relname AS table_name,
       n_live_tup AS rows,
       pg_size_pretty(pg_total_relation_size(relid)) AS total_size,
       pg_size_pretty(pg_relation_size(relid)) AS table_size
FROM pg_stat_user_tables
ORDER BY pg_total_relation_size(relid) DESC
LIMIT 15
"""

CONNECTIONS = """
SELECT (SELECT count(*) FROM pg_stat_activity) AS active_connections,
       (SELECT setting::int FROM pg_settings WHERE name = 'max_connections')
           AS max_connections,
       (SELECT count(*) FROM pg_stat_activity
        WHERE state = 'idle in transaction') AS idle_in_transaction
"""

SLOW_STATEMENTS = """
SELECT query,
       calls,
       round(mean_exec_time::numeric, 2) AS mean_ms,
       round(total_exec_time::numeric, 1) AS total_ms
FROM pg_stat_statements
WHERE query NOT ILIKE '%pg_stat%'
ORDER BY mean_exec_time DESC
LIMIT 15
"""


def _rows(cursor, sql: str) -> list[dict]:
    try:
        cursor.execute(sql)
        return [dict(row) for row in cursor.fetchall()]
    except Exception as exc:  # a missing extension is not a failure
        return [{"error": str(exc)}]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--output", default=str(REPORT))
    args = parser.parse_args()

    try:
        import psycopg2
        import psycopg2.extras
    except ImportError as exc:
        raise SystemExit(f"psycopg2 is required: {exc}")

    connection = psycopg2.connect(args.url)
    try:
        connection.set_session(readonly=True, autocommit=True)
        with connection.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cursor:
            report = {
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "mode": "read-only; no index or setting was changed",
                "sequential_scans": _rows(cursor, SEQ_SCANS),
                "foreign_keys_without_index": _rows(cursor, MISSING_FK_INDEXES),
                "unused_indexes": _rows(cursor, UNUSED_INDEXES),
                "table_sizes": _rows(cursor, SIZES),
                "connections": _rows(cursor, CONNECTIONS),
                "slow_statements": _rows(cursor, SLOW_STATEMENTS),
            }
    finally:
        connection.close()

    findings = []
    for table in report["sequential_scans"]:
        if "error" in table:
            continue
        scans = int(table.get("seq_scan") or 0)
        rows = int(table.get("n_live_tup") or 0)
        index_scans = int(table.get("idx_scan") or 0)
        if rows >= 500 and scans >= 100 and index_scans == 0:
            findings.append({
                "severity": "high",
                "table": table["relname"],
                "issue": "many sequential scans, no index scans",
                "detail": f"{scans} seq scans on {rows} rows",
            })
    for fk in report["foreign_keys_without_index"]:
        if "error" in fk:
            continue
        findings.append({
            "severity": "medium",
            "table": fk["child_table"],
            "issue": "foreign key without a leading index",
            "detail": f"{fk['child_column']} -> {fk['parent_table']}",
        })
    connections = (report["connections"] or [{}])[0]
    if "error" not in connections and connections.get("max_connections"):
        used = int(connections["active_connections"])
        limit = int(connections["max_connections"])
        findings.append({
            "severity": "high" if used > limit * 0.8 else "info",
            "table": "pg_stat_activity",
            "issue": "connection usage",
            "detail": f"{used}/{limit} connections, "
                      f"{connections.get('idle_in_transaction', 0)} idle in transaction",
        })

    report["findings"] = findings
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")

    print(f"wrote {output}")
    if not findings:
        print("no structural problem found in this sample")
    for finding in findings:
        print(f"[{finding['severity']}] {finding['table']}: {finding['issue']} "
              f"({finding['detail']})")
    print("\nThis is a report, not a fix. An index change needs a maintenance window "
          "and a load test before it is applied.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
