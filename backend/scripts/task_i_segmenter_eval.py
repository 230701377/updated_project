"""Task I-2: evaluate SEGMENTER=heading (default) vs SEGMENTER=fine on CUAD.

Same test contracts (74 held-out contracts with clause units), the same gold
span set as the paper protocol (11 benchmark labels: 832 spans) and the same
matching rule as Task I-1: a gold span is found when its exact normalised text
appears inside one produced clause body. Spans mapped to renewal, auto_renewal
or pricing are excluded, as in evaluate_cuad_clauses.py.

Reported per segmenter:
  * extraction recall;
  * clauses per contract and clause length distribution;
  * document-level presence (precision, recall, F1) for the served clause model
    and the svm_calibrated candidate;
  * time per contract (extraction + served classification);
  * risk findings count and page-citation check.

Output: results/task-i-segmentation/segmenter_eval.json

Usage (from backend/):
    .venv/Scripts/python.exe scripts/task_i_segmenter_eval.py \
        --out ../results/task-i-segmentation/segmenter_eval.json
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))
sys.path.insert(0, str(BACKEND_ROOT / "scripts"))

from app.services.ai.clauses import extract_clauses  # noqa: E402
from app.services.ai.ml_clause_classifier import MLClauseClassifier  # noqa: E402
from app.services.ai.risk import detect_risks  # noqa: E402
from cuad_common import (  # noqa: E402
    CUAD_TO_CLM,
    DATASETS_DIR,
    MIN_CLAUSE_CHARS,
    document_labels,
    load_contracts,
    normalize_text,
    resolve_cuad_dir,
)

BENCHMARK_LABELS = [
    "assignment", "audit_rights", "exclusivity", "governing_law", "insurance",
    "intellectual_property", "limitation_of_liability", "non_compete",
    "non_solicitation", "other", "termination", "warranty",
]


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.open(encoding="utf-8") if line.strip()]


def pct(values, q):
    if not values:
        return None
    s = sorted(values)
    if len(s) == 1:
        return s[0]
    k = (len(s) - 1) * q
    lo = int(k)
    hi = min(lo + 1, len(s) - 1)
    return round(s[lo] + (s[hi] - s[lo]) * (k - lo), 2)


def doc_metrics(stats: Counter) -> dict:
    tp, fp, fn = stats["tp"], stats["fp"], stats["fn"]
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    return {
        "tp": tp, "fp": fp, "fn": fn, "tn": stats["tn"],
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(2 * precision * recall / (precision + recall), 4) if precision + recall else 0.0,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(BACKEND_ROOT.parent / "results" / "task-i-segmentation" / "segmenter_eval.json"))
    args = ap.parse_args()
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    contracts = {c["id"]: c for c in load_contracts(resolve_cuad_dir(None))}
    test_rows = [r for r in read_jsonl(DATASETS_DIR / "cuad_clauses.jsonl") if r["split"] == "test"]
    contract_ids = sorted({r["contract_id"] for r in test_rows})
    served = MLClauseClassifier(model_choice="served")
    svm = MLClauseClassifier(model_choice="svm_calibrated")
    results = {}
    for mode in ("heading", "fine"):
        os.environ["SEGMENTER"] = mode
        hits = total_spans = 0
        clause_counts, clause_chars = [], []
        stats = {"served": Counter(), "svm_calibrated": Counter()}
        times: list[float] = []
        findings_total = 0
        findings_with_page = 0
        findings_citation_ok = 0
        findings_by_type: Counter = Counter()
        for cid in contract_ids:
            contract = contracts[cid]
            t0 = time.perf_counter()
            clauses = extract_clauses([(1, contract["text"])])
            bodies = [c["body"] for c in clauses]
            served_pred = served.predict_batch(bodies) if bodies else []
            elapsed = time.perf_counter() - t0
            times.append(elapsed)
            clause_counts.append(len(clauses))
            clause_chars.extend(len(b) for b in bodies)
            joined = "\n".join(normalize_text(b) for b in bodies)
            for span in contract["spans"]:
                cat = CUAD_TO_CLM.get(span["category"])
                if (cat is None or cat == "other" or cat not in BENCHMARK_LABELS
                        or len(span["text"].strip()) < MIN_CLAUSE_CHARS):
                    continue
                total_spans += 1
                if normalize_text(span["text"]) in joined:
                    hits += 1
            gold = {label for label in document_labels(contract) if label in BENCHMARK_LABELS}
            present = {
                "served": {p[0] for p in served_pred if p is not None},
                "svm_calibrated": set(),
            }
            if bodies:
                svm_pred = svm.predict_batch(bodies)
                present["svm_calibrated"] = {p[0] for p in svm_pred if p is not None}
            for label in BENCHMARK_LABELS:
                if label == "other":
                    continue
                in_gold = label in gold
                for name in ("served", "svm_calibrated"):
                    s = stats[name]
                    if in_gold and label in present[name]:
                        s["tp"] += 1
                    elif in_gold:
                        s["fn"] += 1
                    elif label in present[name]:
                        s["fp"] += 1
                    else:
                        s["tn"] += 1
            # Risk findings on the same extracted clauses (+ parent page).
            clause_dicts = []
            for i, c in enumerate(clauses):
                pred = served_pred[i] if i < len(served_pred) else None
                clause_dicts.append({
                    "clause_number": c.get("clause_number"),
                    "heading": c.get("heading"),
                    "body": c["body"],
                    "page_number": c.get("page_number"),
                    "category": pred[0] if pred else "other",
                })
            findings = detect_risks(clause_dicts)
            findings_total += len(findings)
            for f in findings:
                findings_by_type[f.finding_type] += 1
                if f.source_page is None or not f.source_excerpt:
                    continue
                findings_with_page += 1
                snippet = f.source_excerpt[:60]
                if any(snippet in cd["body"] and cd["page_number"] == f.source_page for cd in clause_dicts):
                    findings_citation_ok += 1
        results[mode] = {
            "segmenter": mode,
            "contracts": len(contract_ids),
            "gold_spans_considered": total_spans,
            "gold_spans_found": hits,
            "extraction_recall": round(hits / total_spans, 4) if total_spans else None,
            "clauses_total": len(clause_chars),
            "clauses_per_contract": {
                "median": statistics.median(clause_counts) if clause_counts else 0,
                "mean": round(sum(clause_counts) / len(clause_counts), 2) if clause_counts else 0,
                "min": min(clause_counts) if clause_counts else 0,
                "max": max(clause_counts) if clause_counts else 0,
            },
            "clause_size_chars": {
                "median": pct(clause_chars, 0.5),
                "p90": pct(clause_chars, 0.9),
                "max": max(clause_chars) if clause_chars else 0,
                "share_over_1000": round(sum(1 for x in clause_chars if x > 1000) / len(clause_chars), 4) if clause_chars else None,
                "share_over_2000": round(sum(1 for x in clause_chars if x > 2000) / len(clause_chars), 4) if clause_chars else None,
            },
            "document_level": {
                "served": doc_metrics(stats["served"]),
                "svm_calibrated": doc_metrics(stats["svm_calibrated"]),
            },
            "seconds_per_contract_extract_plus_served_classify": {
                "median": round(statistics.median(times), 4) if times else None,
                "p90": pct(times, 0.9),
                "total": round(sum(times), 2),
            },
            "risk_findings": {
                "total": findings_total,
                "median_per_contract": statistics.median(
                    [findings_total / len(contract_ids)]) if contract_ids else 0,
                "by_type": dict(findings_by_type.most_common()),
                "with_source_page_and_excerpt": findings_with_page,
                "page_citation_matches_clause_text": findings_citation_ok,
                "page_citation_ok_share": round(findings_citation_ok / findings_with_page, 4) if findings_with_page else None,
                "note": "citation check: the finding's source_excerpt head appears in a produced clause body on the same source_page",
            },
        }
    os.environ.pop("SEGMENTER", None)
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "task": "Task I-2 segmentation evaluation",
        "matching_rule": "gold span exact normalised text appears inside one produced clause body",
        "test_contracts_with_clause_units": len(contract_ids),
        "segmenters": results,
    }
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps({
        m: {
            "clauses": v["clauses_total"],
            "median_clauses": v["clauses_per_contract"]["median"],
            "median_chars": v["clause_size_chars"]["median"],
            "max_chars": v["clause_size_chars"]["max"],
            "recall_extraction": v["extraction_recall"],
            "served": v["document_level"]["served"],
            "svm": v["document_level"]["svm_calibrated"],
            "sec_per_contract": v["seconds_per_contract_extract_plus_served_classify"],
            "findings": v["risk_findings"]["total"],
            "citation_ok": v["risk_findings"]["page_citation_ok_share"],
        }
        for m, v in results.items()
    }, indent=1))
    print("wrote", out_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
