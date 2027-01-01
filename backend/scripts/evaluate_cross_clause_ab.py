"""Ablation of cross-clause retrieval: split-and-merge on vs off.

The main RAG evaluation compares the deployed system with an archived baseline
report. This script isolates one component: the query decomposition plus
coverage-aware merge in ``answer_question``.

For every cross-clause question it runs the same contract-scoped retrieval
twice, in one process:

  * ``off`` - the whole question only (the earlier behaviour);
  * ``on``  - keep one result per question component, then balance.

Two labels are scored:

  * exact: the benchmark's gold clause id was retrieved;
  * category: a clause with the gold clause type was retrieved. With 4,438
    clauses and many clauses of one type per contract, requiring one specific
    id is a strict test of which instance was picked, not of coverage.

Usage (from backend/):
    .venv/Scripts/python.exe scripts/evaluate_cross_clause_ab.py
"""
from __future__ import annotations

import json
import os
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from sqlalchemy import select  # noqa: E402

from app.db.session import SessionLocal  # noqa: E402
from app.models.models import Clause, Contract, User  # noqa: E402
from scripts.evaluate_rag import cross_clause_questions  # noqa: E402

REPORT = BACKEND_ROOT / "ml" / "reports" / "rag_cross_clause_ablation.json"


def run(db, user, question, contract_id, top_k=8):
    from app.services.ai.rag import answer_question

    started = time.perf_counter()
    result = answer_question(db, user, question, contract_ids=[contract_id], top_k=top_k)
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    return result, elapsed_ms


def main() -> int:
    db = SessionLocal()
    try:
        admin = db.execute(select(User).where(User.role == "admin").limit(1)).scalar_one_or_none()
        if admin is None:
            print("No admin user; run scripts/seed.py first.")
            return 1
        user = SimpleNamespace(id=str(admin.id), role="admin", email=admin.email)
        rows = db.execute(
            select(Clause, Contract).join(Contract, Clause.contract_id == Contract.id)
        ).all()
        category_of = {clause.id: (clause.category or "").lower() for clause, _ in rows}
        questions = cross_clause_questions(rows)
        print(f"cross-clause questions: {len(questions)}")

        # The toggle is read at call time, so one process can run both arms.
        results = {"off": [], "balanced": [], "append": []}
        for index, q in enumerate(questions, start=1):
            contract_id = next(c.id for cl, c in rows if cl.id == q["gold_clause_ids"][0])
            gold_ids = set(q["gold_clause_ids"])
            gold_categories = {category_of.get(gid, "") for gid in gold_ids} - {""}
            for arm in ("off", "balanced", "append"):
                os.environ["RAG_DECOMPOSITION"] = "0" if arm == "off" else "1"
                os.environ["RAG_MERGE_MODE"] = arm
                # Rebind the module flag; it is read once per call.
                import app.services.ai.rag as rag_module

                rag_module._DECOMPOSITION_ENABLED = arm != "off"
                res, elapsed_ms = run(db, user, q["question"], contract_id)
                cited = [s["clause_id"] for s in res.get("sources", [])]
                cited_categories = {category_of.get(cid, "") for cid in cited} - {""}
                results[arm].append({
                    "question": q["question"],
                    "gold_ids": sorted(gold_ids),
                    "gold_categories": sorted(gold_categories),
                    "retrieved": cited,
                    "components": res.get("query_components") or [],
                    "exact_both": gold_ids.issubset(cited),
                    "exact_one": bool(gold_ids & set(cited)),
                    "category_both": gold_categories.issubset(cited_categories),
                    "category_one": bool(gold_categories & cited_categories),
                    "latency_ms": round(elapsed_ms, 1),
                })
            if index % 10 == 0:
                print(f"  {index}/{len(questions)} done")

        # Retrieval-only latency, for the comparison with end-to-end time.
        from app.services.ai.rag import retrieve_clauses

        retrieval_times = []
        for q in questions[:10]:
            contract_id = next(c.id for cl, c in rows if cl.id == q["gold_clause_ids"][0])
            started = time.perf_counter()
            retrieve_clauses(db, user, q["question"], contract_ids=[contract_id], top_k=8)
            retrieval_times.append((time.perf_counter() - started) * 1000.0)

        summary = {}
        for arm, arm_rows in results.items():
            n = len(arm_rows) or 1
            summary[arm] = {
                "questions": len(arm_rows),
                "exact_both_clauses": round(sum(r["exact_both"] for r in arm_rows) / n, 4),
                "exact_at_least_one": round(sum(r["exact_one"] for r in arm_rows) / n, 4),
                "category_both_clauses": round(sum(r["category_both"] for r in arm_rows) / n, 4),
                "category_at_least_one": round(sum(r["category_one"] for r in arm_rows) / n, 4),
                "decomposition_triggered": sum(1 for r in arm_rows if r["components"]),
                "latency_ms_median": round(statistics.median([r["latency_ms"] for r in arm_rows]), 1),
            }

        report_retrieval = {
            "samples": len(retrieval_times),
            "median_ms": round(statistics.median(retrieval_times), 1),
            "note": "answer_question adds query embedding, merge and answer generation",
        }

        report = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "task": ("Ablation of query decomposition + coverage-aware merge on the 40 "
                     "cross-clause questions, contract-scoped, top_k = 8."),
            "protocol": {
                "corpus_clauses": len(rows),
                "top_k": 8,
                "scope": "the gold contract only",
                "arms": {
                    "off": "whole question only",
                    "balanced": "one slot per component, then round-robin",
                    "append": "whole-question ranking first, one result per uncovered component appended",
                },
                "same_process": True,
                "deterministic": "no sampling; every question is run in both arms",
            },
            "retrieval_only_latency": report_retrieval,
            "summary": summary,
            "rows": results,
            "limitations": [
                "The gold id is one arbitrary clause of the gold category, so exact-id recall "
                "understates coverage; both labels are reported.",
                "Single machine, one run; latency includes answer generation.",
            ],
        }
        REPORT.parent.mkdir(parents=True, exist_ok=True)
        REPORT.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(summary, indent=2))
        print(f"Saved -> {REPORT}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
