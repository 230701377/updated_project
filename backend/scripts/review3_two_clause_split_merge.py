"""Part 3 (review fixes 3): two-clause retrieval with split and merge.

Measures the opt-in RAG_SPLIT_MERGE path against the served default (flag off)
on the same 40 two-clause questions and the same 80 single-clause questions,
in a disposable copy of the real corpus.

  * flag off: current behaviour (decompose, then append component results)
  * flag on:  split the question, retrieve top-k for each part, merge with the
              balanced round-robin merge so each part gets slots

The flag stays off by default.  Nothing is enabled for the served system.

Usage (from backend/):
    .venv/Scripts/python.exe scripts/review3_two_clause_split_merge.py
"""
from __future__ import annotations

import argparse
import json
import os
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
    BENCHMARK, DEFAULT_COMPANY, RESULTS_DIR, copy_corpus, create_db, drop_db,
    guard, make_engine, plain, run_alembic, summarize, with_db,
)


def run_protocols(db, user, answer_question, single_q, cross_q, top_k_single=10,
                  top_k_cross=8):
    out = {}
    protocols = {
        "two_clause_unscoped": {"scoped": False, "kind": "cross"},
        "two_clause_scoped": {"scoped": True, "kind": "cross"},
        "heading_unscoped": {"scoped": False, "kind": "heading"},
        "heading_scoped": {"scoped": True, "kind": "heading"},
        "phrase_grounded_scoped": {"scoped": True, "kind": "phrase"},
    }
    for name, spec in protocols.items():
        latencies = []
        hits5 = hits10 = both = one = 0
        per_question = []
        if spec["kind"] == "cross":
            for q in cross_q:
                contract_ids = None
                if spec["scoped"]:
                    contract_ids = [q["_contract_id"]]
                started = time.perf_counter()
                res = answer_question(db, user, q["question"], contract_ids=contract_ids,
                                      top_k=top_k_cross)
                elapsed = (time.perf_counter() - started) * 1000.0
                db.rollback()
                ids = [s["clause_id"] for s in res.get("sources", [])]
                got = [g in ids for g in q["gold_clause_ids"]]
                latencies.append(elapsed)
                both += int(all(got))
                one += int(any(got))
                per_question.append({
                    "question": q["question"], "both_found": all(got),
                    "at_least_one_found": any(got),
                    "parts": res.get("query_components") or [],
                    "retrieved": ids, "ms": round(elapsed, 1),
                })
            n = len(per_question)
            out[name] = {
                "questions": n,
                "both_clauses_found": round(both / n, 4),
                "at_least_one_found": round(one / n, 4),
                "latency": summarize(latencies),
                "per_question": per_question,
            }
        else:
            for q in single_q:
                question = (f"Which clause states: {q['gold_phrase']}?"
                            if spec["kind"] == "phrase" else q["question"])
                contract_ids = [q["gold_contract_id"]] if spec["scoped"] else None
                started = time.perf_counter()
                res = answer_question(db, user, question, contract_ids=contract_ids,
                                      top_k=top_k_single)
                elapsed = (time.perf_counter() - started) * 1000.0
                db.rollback()
                ids = [s["clause_id"] for s in res.get("sources", [])]
                rank = ids.index(q["gold_clause_id"]) + 1 if q["gold_clause_id"] in ids else None
                latencies.append(elapsed)
                hits5 += int(rank is not None and rank <= 5)
                hits10 += int(rank is not None and rank <= 10)
                per_question.append({
                    "question": question, "rank": rank,
                    "in_top5": rank is not None and rank <= 5,
                    "ms": round(elapsed, 1),
                })
            n = len(per_question)
            out[name] = {
                "questions": n,
                "recall_at_5": round(hits5 / n, 4),
                "recall_at_10": round(hits10 / n, 4),
                "latency": summarize(latencies),
                "per_question": per_question,
            }
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db-name", default=None)
    parser.add_argument("--keep-db", action="store_true")
    args = parser.parse_args()

    from app.core.config import settings
    from app.services.ai.rag import answer_question

    owner_base = plain(settings.sqlalchemy_database_uri)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    db_name = guard(args.db_name or f"contracts_scale_{stamp}")
    owner_url = with_db(owner_base, db_name)
    app_user = settings.APP_DATABASE_USER or "clm_app"
    app_password = settings.APP_DATABASE_PASSWORD or "clm_app_local"
    app_url = with_db(owner_base, db_name, app_user, app_password).replace(
        "postgresql://", "postgresql+psycopg2://", 1)
    secrets = [owner_base, app_url, app_password]

    benchmark = json.loads(BENCHMARK.read_text(encoding="utf-8"))
    single_q = benchmark["rows"]
    cross_q = benchmark["cross_rows"]
    if len(single_q) != 80 or len(cross_q) != 40:
        raise SystemExit("expected 80 single and 40 two-clause questions")

    created = False
    try:
        create_db(owner_base, db_name)
        created = True
        run_alembic(owner_url, secrets)
        stats = copy_corpus(owner_base, owner_url, secrets)
        print(f"corpus copied: {stats}")

        engine, Sess = make_engine(app_url)
        try:
            db = Sess()
            db.info["company_id"] = DEFAULT_COMPANY
            user = SimpleNamespace(id="00000000-0000-0000-0000-000000000000",
                                   role="admin", company_id=DEFAULT_COMPANY)
            from sqlalchemy import text
            mapping = {str(r[0]): str(r[1]) for r in
                       db.execute(text("SELECT id, contract_id FROM clauses")).all()}
            db.rollback()
            for q in cross_q:
                q["_contract_id"] = mapping[q["gold_clause_ids"][0]]

            runs = {}
            for label, flag in (("flag_off", "0"), ("flag_on", "1")):
                os.environ["RAG_SPLIT_MERGE"] = flag
                # Warm-up call outside timing.
                answer_question(db, user, cross_q[0]["question"],
                                contract_ids=[cross_q[0]["_contract_id"]], top_k=8)
                db.rollback()
                runs[label] = run_protocols(db, user, answer_question, single_q, cross_q)

            # Differences, per protocol.
            comparison = {}
            for name in runs["flag_off"]:
                a = runs["flag_off"][name]
                b = runs["flag_on"][name]
                entry = {
                    "questions": a["questions"],
                    "flag_off": {k: a[k] for k in a if k not in ("per_question",)},
                    "flag_on": {k: b[k] for k in b if k not in ("per_question",)},
                }
                if "both_clauses_found" in a:
                    fa = [r["both_found"] for r in a["per_question"]]
                    fb = [r["both_found"] for r in b["per_question"]]
                    entry["both_found_flips"] = {
                        "lost_with_flag_on": sum(1 for x, y in zip(fa, fb) if x and not y),
                        "gained_with_flag_on": sum(1 for x, y in zip(fa, fb) if y and not x),
                    }
                else:
                    ra = [r["rank"] for r in a["per_question"]]
                    rb = [r["rank"] for r in b["per_question"]]
                    entry["rank_changes"] = {
                        "gold_rank_changed": sum(1 for x, y in zip(ra, rb) if x != y),
                        "lost_from_top5": sum(1 for x, y in zip(ra, rb)
                                              if x is not None and x <= 5
                                              and (y is None or y > 5)),
                        "gained_in_top5": sum(1 for x, y in zip(ra, rb)
                                              if (x is None or x > 5)
                                              and y is not None and y <= 5),
                    }
                comparison[name] = entry

            payload = {
                "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "database": db_name,
                "task": "Two-clause split-and-merge retrieval (review fixes 3, part 3)",
                "flag": ("RAG_SPLIT_MERGE, default off. Flag off keeps the served "
                         "append path; flag on retrieves top-k per part and merges "
                         "with the balanced round-robin merge."),
                "corpus": stats,
                "latency_note": ("Latency covers answer_question (retrieval plus the "
                                 "deterministic answer assembly), one call per question, "
                                 "single local worker."),
                "comparison": comparison,
                "runs": runs,
            }
            RESULTS_DIR.mkdir(parents=True, exist_ok=True)
            (RESULTS_DIR / "two_clause_split_merge.json").write_text(
                json.dumps(payload, indent=2), encoding="utf-8")
            print(json.dumps(comparison, indent=2))
            print(f"wrote {RESULTS_DIR / 'two_clause_split_merge.json'}")
        finally:
            engine.dispose()
    finally:
        os.environ.pop("RAG_SPLIT_MERGE", None)
        if created and not args.keep_db:
            try:
                drop_db(owner_base, db_name)
                print(f"dropped {db_name}")
            except Exception as exc:
                print(f"drop failed: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
