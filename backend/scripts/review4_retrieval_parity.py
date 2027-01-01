"""Review fixes 4, Part 1: old vs new retrieval parity and quality.

Runs the saved 120-question benchmark against the exact old full scan and the
fixed SQL + HNSW path on one disposable copy of the live corpus.  Reports
identical top-10 lists for scoped questions, exact recall for unscoped
questions, and the candidate-pool / ef_search sensitivity.

Usage (from backend/):
    .venv/Scripts/python.exe scripts/review4_retrieval_parity.py \
        --db-name contracts_scale_YYYYMMDD_HHMMSS [--keep-db]
    .venv/Scripts/python.exe scripts/review4_retrieval_parity.py \
        --mode knobs --db-name ... --pool 1600 --ef-search 400
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "scripts"))

from review3_retrieval_quality import (  # noqa: E402
    DEFAULT_COMPANY, RESULTS_DIR, copy_corpus, create_db, drop_db, guard,
    make_engine, plain, retrieve_old, run_alembic, with_db, summarize,
)

OUT_DIR = ROOT / "results" / "review-fixes-4"
BENCHMARK = BACKEND / "ml" / "reports" / "rag_evaluation.json"
PROTOCOLS = {
    "heading_scoped": {"kind": "single", "scoped": True, "top_k": 10},
    "phrase_grounded_scoped": {"kind": "phrase", "scoped": True, "top_k": 10},
    "heading_unscoped": {"kind": "single", "scoped": False, "top_k": 10},
    "two_clause_scoped": {"kind": "cross", "scoped": True, "top_k": 8},
    "two_clause_unscoped": {"kind": "cross", "scoped": False, "top_k": 8},
}


def rank_of(gold: str, ids: list[str]) -> int | None:
    return ids.index(gold) + 1 if gold in ids else None


def answer_ids(retrieve, db, user, question, contract_ids, decompose, merge) -> tuple[list[str], dict]:
    started = time.perf_counter()
    whole = retrieve(db, user, question, contract_ids, top_k=8)
    parts = decompose(question)
    if len(parts) >= 2:
        components = [retrieve(db, user, part, contract_ids, top_k=4) for part in parts]
        merged = merge(whole, components, 8, mode="append")
    else:
        merged = whole
    ms = (time.perf_counter() - started) * 1000.0
    return [b["clause_id"] for b in merged][:8], {"parts": parts, "ms": ms}


def run_system(retrieve, decompose, merge, db, user, questions, clause_to_contract) -> dict:
    out = {}
    for name, spec in PROTOCOLS.items():
        latencies, rows = [], []
        if spec["kind"] == "cross":
            if not questions["cross"]:
                continue
            for q in questions["cross"]:
                cid = clause_to_contract.get(q["gold_clause_ids"][0])
                contract_ids = [cid] if spec["scoped"] else None
                ids, meta = answer_ids(retrieve, db, user, q["question"], contract_ids,
                                       decompose, merge)
                db.rollback()
                latencies.append(meta["ms"])
                got = [g in ids for g in q["gold_clause_ids"]]
                rows.append({"question": q["question"],
                             "gold": q["gold_clause_ids"], "retrieved": ids,
                             "both": all(got), "one": any(got), "ms": round(meta["ms"], 1)})
            n = len(rows)
            out[name] = {
                "questions": n,
                "both_clauses_found": round(sum(r["both"] for r in rows) / n, 4),
                "at_least_one_found": round(sum(r["one"] for r in rows) / n, 4),
                "latency": summarize(latencies), "per_question": rows,
            }
        else:
            for q in questions["single"]:
                question = (f"Which clause states: {q['gold_phrase']}?"
                            if spec["kind"] == "phrase" else q["question"])
                contract_ids = [q["gold_contract_id"]] if spec["scoped"] else None
                started = time.perf_counter()
                ids = [b["clause_id"] for b in retrieve(db, user, question, contract_ids,
                                                        top_k=spec["top_k"])]
                ms = (time.perf_counter() - started) * 1000.0
                db.rollback()
                latencies.append(ms)
                rank = rank_of(q["gold_clause_id"], ids)
                rows.append({"question": question, "gold": q["gold_clause_id"],
                             "retrieved": ids, "rank": rank,
                             "in_top5": rank is not None and rank <= 5,
                             "in_top10": rank is not None and rank <= 10,
                             "ms": round(ms, 1)})
            n = len(rows)
            out[name] = {
                "questions": n,
                "recall_at_5": round(sum(r["in_top5"] for r in rows) / n, 4),
                "recall_at_10": round(sum(r["in_top10"] for r in rows) / n, 4),
                "latency": summarize(latencies), "per_question": rows,
            }
    return out


def compare(old: dict, new: dict) -> dict:
    result = {}
    for name, spec in PROTOCOLS.items():
        o, n = old[name], new[name]
        if spec["kind"] == "cross":
            same = sum(1 for a, b in zip(o["per_question"], n["per_question"])
                       if a["retrieved"] == b["retrieved"])
            flips = {"old_only": sum(1 for a, b in zip(o["per_question"], n["per_question"])
                                     if a["both"] and not b["both"]),
                     "new_only": sum(1 for a, b in zip(o["per_question"], n["per_question"])
                                     if b["both"] and not a["both"])}
            result[name] = {
                "identical_top8_lists": same,
                "questions": len(n["per_question"]),
                "old": {k: o[k] for k in ("both_clauses_found", "at_least_one_found", "latency")},
                "new": {k: n[k] for k in ("both_clauses_found", "at_least_one_found", "latency")},
                "both_found_flips": flips,
            }
        else:
            same = sum(1 for a, b in zip(o["per_question"], n["per_question"])
                       if a["retrieved"] == b["retrieved"])
            overlap = [len(set(a["retrieved"]) & set(b["retrieved"]))*10.0/10
                       for a, b in zip(o["per_question"], n["per_question"])]
            rank_changes = sum(1 for a, b in zip(o["per_question"], n["per_question"])
                               if a["rank"] != b["rank"])
            result[name] = {
                "identical_top10_lists": same,
                "questions": len(n["per_question"]),
                "mean_top10_overlap": round(statistics.fmean(overlap), 4),
                "rank_changes": rank_changes,
                "old": {k: o[k] for k in ("recall_at_5", "recall_at_10", "latency")},
                "new": {k: n[k] for k in ("recall_at_5", "recall_at_10", "latency")},
                "lost_from_top5": sum(1 for a, b in zip(o["per_question"], n["per_question"])
                                      if a["in_top5"] and not b["in_top5"]),
                "gained_in_top5": sum(1 for a, b in zip(o["per_question"], n["per_question"])
                                      if b["in_top5"] and not a["in_top5"]),
            }
    return result


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db-name", required=True)
    ap.add_argument("--mode", choices=["full", "knobs"], default="full")
    ap.add_argument("--pool", type=int, default=400)
    ap.add_argument("--ef-search", type=int, default=400)
    ap.add_argument("--keep-db", action="store_true")
    ap.add_argument("--reuse-old", default=str(OUT_DIR / "retrieval_parity.json"))
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    from app.core.config import settings
    from app.services.ai.rag import (retrieve_clauses, _decompose_question,
                                     _merge_component_blocks)

    owner_base = plain(settings.sqlalchemy_database_uri)
    db_name = guard(args.db_name)
    owner_url = with_db(owner_base, db_name)
    app_user = settings.APP_DATABASE_USER or "clm_app"
    app_password = settings.APP_DATABASE_PASSWORD or "clm_app_local"
    app_url = with_db(owner_base, db_name, app_user, app_password).replace(
        "postgresql://", "postgresql+psycopg2://", 1)
    os.environ["RAG_VECTOR_POOL"] = str(args.pool)
    os.environ["RAG_HNSW_EF_SEARCH"] = str(args.ef_search)

    benchmark = json.loads(BENCHMARK.read_text(encoding="utf-8"))
    questions = {"single": benchmark["rows"], "cross": benchmark["cross_rows"]}
    created = False
    # Create/copy only when the database is absent; an existing one is reused.
    import psycopg2
    conn = psycopg2.connect(plain(with_db(owner_base, "postgres")))
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_database WHERE datname=%s", (db_name,))
        exists = bool(cur.fetchone())
    conn.close()
    try:
        if not exists:
            create_db(owner_base, db_name)
            created = True
            run_alembic(owner_url, [owner_base, app_url, app_password])
            print("copied", copy_corpus(owner_base, owner_url, [owner_base, app_url, app_password]))
        engine, Sess = make_engine(app_url)
        try:
            db = Sess()
            db.info["company_id"] = DEFAULT_COMPANY
            user = SimpleNamespace(id="00000000-0000-0000-0000-000000000000",
                                   role="admin", company_id=DEFAULT_COMPANY)
            from sqlalchemy import text
            clause_to_contract = {str(r[0]): str(r[1]) for r in db.execute(
                text("SELECT id, contract_id FROM clauses")).all()}
            db.rollback()
            if args.mode == "knobs":
                protocols = ["heading_unscoped"]
                subset = {"single": questions["single"], "cross": []}
                new = run_system(retrieve_clauses, _decompose_question,
                                 _merge_component_blocks, db, user, subset,
                                 clause_to_contract)
                payload = {"pool": args.pool, "ef_search": args.ef_search,
                           "protocols": {k: new[k] for k in protocols}}
                out = Path(args.out or OUT_DIR / f"knobs_pool_{args.pool}_ef_{args.ef_search}.json")
                out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
                print(json.dumps({k: {kk: new[k][kk] for kk in
                                      ("recall_at_5", "recall_at_10", "latency")}
                                  for k in protocols}, indent=2))
                print("wrote", out)
                return 0

            # Old side: reuse saved per-question lists when present.
            reuse = Path(args.reuse_old)
            old = None
            if reuse.exists():
                saved = json.loads(reuse.read_text(encoding="utf-8"))
                if (saved.get("old")
                        and len(saved["old"].get("heading_scoped", {}).get("per_question", [])) == 80
                        and len(saved["old"].get("two_clause_scoped", {}).get("per_question", [])) == 40):
                    old = saved["old"]
                    print("reused old retrieval lists")
            if old is None:
                t0 = time.perf_counter()
                old = run_system(retrieve_old, _decompose_question,
                                 _merge_component_blocks, db, user, questions,
                                 clause_to_contract)
                print(f"old run {time.perf_counter()-t0:.1f}s")
            new = run_system(retrieve_clauses, _decompose_question,
                             _merge_component_blocks, db, user, questions,
                             clause_to_contract)
            payload = {
                "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "database": db_name,
                "pool": args.pool,
                "ef_search": args.ef_search,
                "questions_hash": __import__("hashlib").sha256(
                    json.dumps([(q["question"], q.get("gold_clause_id"), q.get("gold_phrase"))
                                for q in questions["single"]], sort_keys=True).encode()).hexdigest(),
                "old": old,
                "new": new,
                "comparison": compare(old, new),
            }
            out = Path(args.out or OUT_DIR / "retrieval_parity.json")
            out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            print(json.dumps({k: {kk: v[kk] for kk in
                                  ("identical_top10_lists", "recall_at_5", "recall_at_10",
                                   "identical_top8_lists", "both_clauses_found")
                                  if kk in v}
                              for k, v in payload["comparison"].items()}, indent=2))
            print("wrote", out)
        finally:
            engine.dispose()
    finally:
        if created and not args.keep_db:
            drop_db(owner_base, db_name)
            print("dropped", db_name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
