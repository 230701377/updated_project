"""Evaluate retrieval-augmented answering on the deployed contract corpus.

This is an *intrinsic*, automatically constructed benchmark: questions are
built from a clause's heading and a distinctive phrase, so the gold evidence is
known without human annotation. It measures:

* retrieval recall@k for the gold clause;
* citation accuracy (is the gold clause cited, and on the right page);
* answer support (share of answer tokens found in the cited excerpts);
* cross-clause recall (does a two-part question retrieve *both* clauses).

It does not replace a human-annotated benchmark such as LegalBench-RAG; it makes
the deployed system's behaviour measurable and reproducible.

Usage:  .venv/Scripts/python.exe scripts/evaluate_rag.py [--limit 120]
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, ".")

from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.models import Clause, Contract, User
from app.services.ai.rag import answer_question

REPORT = Path("ml/reports/rag_evaluation.json")

STOP = {
    "the", "a", "an", "of", "to", "is", "are", "was", "were", "be", "been",
    "and", "or", "in", "on", "for", "by", "with", "as", "at", "this", "that",
    "shall", "will", "may", "any", "all", "such", "other", "its", "it", "if",
}


def tokens(text: str) -> set[str]:
    return {
        t for t in re.findall(r"[a-z0-9]+", (text or "").lower())
        if t not in STOP and len(t) > 2
    }


def containment(answer: str, context: str) -> float:
    a = tokens(answer)
    if not a:
        return 1.0
    return len(a & tokens(context)) / len(a)


def keyphrase(body: str, n: int = 7) -> str:
    words = re.findall(r"[A-Za-z0-9]+", body)
    if len(words) <= n:
        return " ".join(words)
    # A phrase from the middle of the clause is less likely to repeat the heading.
    start = max(0, len(words) // 3)
    return " ".join(words[start:start + n])


def single_clause_questions(rows, limit: int):
    out = []
    for clause, contract in rows:
        body = (clause.body or "").strip()
        heading = (clause.heading or "").strip()
        if len(body) < 220 or not heading or clause.embedding is None:
            continue
        phrase = keyphrase(body)
        out.append({
            "question": f"What does the contract say about {heading}?",
            "gold_clause_id": clause.id,
            "gold_contract_id": contract.id,
            "gold_page": clause.page_number,
            "gold_phrase": phrase,
        })
        if len(out) >= limit:
            break
    return out


def cross_clause_questions(rows, limit: int = 40):
    by_contract: dict[str, list] = {}
    for clause, contract in rows:
        if clause.embedding is not None and (clause.heading or "").strip():
            by_contract.setdefault(contract.id, []).append(clause)

    pairs = [("termination", "governing_law"), ("confidentiality", "indemnification"),
             ("payment", "termination"), ("liability", "indemnification"),
             ("renewal", "termination")]
    out = []
    for contract_id, clauses in by_contract.items():
        by_cat: dict[str, list] = {}
        for c in clauses:
            by_cat.setdefault((c.category or "").lower(), []).append(c)
        for left, right in pairs:
            if left in by_cat and right in by_cat:
                a, b = by_cat[left][0], by_cat[right][0]
                out.append({
                    "question": (f"How do the {left.replace('_', ' ')} and "
                                 f"{right.replace('_', ' ')} provisions interact?"),
                    "gold_clause_ids": [a.id, b.id],
                    "gold_pages": [a.page_number, b.page_number],
                })
                break
        if len(out) >= limit:
            break
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=120)
    parser.add_argument("--report", type=Path, default=REPORT)
    args = parser.parse_args()

    db = SessionLocal()
    try:
        admin = db.execute(select(User).where(User.role == "admin").limit(1)).scalar_one_or_none()
        if admin is None:
            print("No admin user found; run scripts/seed.py first.")
            return 1
        # A plain object is enough: the service only reads role/id for scoping.
        user = SimpleNamespace(id=str(admin.id), role="admin", email=admin.email)

        rows = db.execute(
            select(Clause, Contract).join(Contract, Clause.contract_id == Contract.id)
        ).all()
        print(f"corpus: {len(rows)} clauses across {len({c.id for _, c in rows})} contracts")

        questions = single_clause_questions(rows, args.limit)
        results = []
        scoped_results = []
        phrase_results = []
        single_latency = []
        for q in questions:
            t0 = time.perf_counter()
            res = answer_question(db, user, q["question"], top_k=5)
            single_latency.append((time.perf_counter() - t0) * 1000.0)
            scoped = answer_question(db, user, q["question"],
                                     contract_ids=[q["gold_contract_id"]], top_k=5)
            cited_ids = [s["clause_id"] for s in res.get("sources", [])]
            cited_pages = [s.get("page_number") for s in res.get("sources", [])]
            context = " ".join(s.get("excerpt") or "" for s in res.get("sources", []))
            answer = res.get("answer") or ""
            results.append({
                **q,
                "retrieved": cited_ids,
                "hit_at_1": bool(cited_ids[:1] == [q["gold_clause_id"]]),
                "hit_at_5": q["gold_clause_id"] in cited_ids,
                "page_cited": q["gold_page"] in cited_pages,
                "components": res.get("query_components") or [],
                "answer_contains_phrase": q["gold_phrase"].lower() in answer.lower(),
                "answer_support": round(containment(answer, context), 3),
                "answer_tokens_supported": containment(answer, context) >= 0.5,
            })
            s_ids = [s["clause_id"] for s in scoped.get("sources", [])]
            s_pages = [s.get("page_number") for s in scoped.get("sources", [])]
            s_ctx = " ".join(s.get("excerpt") or "" for s in scoped.get("sources", []))
            scoped_results.append({
                "hit_at_1": bool(s_ids[:1] == [q["gold_clause_id"]]),
                "hit_at_5": q["gold_clause_id"] in s_ids,
                "page_cited": q["gold_page"] in s_pages,
                "answer_support": containment(scoped.get("answer") or "", s_ctx) >= 0.5,
            })
            # Second protocol: the question quotes a distinctive phrase from the
            # clause, so the gold evidence is unambiguous. Heading-only questions
            # above are harder because many clauses share a heading.
            pq = f"Which clause states: {q['gold_phrase']}?"
            pres = answer_question(db, user, pq, contract_ids=[q["gold_contract_id"]], top_k=5)
            p_ids = [s["clause_id"] for s in pres.get("sources", [])]
            phrase_results.append({
                "hit_at_1": bool(p_ids[:1] == [q["gold_clause_id"]]),
                "hit_at_5": q["gold_clause_id"] in p_ids,
            })

        n = len(results) or 1
        sn = len(scoped_results) or 1
        pn = len(phrase_results) or 1
        phrase_grounded = {
            "retrieval_recall_at_1": round(sum(r["hit_at_1"] for r in phrase_results) / pn, 4),
            "retrieval_recall_at_5": round(sum(r["hit_at_5"] for r in phrase_results) / pn, 4),
            "citation_accuracy": round(sum(r["hit_at_5"] for r in phrase_results) / pn, 4),
        }
        scoped_single = {
            "retrieval_recall_at_1": round(sum(r["hit_at_1"] for r in scoped_results) / sn, 4),
            "retrieval_recall_at_5": round(sum(r["hit_at_5"] for r in scoped_results) / sn, 4),
            "citation_accuracy": round(sum(r["hit_at_5"] for r in scoped_results) / sn, 4),
            "page_citation_accuracy": round(sum(r["page_cited"] for r in scoped_results) / sn, 4),
            "answers_supported_rate": round(sum(r["answer_support"] for r in scoped_results) / sn, 4),
        }
        def latency_block(samples):
            if not samples:
                return {"samples": 0, "median_ms": None, "p95_ms": None, "mean_ms": None}
            ordered = sorted(samples)
            p95 = ordered[min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))]
            return {
                "samples": len(samples),
                "median_ms": round(statistics.median(ordered), 1),
                "p95_ms": round(p95, 1),
                "mean_ms": round(statistics.fmean(ordered), 1),
            }

        single = {
            "questions": len(results),
            "latency": latency_block(single_latency),
            "decomposition_triggered": sum(1 for r in results if r.get("components")),
            "retrieval_recall_at_1": round(sum(r["hit_at_1"] for r in results) / n, 4),
            "retrieval_recall_at_5": round(sum(r["hit_at_5"] for r in results) / n, 4),
            "citation_accuracy": round(sum(r["hit_at_5"] for r in results) / n, 4),
            "page_citation_accuracy": round(sum(r["page_cited"] for r in results) / n, 4),
            "answer_phrase_recall": round(sum(r["answer_contains_phrase"] for r in results) / n, 4),
            "answer_support": round(sum(r["answer_support"] for r in results) / n, 4),
            "answers_supported_rate": round(sum(r["answer_tokens_supported"] for r in results) / n, 4),
        }

        cross = cross_clause_questions(rows)
        cross_rows = []
        scoped_cross = []
        cross_latency = []
        for q in cross:
            t0 = time.perf_counter()
            res = answer_question(db, user, q["question"], top_k=8)
            cross_latency.append((time.perf_counter() - t0) * 1000.0)
            cited = [s["clause_id"] for s in res.get("sources", [])]
            both = all(g in cited for g in q["gold_clause_ids"])
            any_one = any(g in cited for g in q["gold_clause_ids"])
            cross_rows.append({**q, "retrieved": cited,
                               "components": res.get("query_components") or [],
                               "both_retrieved": both, "one_retrieved": any_one})
            cid = next((c.id for cl, c in rows if cl.id == q["gold_clause_ids"][0]), None)
            sc = answer_question(db, user, q["question"], contract_ids=[cid], top_k=8) if cid else {"sources": []}
            s_cited = [s["clause_id"] for s in sc.get("sources", [])]
            scoped_cross.append({
                "both_retrieved": all(g in s_cited for g in q["gold_clause_ids"]),
                "one_retrieved": any(g in s_cited for g in q["gold_clause_ids"]),
            })
        m = len(cross_rows) or 1
        sm = len(scoped_cross) or 1
        cross_summary = {
            "questions": len(cross_rows),
            "latency": latency_block(cross_latency),
            "decomposition_triggered": sum(1 for r in cross_rows if r.get("components")),
            "decomposition_share": round(
                sum(1 for r in cross_rows if r.get("components")) / m, 4),
            "global_both_clauses_retrieved": round(sum(r["both_retrieved"] for r in cross_rows) / m, 4),
            "global_at_least_one_retrieved": round(sum(r["one_retrieved"] for r in cross_rows) / m, 4),
            "scoped_both_clauses_retrieved": round(sum(r["both_retrieved"] for r in scoped_cross) / sm, 4),
            "scoped_at_least_one_retrieved": round(sum(r["one_retrieved"] for r in scoped_cross) / sm, 4),
        }

        report = {
            "task": "Intrinsic RAG retrieval/citation evaluation on the deployed corpus.",
            "method": ("Questions are generated from a clause heading plus a distinctive phrase; "
                       "gold evidence is the source clause. Cross-clause questions pair two "
                       "categories in the same contract."),
            "corpus": {"clauses": len(rows),
                       "contracts": len({c.id for _, c in rows})},
            "single_clause_global": single,
            "single_clause_contract_scoped": scoped_single,
            "single_clause_phrase_grounded": phrase_grounded,
            "cross_clause": cross_summary,
            "rows": results,
            "cross_rows": cross_rows,
            "examples": results[:10],
            "cross_examples": cross_rows[:10],
            "limitations": ("Automatically constructed questions measure retrieval and citation, "
                            "not legal reasoning quality; a human-annotated set (LegalBench-RAG) "
                            "is still required for an external claim."),
        }
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")

        print(json.dumps({k: report[k] for k in ("single_clause_global", "single_clause_contract_scoped", "single_clause_phrase_grounded", "cross_clause")}, indent=2))
        print(f"Saved -> {args.report}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
