"""Directional check of the risk engine on real CUAD clauses.

**This is not an accuracy benchmark.**  CUAD annotates the *presence* of a
clause category; it does not say whether a clause is risky, how risky, or which
severity applies.  Any "risk accuracy" computed from CUAD would be invented, so
this script reports no precision, recall or accuracy at all.

What it does measure is whether the existing risk model reacts differently to
two clause families whose direction is not in dispute:

  * CUAD ``Uncapped Liability`` clauses - unlimited exposure.
  * CUAD ``Cap On Liability`` clauses - exposure explicitly limited.

If the model were blind to the distinction, both groups would be flagged at the
same rate and with the same predicted risk type.  A difference is evidence of
sensitivity, not proof of correctness, and the report says exactly that.

The risk model and its artifact are untouched by this experiment.

Usage (from backend/):
    .venv/Scripts/python scripts/evaluate_cuad_risk_consistency.py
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

from app.services.ai.ml_risk_engine import get_ml_risk_engine  # noqa: E402
from cuad_common import (  # noqa: E402
    DATASETS_DIR,
    REPORTS_DIR,
    load_contracts,
    resolve_cuad_dir,
)

REPORT_PATH = REPORTS_DIR / "cuad_risk_consistency.json"
GROUPS = {
    "uncapped_liability": "Uncapped Liability",
    "cap_on_liability": "Cap On Liability",
}
MIN_CHARS = 60


def read_jsonl(path: Path) -> list[dict]:
    rows = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cuad-dir", type=Path, default=None)
    parser.add_argument("--report", type=Path, default=REPORT_PATH)
    args = parser.parse_args()

    cuad_dir = resolve_cuad_dir(args.cuad_dir)
    split_of = {
        row["id"]: row["split"]
        for row in read_jsonl(DATASETS_DIR / "cuad_contracts.jsonl")
    }
    contracts = [
        c for c in load_contracts(cuad_dir) if split_of.get(c["id"]) == "test"
    ]

    engine = get_ml_risk_engine()
    if not engine.is_trained:
        print("Risk engine is not trained; cannot run the consistency check.")
        return 2
    print(f"Risk model      : {engine.model_version}")
    print(f"Test contracts  : {len(contracts)}")
    print("CUAD has no risk-severity labels: this is a directional check, not accuracy.\n")

    results: dict[str, dict] = {}
    for key, cuad_category in GROUPS.items():
        spans = [
            span["text"].strip()
            for contract in contracts
            for span in contract["spans"]
            if span["category"] == cuad_category and len(span["text"].strip()) >= MIN_CHARS
        ]
        flagged = 0
        predictions: Counter = Counter()
        severities: Counter = Counter()
        for span in spans:
            prediction = engine.predict_clause(span)
            if prediction is None:
                predictions["(not flagged)"] += 1
                continue
            flagged += 1
            predictions[prediction.finding_type] += 1
            severities[prediction.severity] += 1
        results[key] = {
            "cuad_category": cuad_category,
            "clauses": len(spans),
            "flagged_risky": flagged,
            "flag_rate": round(flagged / len(spans), 4) if spans else None,
            "predicted_finding_types": dict(predictions.most_common()),
            "predicted_severities": dict(severities.most_common()),
        }
        print(f"{key:<20} n={len(spans):<5} flagged {flagged:<4} "
              f"rate {results[key]['flag_rate']}  top {predictions.most_common(3)}")

    uncapped = results["uncapped_liability"]
    capped = results["cap_on_liability"]
    delta = (
        round((uncapped["flag_rate"] or 0.0) - (capped["flag_rate"] or 0.0), 4)
        if uncapped["flag_rate"] is not None and capped["flag_rate"] is not None
        else None
    )

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "disclaimer": (
            "CUAD provides clause-presence labels only. No risk severity, no "
            "per-clause risk label and no ground truth for the risk engine exist in "
            "the dataset, so no precision, recall or accuracy is computed here. This "
            "is a directional consistency check across two clause families."
        ),
        "risk_model": {
            "version": engine.model_version,
            "trained_at": engine.trained_at,
            "trained_on": "backend/ml/datasets/risk_clauses.jsonl",
        },
        "test_contracts": len(contracts),
        "groups": results,
        "flag_rate_difference_uncapped_minus_capped": delta,
        "interpretation": (
            "A positive difference means unlimited-liability clauses are flagged more "
            "often than explicitly capped ones. That is consistent with the model "
            "responding to the distinction, but it is not evidence of per-clause "
            "accuracy, which CUAD cannot supply."
        ),
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nFlag-rate difference (uncapped - capped): {delta}")
    print(f"Saved report -> {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
