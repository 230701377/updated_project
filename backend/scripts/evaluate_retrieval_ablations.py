"""Retrieval ablations on the frozen 80 single-clause and 40 cross-clause questions.

Protocol
--------
* Questions and gold clause ids come from ``ml/reports/rag_evaluation.json``
  (generated from the deployed corpus), so the same questions are reused.
* Every variant retrieves inside the gold contract only, as the current
  cross-clause benchmark does.
* The 120 questions are split deterministically: every fifth question (by a
  stable sort) is held out. The variant is chosen on the development 96, then
  the held-out 24 are scored once.
* Variants: RRF at k = 5, 10, 20; dense only; BM25 only; clause-type filter;
  per-component decomposition with one slot per clause type.
* Dense means the deployed hashed TF-IDF embedding stored in pgvector, not a
  neural sentence encoder. It is labelled as such.

Outputs ``results/task-2.4-retrieval/report.json`` and ``README.md``. The
default retrieval path is unchanged.
"""
from __future__ import annotations

import json
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

import numpy as np  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.db.session import SessionLocal  # noqa: E402
from app.models.models import Clause, Contract  # noqa: E402
from app.services.ai.embeddings import dense_scores, encode_one  # noqa: E402
from app.services.ai.rag import _bm25_lexical_scores  # noqa: E402

BASELINE_REPORT = BACKEND_ROOT / "ml" / "reports" / "rag_evaluation.json"
OUT = BACKEND_ROOT.parent / "results" / "task-2.4-retrieval"
K_RRF = 60
KS = (5, 10, 20)


def load_corpus():
    db = SessionLocal()
    try:
        rows = db.execute(
            select(Clause, Contract).join(Contract, Clause.contract_id == Contract.id)
        ).all()
    finally:
        db.close()
    corpus = []
    for clause, contract in rows:
        corpus.append({
            "id": clause.id,
            "contract_id": contract.id,
            "heading": clause.heading or "",
            "body": clause.body or "",
            "category": (clause.category or "").lower(),
            "embedding": clause.embedding,
        })
    by_contract: dict[str, list[dict]] = {}
    for item in corpus:
        if item["embedding"] is not None:
            by_contract.setdefault(item["contract_id"], []).append(item)
    return corpus, by_contract


def rank_lists(question: str, candidates: list[dict]):
    docs = [(c["heading"], c["body"]) for c in candidates]
    lexical = _bm25_lexical_scores(question, docs)
    matrix = np.asarray([c["embedding"] for c in candidates], dtype=np.float32)
    dense = dense_scores(matrix, encode_one(question))
    dense_order = np.argsort(-dense)
    lexical_order = np.argsort(-np.asarray(lexical))
    dense_rank = np.empty(len(candidates), dtype=int)
    lexical_rank = np.empty(len(candidates), dtype=int)
    dense_rank[dense_order] = np.arange(1, len(candidates) + 1)
    lexical_rank[lexical_order] = np.arange(1, len(candidates) + 1)
    rrf = 1.0 / (K_RRF + dense_rank) + 1.0 / (K_RRF + lexical_rank)
    return dense, np.asarray(lexical), rrf


def ranked(candidates, order):
    return [candidates[i]["id"] for i in order]


def evaluate_questions(questions, by_contract, variant: str) -> dict:
    single_hits = {k: 0 for k in KS}
    cross_both = {k: 0 for k in KS}
    cross_one = {k: 0 for k in KS}
    latencies = []
    for question in questions:
        contract_id = question["contract_id"]
        candidates = by_contract.get(contract_id, [])
        if not candidates:
            continue
        gold = set(question["gold_ids"])
        started = time.perf_counter()
        dense, lexical, rrf = rank_lists(question["question"], candidates)
        base_order = np.argsort(-rrf)
        if variant == "dense":
            order = list(np.argsort(-dense))
        elif variant == "bm25":
            order = list(np.argsort(-lexical))
        elif variant == "type_filter":
            allowed = [i for i, c in enumerate(candidates) if c["category"] in question["gold_categories"]]
            allowed.sort(key=lambda i: -rrf[i])
            order = allowed + [i for i in base_order if i not in allowed]
        elif variant == "decompose":
            order, seen = [], set()
            for category in question["gold_categories"]:
                block = [i for i, c in enumerate(candidates) if c["category"] == category]
                block.sort(key=lambda i: -rrf[i])
                for i in block:
                    if i not in seen:
                        order.append(i)
                        seen.add(i)
                        break
            order += [i for i in base_order if i not in seen]
        else:
            order = list(base_order)
        latencies.append((time.perf_counter() - started) * 1000.0)
        retrieved = ranked(candidates, order)
        if len(gold) == 1:
            for k in KS:
                if gold.issubset(set(retrieved[:k])):
                    single_hits[k] += 1
        else:
            for k in KS:
                top = set(retrieved[:k])
                cross_both[k] += gold.issubset(top)
                cross_one[k] += bool(gold & top)
    n_single = sum(1 for q in questions if len(q["gold_ids"]) == 1)
    n_cross = len(questions) - n_single
    return {
        "single_questions": n_single,
        "cross_questions": n_cross,
        "single_recall_at_k": {str(k): round(single_hits[k] / n_single, 4) if n_single else None for k in KS},
        "cross_both_clauses_at_k": {str(k): round(cross_both[k] / n_cross, 4) if n_cross else None for k in KS},
        "cross_at_least_one_at_k": {str(k): round(cross_one[k] / n_cross, 4) if n_cross else None for k in KS},
        "median_latency_ms": round(statistics.median(latencies), 1) if latencies else None,
    }


def build_questions() -> list[dict]:
    report = json.loads(BASELINE_REPORT.read_text(encoding="utf-8"))
    questions = []
    for row in report["rows"]:
        questions.append({
            "key": f"single:{row['gold_clause_id']}",
            "kind": "single",
            "contract_id": row["gold_contract_id"],
            "question": row["question"],
            "gold_ids": [row["gold_clause_id"]],
            "gold_categories": [],
        })
    for row in report["cross_rows"]:
        contract_id = row.get("gold_contract_id")
        if contract_id is None:
            # Cross rows store only clause ids; recover the contract from the corpus.
            contract_id = None
        questions.append({
            "key": f"cross:{'|'.join(sorted(row['gold_clause_ids']))}",
            "kind": "cross",
            "contract_id": contract_id,
            "question": row["question"],
            "gold_ids": list(row["gold_clause_ids"]),
            "gold_categories": [],
        })
    return questions


def main() -> int:
    corpus, by_contract = load_corpus()
    id_to_contract = {c["id"]: c["contract_id"] for c in corpus}
    id_to_category = {c["id"]: c["category"] for c in corpus}
    questions = build_questions()
    for q in questions:
        if q["contract_id"] is None and q["gold_ids"]:
            q["contract_id"] = id_to_contract.get(q["gold_ids"][0])
        q["gold_categories"] = sorted({id_to_category.get(g, "") for g in q["gold_ids"]} - {""})
    questions = [q for q in questions if q["contract_id"]]

    # Deterministic split: every fifth question after a stable sort is held out.
    ordered = sorted(questions, key=lambda q: q["key"])
    dev = [q for i, q in enumerate(ordered) if i % 5 != 0]
    holdout = [q for i, q in enumerate(ordered) if i % 5 == 0]

    variants = ["rrf", "dense", "bm25", "type_filter", "decompose"]
    dev_results = {variant: evaluate_questions(dev, by_contract, variant) for variant in variants}
    # Selection: both-clause recall@10 first, then single recall@10.
    best = max(variants, key=lambda v: (
        dev_results[v]["cross_both_clauses_at_k"]["10"] or 0,
        dev_results[v]["single_recall_at_k"]["10"] or 0,
    ))
    holdout_results = {variant: evaluate_questions(holdout, by_contract, variant) for variant in variants}

    baseline = json.loads(BASELINE_REPORT.read_text(encoding="utf-8"))
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "protocol": {
            "questions": {"total": len(questions), "dev": len(dev), "holdout": len(holdout)},
            "scope": "gold contract only (same scope as the cross-clause benchmark)",
            "dense_retriever": "deployed hashed TF-IDF vector from pgvector (not a neural encoder)",
            "lexical_retriever": "in-process BM25 over heading + body",
            "rrf_k": K_RRF,
            "split_rule": "stable sort by question key; every 5th is held out",
            "selected_on": "dev: cross both-clause recall@10, then single recall@10",
        },
        "dev": dev_results,
        "holdout": holdout_results,
        "selected_variant": best,
        "current_reported": {
            "source": "ml/reports/rag_evaluation.json (measured on 2026-12-09)",
            "single_scoped_recall_at_1": baseline["single_clause_contract_scoped"]["retrieval_recall_at_1"],
            "single_scoped_recall_at_5": baseline["single_clause_contract_scoped"]["retrieval_recall_at_5"],
            "single_global_recall_at_5": baseline["single_clause_global"]["retrieval_recall_at_5"],
            "cross_scoped_both_clauses": baseline["cross_clause"]["scoped_both_clauses_retrieved"],
            "cross_scoped_at_least_one": baseline["cross_clause"]["scoped_at_least_one_retrieved"],
        },
        "default_pipeline_unchanged": True,
        "limitations": [
            "The dense side is the deployed hashed TF-IDF embedding, not a neural sentence encoder.",
            "The type filter uses the gold clause category; it is an upper bound, not a query-understanding result.",
            "Questions are automatically generated from headings and phrases, not lawyer-written.",
        ],
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

    lines = [
        "# Task 2.4 - retrieval ablations",
        "",
        f"Generated: {report['generated_at']}  ",
        "Command: `.venv/Scripts/python.exe scripts/evaluate_retrieval_ablations.py`  ",
        "Raw output: `results/task-2.4-retrieval/report.json`",
        "",
        f"Questions: {len(questions)} (dev {len(dev)}, held out {len(holdout)}). "
        "Retrieval is scoped to the gold contract.",
        "",
        "## Dev split",
        "",
        "| Variant | Single R@5 | Single R@10 | Both cross @5 | Both cross @10 | Median ms |",
        "|---|---|---|---|---|---|",
    ]
    for variant, result in dev_results.items():
        lines.append(
            f"| {variant} | {result['single_recall_at_k']['5']} | "
            f"{result['single_recall_at_k']['10']} | "
            f"{result['cross_both_clauses_at_k']['5']} | "
            f"{result['cross_both_clauses_at_k']['10']} | {result['median_latency_ms']} |")
    lines += ["", f"Selected on dev: **{best}**", "", "## Held-out split (scored once)", "",
              "| Variant | Single R@5 | Single R@10 | Both cross @5 | Both cross @10 | Median ms |",
              "|---|---|---|---|---|---|"]
    for variant, result in holdout_results.items():
        lines.append(
            f"| {variant} | {result['single_recall_at_k']['5']} | "
            f"{result['single_recall_at_k']['10']} | "
            f"{result['cross_both_clauses_at_k']['5']} | "
            f"{result['cross_both_clauses_at_k']['10']} | {result['median_latency_ms']} |")
    lines += ["", "## Current reported numbers (unchanged)",
              f"- Single, contract-scoped R@1/R@5: {report['current_reported']['single_scoped_recall_at_1']}"
              f" / {report['current_reported']['single_scoped_recall_at_5']}",
              f"- Cross, contract-scoped both clauses: {report['current_reported']['cross_scoped_both_clauses']}",
              "", "The default retrieval path was not changed. Any adoption is a separate decision."]
    (OUT / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({"best": best, "dev": dev_results[best], "holdout": holdout_results[best]}, indent=2))
    print(f"Saved -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
