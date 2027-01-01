"""Measure clause-classification and document-processing latency.

The paper lists latency and throughput as "not measured".  This script
measures the three classifiers that exist in the codebase on real CUAD
contracts, so the paper can report numbers instead of a disclaimer.

What is timed (wall clock, single process, no GPU, no network):

  * ``rules``      - regex signal for one clause
  * ``prototype``  - hashed TF-IDF encoding + 40 cosine similarities
  * ``fused``      - both signals combined (Eq. 1)
  * ``ml``         - vectorizer transform + logistic-regression predict_proba
  * ``ml_batch32`` - the same model on a batch of 32 clauses
  * ``document``   - extract_clauses + classify every clause + list building,
                     i.e. the per-contract path a request actually takes

Reported as mean / p50 / p90 / p95 / p99 milliseconds plus throughput.

Usage (from backend/):
    .venv/Scripts/python scripts/benchmark_cuad_latency.py --reps 5
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

import joblib  # noqa: E402

from app.services.ai.clause_rules import rule_scores  # noqa: E402
from app.services.ai.clauses import (  # noqa: E402
    classify_clause_hybrid,
    classify_clause_prototype,
    extract_clauses,
    prototype_scores,
)
from cuad_common import (  # noqa: E402
    DATASETS_DIR,
    MODELS_DIR,
    REPORTS_DIR,
    load_contracts,
    resolve_cuad_dir,
)

DATASET_PATH = DATASETS_DIR / "cuad_clauses.jsonl"
CONTRACTS_PATH = DATASETS_DIR / "cuad_contracts.jsonl"
MODEL_PATH = MODELS_DIR / "cuad_clause_model.joblib"
REPORT_PATH = REPORTS_DIR / "cuad_latency.json"

#: Clause texts are capped so one 150 kB clause cannot dominate the per-clause
#: numbers; the document benchmark still uses the full contract text.
MAX_CLAUSE_CHARS = 4000


def read_jsonl(path: Path) -> list[dict]:
    rows = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def percentiles(samples_ms: list[float]) -> dict:
    ordered = sorted(samples_ms)
    def at(q: float) -> float:
        if not ordered:
            return 0.0
        index = min(len(ordered) - 1, max(0, int(round(q * (len(ordered) - 1)))))
        return round(ordered[index], 3)

    return {
        "n": len(ordered),
        "mean_ms": round(statistics.fmean(ordered), 3) if ordered else 0.0,
        "p50_ms": at(0.50),
        "p90_ms": at(0.90),
        "p95_ms": at(0.95),
        "p99_ms": at(0.99),
        "max_ms": round(ordered[-1], 3) if ordered else 0.0,
        "throughput_per_s": round(1000.0 / statistics.fmean(ordered), 1) if ordered else 0.0,
    }


def timed(callable_, reps: int) -> list[float]:
    samples = []
    for _ in range(reps):
        start = time.perf_counter()
        callable_()
        samples.append((time.perf_counter() - start) * 1000.0)
    return samples


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--reps", type=int, default=5)
    parser.add_argument("--contracts", type=int, default=25)
    args = parser.parse_args()

    import numpy as np

    test_clauses = [
        row for row in read_jsonl(DATASET_PATH)
        if row["split"] == "test" and len(row["text"]) <= MAX_CLAUSE_CHARS
    ]
    test_ids = [
        row["id"] for row in read_jsonl(CONTRACTS_PATH) if row.get("split") == "test"
    ][: args.contracts]
    contract_text = {c["id"]: c["text"] for c in load_contracts(resolve_cuad_dir())}
    test_contracts = [(cid, contract_text[cid]) for cid in test_ids if cid in contract_text]
    print(f"clauses={len(test_clauses)} contracts={len(test_contracts)} reps={args.reps}")

    artifact = joblib.load(MODEL_PATH)
    vectorizer = artifact["vectorizer"]
    model = artifact["model"]
    threshold = float(artifact.get("threshold", 0.5))
    classes = [str(c) for c in model.classes_]

    texts = [row["text"] for row in test_clauses]
    batch = texts[:32]

    def ml_single() -> None:
        for text in texts:
            probs = model.predict_proba(vectorizer.transform([text]))[0]
            best = int(probs.argmax())
            if classes[best] != "other" and float(probs[best]) >= threshold:
                pass

    def ml_batch32() -> None:
        model.predict_proba(vectorizer.transform(batch))

    # Warm-up so first-call import/allowlist costs do not pollute the numbers.
    classify_clause_prototype(texts[0])
    rule_scores(texts[0])
    classify_clause_hybrid(texts[0])
    ml_batch32()

    rep_rules, rep_proto, rep_fused, rep_ml, rep_batch = [], [], [], [], []
    for _ in range(args.reps):
        rep_rules.append(timed(lambda: [rule_scores(t) for t in texts], 1)[0])
        rep_proto.append(timed(lambda: [classify_clause_prototype(t) for t in texts], 1)[0])
        rep_fused.append(timed(lambda: [classify_clause_hybrid(t) for t in texts], 1)[0])
        rep_ml.append(timed(ml_single, 1)[0])
        rep_batch.append(timed(ml_batch32, 1)[0])

    def per_clause(total_ms: float) -> float:
        return total_ms / max(1, len(texts))

    doc_times = []
    clauses_seen = 0
    clauses_per_doc = []
    for _contract_id, text in test_contracts:
        if not text:
            continue
        pages = [(1, text)]

        def run_document() -> None:
            clauses = extract_clauses(pages)
            for clause in clauses:
                classify_clause_hybrid(clause["body"])

        doc_times.append(timed(run_document, 1)[0])
        n_clauses = len(extract_clauses(pages))
        clauses_seen += n_clauses
        clauses_per_doc.append(n_clauses)

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "environment": {
            "python": sys.version.split()[0],
            "platform": sys.platform,
            "note": "Single process, CPU only, local hashed TF-IDF; no network calls.",
        },
        "corpus": {
            "clauses": len(texts),
            "max_clause_chars": MAX_CLAUSE_CHARS,
            "documents": len(doc_times),
            "median_clauses_per_document": statistics.median(clauses_per_doc) if clauses_per_doc else None,
            "median_document_chars": (
                int(statistics.median([len(t) for _i, t in test_contracts])) if test_contracts else None
            ),
        },
        "per_clause_ms": {
            "rules": percentiles([per_clause(x) for x in rep_rules]),
            "prototype": percentiles([per_clause(x) for x in rep_proto]),
            "fused": percentiles([per_clause(x) for x in rep_fused]),
            "ml": percentiles([per_clause(x) for x in rep_ml]),
        },
        "batch": {
            "ml_batch_32_total_ms": percentiles(rep_batch),
            "ml_batch_32_per_clause_ms": percentiles([x / 32 for x in rep_batch]),
        },
        "document_ms": percentiles(doc_times),
        "document_clauses_extracted": clauses_seen,
        "notes": [
            "A document pass is extract_clauses + fused classification of every clause; it is the path a contract upload takes before risk scoring.",
            "Percentiles are computed over per-clause totals (all clauses in one repetition) divided by clause count, so they describe steady-state throughput rather than individual outliers.",
        ],
    }
    REPORT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report["per_clause_ms"], indent=2))
    print(json.dumps(report["document_ms"], indent=2))
    print(f"wrote {REPORT_PATH}")


if __name__ == "__main__":
    main()
