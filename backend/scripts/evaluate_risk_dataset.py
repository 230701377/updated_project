"""Score the legal-risk engine on the independent risk set.

The dataset is ``ml/datasets/risk_eval/{dev,test}.jsonl``. Ground truth is a
draft annotation (see ``playbook.json``); it is not expert-validated, and the
report says so.

Metrics:
  * micro precision / recall / F1 over (example, finding type) pairs;
  * detection rate on risky examples and false-positive rate on safe examples;
  * per-topic breakdown;
  * severity agreement on correctly detected findings.

Usage (from backend/):
    .venv/Scripts/python.exe scripts/evaluate_risk_dataset.py --split dev
    .venv/Scripts/python.exe scripts/evaluate_risk_dataset.py --split test
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from app.services.ai.risk import detect_risks  # noqa: E402

DATA_DIR = BACKEND_ROOT / "ml" / "datasets" / "risk_eval"
REPORTS = BACKEND_ROOT / "ml" / "reports"
ALIGN = False

#: Second scoring protocol, reported separately from the strict one.
#:
#: The ML risk model emits its own label names. Some of them name the same
#: exposure as a playbook finding type. Recording the mapping makes that
#: agreement visible instead of counting it as both a miss and a false alarm.
#: It was written after the strict scores were seen, so it is reported as a
#: secondary view and the strict numbers stay the headline.
TYPE_ALIASES = {
    "auto_renewal_trap": "auto_renewal_short_notice",
    "unlimited_audit": "audit_rights_unlimited",
    "ip_assignment": "ip_assignment_employee",
    "excessive_damages": "liquidated_damages_excessive",
    "non_compete_restriction": "exclusivity_without_compensation",
}


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def run_row(row: dict) -> dict:
    clauses = [{
        "body": row["excerpt"],
        "heading": row["topic"].replace("_", " ").title(),
        "clause_number": "1",
        "page_number": 1,
        "category": None,
    }]
    findings = detect_risks(clauses)
    predicted = {f.finding_type: f.severity for f in findings}
    if ALIGN:
        aligned: dict[str, str] = {}
        for name, severity in predicted.items():
            mapped = TYPE_ALIASES.get(name, name)
            aligned.setdefault(mapped, severity)
        predicted_for_scoring = aligned
    else:
        predicted_for_scoring = predicted
    expected = set(row["expected_finding_types"])

    tp = sorted(predicted_for_scoring.keys() & expected)
    fp = sorted(predicted_for_scoring.keys() - expected)
    fn = sorted(expected - predicted_for_scoring.keys())
    severity_ok = None
    if tp:
        severity_ok = all(predicted_for_scoring[t] == row["expected_severity"] for t in tp)

    if row["risk_status"] == "risky":
        status_correct = bool(tp)
    else:
        status_correct = not predicted_for_scoring

    return {
        "id": row["id"],
        "topic": row["topic"],
        "risk_status": row["risk_status"],
        "expected_types": sorted(expected),
        "expected_severity": row["expected_severity"],
        "predicted_types": sorted(predicted.keys()),
        "scored_types": sorted(predicted_for_scoring.keys()),
        "predicted_severity": {k: v for k, v in predicted.items()},
        "tp": tp, "fp": fp, "fn": fn,
        "status_correct": status_correct,
        "severity_correct": severity_ok,
        "excerpt": row["excerpt"],
    }


def summarise(rows: list[dict]) -> dict:
    tp = sum(len(r["tp"]) for r in rows)
    fp = sum(len(r["fp"]) for r in rows)
    fn = sum(len(r["fn"]) for r in rows)
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0

    risky = [r for r in rows if r["risk_status"] == "risky"]
    safe = [r for r in rows if r["risk_status"] == "safe"]
    severity_rows = [r for r in rows if r["severity_correct"] is not None]

    topics: dict[str, dict] = {}
    for r in rows:
        bucket = topics.setdefault(r["topic"], {"rows": 0, "status_correct": 0,
                                                "tp": 0, "fp": 0, "fn": 0})
        bucket["rows"] += 1
        bucket["status_correct"] += int(r["status_correct"])
        bucket["tp"] += len(r["tp"])
        bucket["fp"] += len(r["fp"])
        bucket["fn"] += len(r["fn"])

    return {
        "rows": len(rows),
        "micro": {
            "tp": tp, "fp": fp, "fn": fn,
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
        },
        "detection_rate_on_risky": round(
            sum(1 for r in risky if r["tp"]) / len(risky), 4) if risky else None,
        "false_positive_rate_on_safe": round(
            sum(1 for r in safe if r["fp"]) / len(safe), 4) if safe else None,
        "status_accuracy": round(sum(r["status_correct"] for r in rows) / len(rows), 4),
        "severity_accuracy_on_detected": round(
            sum(1 for r in severity_rows if r["severity_correct"]) / len(severity_rows), 4
        ) if severity_rows else None,
        "counts": {"risky": len(risky), "safe": len(safe)},
        "per_topic": topics,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=("dev", "test"), required=True)
    parser.add_argument("--report", type=Path, default=None)
    parser.add_argument("--alias", action="store_true",
                        help="Score with the documented type alias map (secondary protocol).")
    args = parser.parse_args()
    global ALIGN
    ALIGN = args.alias

    rows = read_jsonl(DATA_DIR / f"{args.split}.jsonl")
    protocol_name = "alias_aligned" if ALIGN else "strict"
    results = [run_row(row) for row in rows]
    summary = summarise(results)

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "task": "Clause-level legal-risk evaluation against an explicit playbook.",
        "split": args.split,
        "protocol": protocol_name,
        "alias_map": TYPE_ALIASES if ALIGN else {},
        "dataset": str(DATA_DIR / f"{args.split}.jsonl"),
        "ground_truth": (
            "Draft annotation written for this evaluation and labelled with the playbook in "
            "risk_eval/playbook.json. NOT an expert annotation; requires independent legal review."
        ),
        "protocol": {
            "unit": "one clause excerpt per row",
            "positive": "the expected finding type appears in the engine output for that clause",
            "negative": "a safe row must produce no finding at all",
            "severity": "engine severity must equal the playbook severity for each detected type",
        },
        "summary": summary,
        "rows": results,
        "failures": [r for r in results if not r["status_correct"]][:40],
    }
    suffix = "_aligned" if ALIGN else ""
    path = args.report or (REPORTS / f"risk_evaluation_{args.split}{suffix}.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    m = summary["micro"]
    print(f"split={args.split} rows={summary['rows']} "
          f"risky={summary['counts']['risky']} safe={summary['counts']['safe']}")
    print(f"pair precision {m['precision']:.3f}  recall {m['recall']:.3f}  f1 {m['f1']:.3f} "
          f"(tp={m['tp']} fp={m['fp']} fn={m['fn']})")
    print(f"detection on risky {summary['detection_rate_on_risky']}  "
          f"false positive on safe {summary['false_positive_rate_on_safe']}  "
          f"status accuracy {summary['status_accuracy']}  "
          f"severity accuracy {summary['severity_accuracy_on_detected']}")
    for r in report["failures"][:15]:
        print(f"  FAIL {r['id']} {r['topic']}: expected {r['expected_types']} "
              f"got {r['predicted_types']} | {r['excerpt'][:90]}")
    print(f"Saved -> {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
