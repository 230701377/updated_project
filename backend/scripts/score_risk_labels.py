"""Score returned risk annotations against the playbook labels and the model.

Input CSV columns: ``id``, ``reviewer_1_label``, ``reviewer_2_label`` (optional),
``notes`` (optional). The model's label comes from ``model_findings.csv`` in the
same folder, keyed by id.

Reported:
  * per-class precision, recall, F1 against reviewer 1 (and the consensus set);
  * Cohen's kappa between reviewer 1 and reviewer 2;
  * the model's per-class precision/recall/F1 against the consensus label;
  * counts of missing and invalid labels.

Run:
    .venv/Scripts/python.exe scripts/score_risk_labels.py --labels path.csv \
        --model path.csv --out report.json
Self-test (tiny dummy file with known answers):
    .venv/Scripts/python.exe scripts/score_risk_labels.py --self-test
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

LABELS = ["critical", "high", "medium", "low", "none"]


def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def cohen_kappa(a: list[str], b: list[str], labels: list[str]) -> float:
    n = len(a)
    if n == 0:
        return 0.0
    observed = sum(1 for x, y in zip(a, b) if x == y) / n
    expected = 0.0
    for label in labels:
        expected += (a.count(label) / n) * (b.count(label) / n)
    if expected >= 1.0:
        return 1.0
    return (observed - expected) / (1.0 - expected)


def per_class(gold: list[str], pred: list[str], labels: list[str]) -> dict:
    out = {}
    for label in labels:
        tp = sum(1 for g, p in zip(gold, pred) if g == label and p == label)
        fp = sum(1 for g, p in zip(gold, pred) if g != label and p == label)
        fn = sum(1 for g, p in zip(gold, pred) if g == label and p != label)
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        out[label] = {"support": sum(1 for g in gold if g == label),
                      "tp": tp, "fp": fp, "fn": fn,
                      "precision": round(precision, 4),
                      "recall": round(recall, 4),
                      "f1": round(f1, 4)}
    return out


def score(labels_rows: list[dict], model_rows: dict[str, str]) -> dict:
    r1, r2, model, ids = [], [], [], []
    missing, invalid = [], []
    for row in labels_rows:
        first = (row.get("reviewer_1_label") or "").strip().lower()
        second = (row.get("reviewer_2_label") or "").strip().lower()
        if first not in LABELS:
            (missing if not first else invalid).append(row.get("id"))
            continue
        ids.append(row["id"])
        r1.append(first)
        r2.append(second if second in LABELS else None)
        model.append(model_rows.get(row["id"], ""))
    paired = [(a, b, m) for a, b, m in zip(r1, r2, model) if b is not None]
    consensus = []
    for a, b, m in zip(r1, r2, model):
        consensus.append(a if b is None or a == b else None)
    consensus_pairs = [(c, m) for c, m in zip(consensus, model) if c and m in LABELS]
    report = {
        "rows": len(labels_rows),
        "scored": len(ids),
        "missing_reviewer_1": missing,
        "invalid_reviewer_1": invalid,
        "reviewer_2_paired": len(paired),
        "reviewer_disagreements": sum(1 for a, b in zip(r1, r2) if b and a != b),
        "cohen_kappa_reviewer_1_vs_2": (
            round(cohen_kappa([a for a, b, _ in paired], [b for a, b, _ in paired], LABELS), 4)
            if paired else None),
        "model_vs_reviewer_1": per_class(r1, model, LABELS),
        "model_vs_consensus": (
            {"rows": len(consensus_pairs),
             "per_class": per_class([c for c, _ in consensus_pairs],
                                    [m for _, m in consensus_pairs], LABELS),
             "accuracy": round(sum(1 for c, m in consensus_pairs if c == m)
                               / len(consensus_pairs), 4)}
            if consensus_pairs else None),
        "note": ("Labels are a draft playbook set until two independent reviewers "
                 "return them. Kappa is reported only on the paired rows."),
    }
    return report


def self_test() -> int:
    labels = [
        {"id": "a", "reviewer_1_label": "critical", "reviewer_2_label": "critical"},
        {"id": "b", "reviewer_1_label": "high", "reviewer_2_label": "high"},
        {"id": "c", "reviewer_1_label": "none", "reviewer_2_label": "low"},
        {"id": "d", "reviewer_1_label": "medium", "reviewer_2_label": "medium"},
    ]
    model = {"a": "critical", "b": "none", "c": "none", "d": "medium"}
    result = score(labels, model)
    assert result["scored"] == 4
    # Row c has no consensus (the reviewers disagree), so 2 of 3 are correct.
    assert round(result["model_vs_consensus"]["accuracy"], 4) == 0.6667, result
    assert result["reviewer_disagreements"] == 1
    assert result["model_vs_reviewer_1"]["critical"]["f1"] == 1.0
    print(json.dumps(result, indent=2))
    print("self-test passed")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    if not args.labels:
        raise SystemExit("--labels is required")
    model_rows = {}
    if args.model and args.model.exists():
        model_rows = {row["id"]: (row.get("model_label") or "").strip().lower()
                      for row in read_csv(args.model)}
    report = score(read_csv(args.labels), model_rows)
    text = json.dumps(report, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
