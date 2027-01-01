"""Task I: compare SEGMENTER=heading (default) and SEGMENTER=fine on the 60 real contracts.

Reads the raw files listed in results/task-h-real/manifest.csv, parses each one
once, then runs the extraction, the served clause classifier and the heuristic
risk detector under both segmenters.  The database is not touched.

Reported per segmenter: clauses, clause size, needs_review share, findings,
time per contract, and how many clauses a reviewer must read before the first
high-risk finding.

Usage (from backend/):
    .venv/Scripts/python.exe scripts/task_i_real_segmenter_eval.py \
        --manifest ../results/task-h-real/manifest.csv \
        --out ../results/task-i-segmentation/real_segmenter_eval.json
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import statistics
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_ROOT.parent
sys.path.insert(0, str(BACKEND_ROOT))

from app.services.ai.clauses import classify_clauses_detailed_batch, extract_clauses  # noqa: E402
from app.services.ai.metrics import clause_risk_relevance, priority_order, review_reason  # noqa: E402
from app.services.ai.risk import detect_risks  # noqa: E402
from app.services.parser import parse_document  # noqa: E402


def score_rows(pages, label: str) -> dict:
    started = time.perf_counter()
    clauses = extract_clauses(pages)
    details = classify_clauses_detailed_batch(clauses)
    for clause, detail in zip(clauses, details):
        clause.update(
            category=detail["category"],
            confidence=detail["confidence"],
            classification_source=detail["source"],
            needs_review=bool(detail["needs_review"]),
        )
    findings = detect_risks(clauses)
    elapsed = time.perf_counter() - started
    for index, clause in enumerate(clauses):
        clause["id"] = str(index)

    bodies = [c["body"] for c in clauses]
    sizes = [len(b) for b in bodies]
    flagged = [c for c in clauses if c["needs_review"]]
    high = {"critical", "high"}
    keys_by_clause: dict[str, set] = {}
    for finding in findings:
        if finding.source_page is None or not finding.policy_key:
            continue
        for clause in clauses:
            if clause.get("page_number") == finding.source_page:
                keys_by_clause.setdefault(clause["id"], set()).add(finding.policy_key)
                break
    for clause in clauses:
        clause["review_reason"] = review_reason(clause)
        clause["review_priority"] = clause_risk_relevance(clause, keys_by_clause.get(clause["id"], set()))

    ordered = priority_order([c for c in clauses if c["needs_review"]], keys_by_clause)
    read_before_high = None
    read = 0
    for clause in ordered:
        read += 1
        if any(
            finding.severity in high
            and (finding.source_page == clause.get("page_number"))
            for finding in findings
        ):
            read_before_high = read
            break

    return {
        "segmenter": label,
        "clauses": len(clauses),
        "clause_size_chars": {
            "median": statistics.median(sizes) if sizes else 0,
            "p90": sorted(sizes)[int(0.9 * (len(sizes) - 1))] if sizes else 0,
            "max": max(sizes) if sizes else 0,
        },
        "needs_review": len(flagged),
        "needs_review_share": round(len(flagged) / len(clauses), 4) if clauses else None,
        "findings": len(findings),
        "seconds": round(elapsed, 3),
        "clauses_read_before_first_high_risk": read_before_high,
        "review_reason_counts": dict(Counter(c["review_reason"] for c in flagged).most_common(8)),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    rows = list(csv.DictReader(Path(args.manifest).open(encoding="utf-8")))
    results = {"heading": [], "fine": []}
    previous = os.environ.get("SEGMENTER")

    try:
        for row in rows:
            path = PROJECT_ROOT / row["local_path"]
            if not path.exists():
                continue
            _text, _pages, page_text, _mime = parse_document(path.name, path.read_bytes())
            if not page_text:
                continue
            for label in ("heading", "fine"):
                os.environ["SEGMENTER"] = label
                results[label].append(score_rows(page_text, label))
    finally:
        if previous is None:
            os.environ.pop("SEGMENTER", None)
        else:
            os.environ["SEGMENTER"] = previous

    summary = {}
    for label, per_contract in results.items():
        clauses = sum(r["clauses"] for r in per_contract)
        findings = sum(r["findings"] for r in per_contract)
        review = sum(r["needs_review"] for r in per_contract)
        times = [r["seconds"] for r in per_contract]
        reads = [r["clauses_read_before_first_high_risk"] for r in per_contract
                 if r["clauses_read_before_first_high_risk"]]
        sizes = []
        for r in per_contract:
            sizes.extend([r["clause_size_chars"]["median"]] * 1)
        summary[label] = {
            "contracts": len(per_contract),
            "clauses": clauses,
            "findings": findings,
            "needs_review": review,
            "needs_review_share": round(review / clauses, 4) if clauses else None,
            "clause_size_median_of_medians": statistics.median(sizes) if sizes else None,
            "seconds_median": round(statistics.median(times), 3) if times else None,
            "seconds_total": round(sum(times), 2),
            "contracts_with_high_risk": len(reads),
            "clauses_read_before_first_high_risk_sum": sum(reads),
        }

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "task": "Task I-2b real-contract segmenter comparison, read-only",
        "source": "results/task-h-real/manifest.csv (60 contracts)",
        "summary": summary,
        "per_contract": results,
        "note": (
            "Heuristic risk path only (the LLM signal is off). The fine segmenter "
            "reads SEGMENTER=fine; heading is the served default. No database write."
        ),
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    print("wrote", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
