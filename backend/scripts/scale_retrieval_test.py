"""Scale test for clause retrieval on a scratch database.

Loads tagged synthetic contracts (1,000 then 10,000, three clauses each) into a
separate database, then measures the same retrieval work in four ways:

* unscoped SQL fetch of all clauses (what an open question does);
* scoped SQL fetch for five named contracts;
* end-to-end ``retrieve_clauses`` through the application code, unscoped and
  scoped (BM25 + pgvector + RRF);
* a clause delete that must check ``risk_findings.clause_id`` (the foreign-key
  index question).

Run it once before migration 0018 and once after, with the same database and
data, to get the before/after numbers:

    python scripts/scale_retrieval_test.py --url postgresql://.../contracts_scale \
        --size 1000 --label before-indexes --output ../results/task-3.2-scale/before-1000.json
    alembic upgrade head
    python scripts/scale_retrieval_test.py ... --label after-indexes

The data loader is idempotent. It only writes rows whose contract number starts
with ``SCALE-``.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
import types
from datetime import datetime, timezone
from pathlib import Path

import psycopg2
import psycopg2.extras
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

SCALE_PREFIX = "SCALE-"
HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))


def pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round((p / 100) * (len(ordered) - 1))))
    return round(ordered[idx], 2)


def summarise(values: list[float]) -> dict:
    if not values:
        return {"n": 0}
    return {
        "n": len(values),
        "mean_ms": round(statistics.mean(values), 2),
        "p50_ms": pct(values, 50),
        "p95_ms": pct(values, 95),
        "max_ms": round(max(values), 2),
    }


def timed(cursor, sql: str, params=None, repeat: int = 3, fetch: bool = True) -> dict:
    times: list[float] = []
    rows = 0
    for _ in range(repeat):
        start = time.perf_counter()
        cursor.execute(sql, params)
        if fetch:
            rows = len(cursor.fetchall())
        times.append((time.perf_counter() - start) * 1000)
    return {"rows": rows, **summarise(times)}


def explain(cursor, sql: str, params=None) -> dict:
    cursor.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, params)
    plan = list(cursor.fetchone().values())[0][0]
    node = plan["Plan"]
    return {
        "execution_ms": round(plan["Execution Time"], 2),
        "top_node": node.get("Node Type"),
        "plan_rows": node.get("Actual Rows"),
        "seq_scans": [
            {"relation": n.get("Relation Name"), "rows": n.get("Actual Rows")}
            for n in _walk(node)
            if n.get("Node Type") == "Seq Scan"
        ],
    }


def _walk(node):
    yield node
    for child in node.get("Plans", []) or []:
        yield from _walk(child)


def load_data(cursor, size: int, owner_id: str) -> dict:
    cursor.execute("SELECT count(*) AS n FROM contracts WHERE contract_number LIKE %s",
                   (SCALE_PREFIX + "%",))
    existing = cursor.fetchone()["n"]
    if existing < size:
        cursor.execute(
            """
            INSERT INTO contracts
                (id, title, contract_number, contract_type, status,
                 lifecycle_status, analysis_status, approval_status,
                 processing_status, owner_id, department, created_at, updated_at)
            SELECT ('00000000-0000-0000-0000-' || lpad(to_hex(i), 12, '0'))::uuid,
                   'Scale contract ' || i,
                   'SCALE-' || i,
                   'msa', 'active', 'active', 'completed', 'approved',
                   'COMPLETED', %s::uuid, 'dept-' || (i %% 5), now(), now()
            FROM generate_series(1, %s) AS i
            ON CONFLICT (id) DO NOTHING
            """,
            (owner_id, size),
        )
        cursor.execute(
            """
            INSERT INTO contract_versions
                (id, contract_id, version_number, version_label, storage_key,
                 original_filename, mime_type, size_bytes, sha256_hash,
                 content_text, created_by, created_at)
            SELECT ('00000000-0000-0000-0001-' || lpad(to_hex(i), 12, '0'))::uuid,
                   ('00000000-0000-0000-0000-' || lpad(to_hex(i), 12, '0'))::uuid,
                   1, 'v1', 'scale/contract-' || i,
                   'contract-' || i || '.txt', 'text/plain', 1000,
                   md5('scale' || i),
                   'Scale contract text ' || i, %s::uuid, now()
            FROM generate_series(1, %s) AS i
            ON CONFLICT (id) DO NOTHING
            """,
            (owner_id, size),
        )
        cursor.execute(
            """
            INSERT INTO clauses
                (id, contract_id, version_id, clause_number, heading, body,
                 category, embedding, created_at)
            SELECT ('00000000-0000-0000-0002-' ||
                        lpad(to_hex((i - 1) * 3 + j), 12, '0'))::uuid,
                   ('00000000-0000-0000-0000-' || lpad(to_hex(i), 12, '0'))::uuid,
                   ('00000000-0000-0000-0001-' || lpad(to_hex(i), 12, '0'))::uuid,
                   j::text,
                   CASE j WHEN 1 THEN 'Termination' WHEN 2 THEN 'Liability'
                          ELSE 'Governing law' END,
                   CASE j
                     WHEN 1 THEN 'Either party may terminate this agreement for material breach after thirty days written notice.'
                     WHEN 2 THEN 'The limitation of liability shall not exceed the fees paid in the previous twelve months.'
                     ELSE 'This agreement is governed by the laws of the State of Delaware.'
                   END || ' Scale marker ' || i || '-' || j || '.',
                   CASE j WHEN 1 THEN 'termination' WHEN 2 THEN 'liability'
                          ELSE 'governing_law' END,
                   array_fill(0.01::real, ARRAY[384])::vector,
                   now()
            FROM generate_series(1, %s) AS i, generate_series(1, 3) AS j
            ON CONFLICT (id) DO NOTHING
            """,
            (size,),
        )
        cursor.execute(
            """
            INSERT INTO risk_findings
                (id, contract_id, version_id, clause_id, finding_type, severity,
                 title, description, created_at)
            SELECT ('00000000-0000-0000-0003-' ||
                        lpad(to_hex((i - 1) * 3 + j), 12, '0'))::uuid,
                   ('00000000-0000-0000-0000-' || lpad(to_hex(i), 12, '0'))::uuid,
                   ('00000000-0000-0000-0001-' || lpad(to_hex(i), 12, '0'))::uuid,
                   ('00000000-0000-0000-0002-' ||
                        lpad(to_hex((i - 1) * 3 + j), 12, '0'))::uuid,
                   'scale_test', 'low', 'Scale finding', 'Synthetic row for the index test',
                   now()
            FROM generate_series(1, %s) AS i, generate_series(1, 3) AS j
            ON CONFLICT (id) DO NOTHING
            """,
            (size,),
        )
        cursor.connection.commit()
    cursor.execute("SELECT count(*) AS n FROM contracts WHERE contract_number LIKE %s",
                   (SCALE_PREFIX + "%",))
    contracts = cursor.fetchone()["n"]
    cursor.execute(
        """SELECT count(*) AS n FROM clauses c JOIN contracts ct ON ct.id = c.contract_id
           WHERE ct.contract_number LIKE %s""", (SCALE_PREFIX + "%",))
    clauses = cursor.fetchone()["n"]
    return {"contracts": contracts, "clauses": clauses}


def end_to_end(url: str, contract_id: str | None, repeat: int) -> dict:
    """Call the real retrieval function against the scratch database."""
    engine = create_engine(url, pool_pre_ping=True)
    Session = sessionmaker(bind=engine)
    from app.services.ai.rag import retrieve_clauses

    user = types.SimpleNamespace(id="scale-user", role="admin", email="scale@example.test")
    times: list[float] = []
    top = []
    for _ in range(repeat):
        db = Session()
        start = time.perf_counter()
        try:
            top = retrieve_clauses(
                db, user, "What is the limitation of liability and when may a party terminate?",
                contract_ids=[contract_id] if contract_id else None, top_k=5)
        finally:
            db.close()
        times.append((time.perf_counter() - start) * 1000)
    engine.dispose()
    return {
        "contract_scope": "one contract" if contract_id else "all contracts",
        "results": len(top),
        "top_contract": top[0]["contract_title"] if top else None,
        **summarise(times),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--size", type=int, required=True)
    parser.add_argument("--label", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--e2e-repeats", type=int, default=2)
    parser.add_argument("--reset", action="store_true",
                        help="delete tagged SCALE-* contracts before loading")
    args = parser.parse_args()

    conn = psycopg2.connect(args.url)
    conn.autocommit = False
    result: dict = {
        "task": "Retrieval scale test",
        "label": args.label,
        "size_requested": args.size,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "database": args.url.rsplit("/", 1)[-1],
    }
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            if args.reset:
                cur.execute("DELETE FROM contracts WHERE contract_number LIKE %s",
                            (SCALE_PREFIX + "%",))
                conn.commit()
            cur.execute("SELECT id FROM users WHERE email = 'admin@acme.io'")
            owner = str(cur.fetchone()["id"])
            result["data"] = load_data(cur, args.size, owner)

            cur.execute("SELECT count(*) AS n FROM clauses")
            result["total_clauses_in_db"] = cur.fetchone()["n"]
            cur.execute("SELECT count(*) AS n FROM risk_findings")
            result["total_risk_findings_in_db"] = cur.fetchone()["n"]
            cur.execute(
                """SELECT count(*) AS n FROM pg_constraint c
                   WHERE c.contype = 'f' AND NOT EXISTS (
                       SELECT 1 FROM pg_index i
                       WHERE i.indrelid = c.conrelid AND i.indkey[0] = c.conkey[1])""")
            result["missing_fk_indexes"] = cur.fetchone()["n"]

            cur.execute(
                """SELECT DISTINCT c.contract_id FROM clauses c
                   JOIN contracts ct ON ct.id = c.contract_id
                   WHERE ct.contract_number LIKE %s
                   ORDER BY c.contract_id LIMIT 5""", (SCALE_PREFIX + "%",))
            scoped_ids = [str(r["contract_id"]) for r in cur.fetchall()]

            unscoped_sql = """
                SELECT c.id, c.contract_id, c.heading, c.body, ct.title
                FROM clauses c JOIN contracts ct ON ct.id = c.contract_id
            """
            scoped_sql = """
                SELECT c.id, c.contract_id, c.heading, c.body, ct.title
                FROM clauses c JOIN contracts ct ON ct.id = c.contract_id
                WHERE c.contract_id = ANY(%s::uuid[])
            """
            result["sql_unscoped_fetch"] = timed(cur, unscoped_sql, repeat=3)
            result["sql_scoped_fetch_5_contracts"] = timed(
                cur, scoped_sql, (scoped_ids,), repeat=10)
            result["explain_unscoped"] = explain(cur, unscoped_sql)
            result["explain_scoped"] = explain(cur, scoped_sql, (scoped_ids,))

            # FK check: delete one clause that two risk findings reference.
            cur.execute(
                """SELECT c.id FROM clauses c
                   JOIN risk_findings r ON r.clause_id = c.id
                   JOIN contracts ct ON ct.id = c.contract_id
                   WHERE ct.contract_number LIKE %s
                   GROUP BY c.id HAVING count(*) >= 1 LIMIT 1""",
                (SCALE_PREFIX + "%",))
            clause_id = str(cur.fetchone()["id"])
            delete_times = []
            plan = None
            for _ in range(5):
                cur.execute("BEGIN")
                cur.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) DELETE FROM clauses WHERE id = %s",
                            (clause_id,))
                if plan is None:
                    p = list(cur.fetchone().values())[0][0]
                    plan = {"execution_ms": round(p["Execution Time"], 2),
                            "top_node": p["Plan"].get("Node Type"),
                            "seq_scans": [n.get("Relation Name")
                                          for n in _walk(p["Plan"])
                                          if n.get("Node Type") == "Seq Scan"]}
                start = time.perf_counter()
                cur.execute("DELETE FROM clauses WHERE id = %s", (clause_id,))
                delete_times.append((time.perf_counter() - start) * 1000)
                cur.execute("ROLLBACK")
            result["fk_delete_clause"] = {**summarise(delete_times), "explain": plan}

        conn.rollback()
    finally:
        conn.close()

    # End-to-end retrieval runs outside the open transaction above.
    cur_size = result["data"]["clauses"]
    repeat = args.e2e_repeats if cur_size <= 5000 else 1
    result["e2e_unscoped"] = end_to_end(args.url, None, repeat)
    result["e2e_scoped_one_contract"] = end_to_end(args.url, scoped_ids[0], repeat)

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k not in {"generated_at"}}, indent=2))
    print(f"wrote {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
