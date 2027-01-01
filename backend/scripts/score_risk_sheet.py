"""Score the returned 120-row risk labelling sheets against the risk model.

Inputs: reviewer 1 sheet (``risk_labeling_120_reviewer1.csv``), reviewer 2 sheet
(optional), and ``model_output_hidden.csv``. Labels: safe, risky, unclear.
Blank rows and invalid labels are counted, never guessed.

Reported
--------
* reviewer agreement: completed rows, raw agreement, Cohen's kappa (bootstrap
  95% CI), disagreements by row;
* consensus set: rows where both reviewers gave the same safe/risky label.
  Disagreements and unclear rows are excluded and counted;
* risk model against the consensus set: confusion counts, accuracy, precision,
  recall and F1 for the risky class, each with a Wilson 95% CI for proportions
  and a bootstrap 95% CI for F1; also safe-class metrics and Cohen's kappa;
* if reviewer 2 is not supplied, reviewer 1 labels are used and the report says
  so clearly.

Self-test (dummy known answers):

    .venv/Scripts/python.exe scripts/score_risk_sheet.py --self-test

Real use:

    .venv/Scripts/python.exe scripts/score_risk_sheet.py \
      --reviewer1 ../results/task-r4-risk/risk_labeling_120_reviewer1.csv \
      --reviewer2 ../results/task-r4-risk/risk_labeling_120_reviewer2.csv \
      --model ../results/task-r4-risk/model_output_hidden.csv \
      --out ../results/task-r4-risk/score.json
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
from pathlib import Path

LABELS = ["safe", "risky", "unclear"]
BINARY = ["safe", "risky"]
SEED = 42
BOOTSTRAP = 2000


def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def wilson(successes: int, total: int, z: float = 1.96) -> list[float] | None:
    if total == 0:
        return None
    p = successes / total
    denom = 1.0 + z * z / total
    centre = (p + z * z / (2 * total)) / denom
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denom
    return [round(max(0.0, centre - margin), 4), round(min(1.0, centre + margin), 4)]


def cohen_kappa(a: list[str], b: list[str], labels: list[str]) -> float | None:
    n = len(a)
    if n == 0:
        return None
    observed = sum(1 for x, y in zip(a, b) if x == y) / n
    expected = sum((a.count(label) / n) * (b.count(label) / n) for label in labels)
    if expected >= 1.0:
        return 1.0
    return round((observed - expected) / (1.0 - expected), 4)


def binary_metrics(gold: list[str], pred: list[str]) -> dict:
    tp = sum(1 for g, p in zip(gold, pred) if g == "risky" and p == "risky")
    fp = sum(1 for g, p in zip(gold, pred) if g == "safe" and p == "risky")
    fn = sum(1 for g, p in zip(gold, pred) if g == "risky" and p == "safe")
    tn = sum(1 for g, p in zip(gold, pred) if g == "safe" and p == "safe")
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    accuracy = (tp + tn) / len(gold) if gold else 0.0
    return {
        "n": len(gold),
        "confusion": {"tp": tp, "fp": fp, "fn": fn, "tn": tn},
        "precision_risky": round(precision, 4),
        "precision_risky_wilson95": wilson(tp, tp + fp),
        "recall_risky": round(recall, 4),
        "recall_risky_wilson95": wilson(tp, tp + fn),
        "f1_risky": round(f1, 4),
        "accuracy": round(accuracy, 4),
        "accuracy_wilson95": wilson(tp + tn, len(gold)),
        "kappa": cohen_kappa(gold, pred, BINARY),
    }


def bootstrap_f1(gold: list[str], pred: list[str]) -> list[float] | None:
    n = len(gold)
    if n == 0:
        return None
    rng = random.Random(SEED)
    values = []
    for _ in range(BOOTSTRAP):
        idx = [rng.randrange(n) for _ in range(n)]
        g = [gold[i] for i in idx]
        p = [pred[i] for i in idx]
        tp = sum(1 for x, y in zip(g, p) if x == "risky" and y == "risky")
        fp = sum(1 for x, y in zip(g, p) if x == "safe" and y == "risky")
        fn = sum(1 for x, y in zip(g, p) if x == "risky" and y == "safe")
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        values.append(2 * precision * recall / (precision + recall) if precision + recall else 0.0)
    values.sort()
    return [round(values[int(0.025 * BOOTSTRAP)], 4), round(values[int(0.975 * BOOTSTRAP)], 4)]


def bootstrap_kappa(a: list[str], b: list[str], labels: list[str]) -> list[float] | None:
    n = len(a)
    if n == 0:
        return None
    rng = random.Random(SEED)
    values = []
    for _ in range(BOOTSTRAP):
        idx = [rng.randrange(n) for _ in range(n)]
        value = cohen_kappa([a[i] for i in idx], [b[i] for i in idx], labels)
        if value is not None:
            values.append(value)
    values.sort()
    return [round(values[int(0.025 * len(values))], 4),
            round(values[int(0.975 * len(values)) - 1], 4)]


def score_sheet(reviewer1: list[dict], reviewer2: list[dict] | None,
                model_rows: list[dict]) -> dict:
    model = {row["row_id"]: (row.get("model_label") or "").strip().lower()
             for row in model_rows}
    r2_map = {}
    if reviewer2 is not None:
        r2_map = {row["row_id"]: (row.get("label") or "").strip().lower()
                  for row in reviewer2}
    r1, r2, ids = [], [], []
    missing_r1, invalid_r1, missing_r2, invalid_r2 = [], [], [], []
    for row in reviewer1:
        rid = row["row_id"]
        first = (row.get("label") or "").strip().lower()
        if first not in LABELS:
            (missing_r1 if not first else invalid_r1).append(rid)
        if reviewer2 is not None:
            second = r2_map.get(rid, "")
            if second not in LABELS:
                (missing_r2 if not second else invalid_r2).append(rid)
        else:
            second = None
        r1.append(first)
        r2.append(second)
        ids.append(rid)

    paired = [(rid, a, b) for rid, a, b in zip(ids, r1, r2) if a in LABELS and b in LABELS]
    agreement = None
    if reviewer2 is not None:
        a_vals = [a for _, a, _ in paired]
        b_vals = [b for _, _, b in paired]
        disagreements = [rid for rid, a, b in paired if a != b]
        agreement = {
            "completed_rows": len(paired),
            "raw_agreement": round(sum(1 for a, b in zip(a_vals, b_vals) if a == b) / len(paired), 4)
            if paired else None,
            "cohen_kappa_3_labels": cohen_kappa(a_vals, b_vals, LABELS),
            "cohen_kappa_3_labels_bootstrap95": bootstrap_kappa(a_vals, b_vals, LABELS),
            "disagreement_count": len(disagreements),
            "disagreement_rows": disagreements,
            "cohen_kappa_2_binary_on_agreed": None,
        }

    # Consensus rows: both agree on safe/risky; one-reviewer mode uses reviewer 1.
    gold, pred, used_ids, excluded = [], [], [], {"disagreement": [], "unclear": [], "missing": []}
    for rid, a, b in zip(ids, r1, r2):
        if a not in LABELS:
            excluded["missing"].append(rid)
            continue
        if reviewer2 is not None:
            if b not in LABELS:
                excluded["missing"].append(rid)
                continue
            if a != b:
                excluded["disagreement"].append(rid)
                continue
            label = a
        else:
            label = a
        if label == "unclear":
            excluded["unclear"].append(rid)
            continue
        predicted = model.get(rid, "")
        if predicted not in BINARY:
            excluded["missing"].append(rid)
            continue
        gold.append(label)
        pred.append(predicted)
        used_ids.append(rid)

    metrics = binary_metrics(gold, pred) if gold else None
    if metrics is not None:
        metrics["f1_risky_bootstrap95"] = bootstrap_f1(gold, pred)
        metrics["kappa_bootstrap95"] = bootstrap_kappa(gold, pred, BINARY)

    return {
        "mode": "two_reviewers" if reviewer2 is not None else "single_reviewer_only",
        "rows_in_sheet": len(ids),
        "missing_reviewer1": missing_r1,
        "invalid_reviewer1": invalid_r1,
        "missing_reviewer2": missing_r2,
        "invalid_reviewer2": invalid_r2,
        "reviewer_agreement": agreement,
        "excluded": excluded,
        "consensus_rows_used": len(used_ids),
        "model_vs_consensus": metrics,
        "note": (
            "Ground truth is the reviewer consensus. Disagreements, unclear rows and missing "
            "labels are excluded from the model metrics and listed above. Model output was "
            "never shown to the reviewers."
        ),
    }


def self_test() -> int:
    reviewer1 = [
        {"row_id": "R1", "label": "safe"}, {"row_id": "R2", "label": "risky"},
        {"row_id": "R3", "label": "risky"}, {"row_id": "R4", "label": "safe"},
        {"row_id": "R5", "label": "unclear"}, {"row_id": "R6", "label": "safe"},
    ]
    reviewer2 = [
        {"row_id": "R1", "label": "safe"}, {"row_id": "R2", "label": "risky"},
        {"row_id": "R3", "label": "safe"}, {"row_id": "R4", "label": "safe"},
        {"row_id": "R5", "label": "unclear"}, {"row_id": "R6", "label": ""},
    ]
    model = [
        {"row_id": "R1", "model_label": "safe"}, {"row_id": "R2", "model_label": "risky"},
        {"row_id": "R3", "model_label": "risky"}, {"row_id": "R4", "model_label": "risky"},
        {"row_id": "R5", "model_label": "safe"}, {"row_id": "R6", "model_label": "safe"},
    ]
    result = score_sheet(reviewer1, reviewer2, model)
    # Consensus safe/risky rows are R1, R2, R4 (R3 disagrees, R5 unclear, R6 missing).
    assert result["consensus_rows_used"] == 3, result
    m = result["model_vs_consensus"]
    assert m["confusion"] == {"tp": 1, "fp": 1, "fn": 0, "tn": 1}, m
    assert m["precision_risky"] == 0.5
    assert m["recall_risky"] == 1.0
    assert result["reviewer_agreement"]["disagreement_rows"] == ["R3"]
    assert result["reviewer_agreement"]["cohen_kappa_3_labels"] is not None
    single = score_sheet(reviewer1, None, model)
    assert single["mode"] == "single_reviewer_only"
    assert single["consensus_rows_used"] == 5  # all but unclear R5
    print(json.dumps(result, indent=2))
    print("self-test passed")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reviewer1", type=Path)
    parser.add_argument("--reviewer2", type=Path)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    if not args.reviewer1 or not args.model:
        raise SystemExit("--reviewer1 and --model are required")
    result = score_sheet(
        read_csv(args.reviewer1),
        read_csv(args.reviewer2) if args.reviewer2 else None,
        read_csv(args.model),
    )
    text_value = json.dumps(result, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text_value, encoding="utf-8")
    print(text_value)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
