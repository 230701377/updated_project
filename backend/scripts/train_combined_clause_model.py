"""Train the CUAD-backed clause classifier.

This is the "improved" side of the comparison: a supervised clause classifier
trained on CUAD gold spans, evaluated on a contract-level holdout that the
existing prototype classifier cannot have seen (the prototypes are hand-written
sentences, not CUAD text).

Pipeline:
  1. Load ``ml/datasets/cuad_clauses.jsonl`` (built by prepare_cuad_dataset.py).
  2. Fit the vectorizer on the training contracts only.
  3. Compare candidate classifiers on the dev split (macro-F1) and pick one.
  4. Refit on train+dev, then measure the untouched test split.
  5. Save a versioned artifact plus a JSON report.

No paid APIs, no downloads: scikit-learn TF-IDF + linear models only.

Usage (from backend/):
    .venv/Scripts/python scripts/train_cuad_clause_model.py
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

import numpy as np  # noqa: E402
from sklearn.linear_model import LogisticRegression  # noqa: E402
from sklearn.metrics import accuracy_score, classification_report, confusion_matrix, f1_score  # noqa: E402
from sklearn.naive_bayes import ComplementNB  # noqa: E402

from app.services.ai.ml_contract_type import build_contract_vectorizer  # noqa: E402

MODEL_VERSION = "combined-clause-clf-v2"
DATASETS_DIR = BACKEND_ROOT / "ml" / "datasets"
MODELS_DIR = BACKEND_ROOT / "ml" / "models"
REPORTS_DIR = BACKEND_ROOT / "ml" / "reports"
EVAL_PATH = REPORTS_DIR / "combined_clause_evaluation.json"

DATASET_PATH = DATASETS_DIR / "combined_clauses.jsonl"
META_PATH = DATASETS_DIR / "cuad_meta.json"
MODEL_PATH = MODELS_DIR / "cuad_clause_model.joblib"
REPORT_PATH = REPORTS_DIR / "combined_clause_model_report.json"

CANDIDATES = {
    "logreg_c4_balanced": lambda: LogisticRegression(
        max_iter=4000, C=4.0, class_weight="balanced"
    ),
    "logreg_c1_balanced": lambda: LogisticRegression(
        max_iter=4000, C=1.0, class_weight="balanced"
    ),
    "complement_nb": lambda: ComplementNB(alpha=0.3),
}


def read_jsonl(path: Path) -> list[dict]:
    rows = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def evaluate(model, matrix, labels: list[str]) -> dict:
    predictions = model.predict(matrix)
    per_class = classification_report(
        labels, predictions, output_dict=True, zero_division=0
    )
    label_list = sorted(set(labels))
    cm = confusion_matrix(labels, predictions, labels=label_list)
    return {
        "samples": len(labels),
        "accuracy": round(float(accuracy_score(labels, predictions)), 4),
        "macro_f1": round(float(f1_score(labels, predictions, average="macro", zero_division=0)), 4),
        "weighted_f1": round(float(f1_score(labels, predictions, average="weighted", zero_division=0)), 4),
        "precision_macro": round(float(f1_score(labels, predictions, average="macro", zero_division=0)), 4),
        "per_class": {
            label: {
                key: (round(float(value), 4) if isinstance(value, (int, float)) else value)
                for key, value in scores.items()
            }
            for label, scores in per_class.items()
            if label in set(labels) | {"macro avg", "weighted avg"}
        },
        "confusion_matrix": cm.tolist(),
        "confusion_labels": label_list,
    }


def suggest_threshold(probs: np.ndarray, true_labels: list[str], classes, target: float = 0.90) -> dict:
    """Lowest confidence floor whose accepted predictions reach ``target``."""
    confidence = probs.max(axis=1)
    predicted = np.array([classes[i] for i in probs.argmax(axis=1)])
    actual = np.array(true_labels)
    curve = []
    # Start at 0.45 so the reported operating point actually routes uncertain
    # clauses to review instead of accepting the whole dev set.
    for step in range(45, 96, 5):
        threshold = step / 100.0
        mask = confidence >= threshold
        if mask.sum() < 150:
            continue
        curve.append(
            {
                "threshold": threshold,
                "coverage": round(float(mask.mean()), 4),
                "accuracy": round(float((predicted[mask] == actual[mask]).mean()), 4),
                "accepted": int(mask.sum()),
            }
        )
    chosen = next((item for item in curve if item["accuracy"] >= target), None)
    if chosen is None and curve:
        chosen = max(curve, key=lambda item: (item["accuracy"], item["coverage"]))
    chosen = chosen or {"threshold": 0.5, "coverage": 0.0, "accuracy": None, "accepted": 0}
    return {**chosen, "target_accuracy": target, "curve": curve}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DATASET_PATH)
    parser.add_argument("--out", type=Path, default=MODEL_PATH)
    parser.add_argument("--report", type=Path, default=REPORT_PATH)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    if not args.data.exists():
        print(f"{args.data} not found; run prepare_cuad_dataset.py first.")
        return 2

    rows = read_jsonl(args.data)
    splits = {name: [r for r in rows if r["split"] == name] for name in ("train", "dev", "test")}
    if not splits["train"] or not splits["dev"] or not splits["test"]:
        print("Dataset is missing one of the train/dev/test splits.")
        return 2

    train_texts = [r["text"] for r in splits["train"]]
    train_labels = [r["label"] for r in splits["train"]]
    dev_texts = [r["text"] for r in splits["dev"]]
    dev_labels = [r["label"] for r in splits["dev"]]
    test_texts = [r["text"] for r in splits["test"]]
    test_labels = [r["label"] for r in splits["test"]]

    labels_sorted = sorted({r["label"] for r in rows})
    print(f"Dataset : {args.data}")
    print(f"       : {len(train_texts)} train / {len(dev_texts)} dev / {len(test_texts)} test clauses")
    print(f"Classes : {labels_sorted}\n")

    vectorizer = build_contract_vectorizer()
    X_train = vectorizer.fit_transform(train_texts)
    X_dev = vectorizer.transform(dev_texts)
    X_test = vectorizer.transform(test_texts)

    candidate_metrics: dict[str, dict] = {}
    fitted: dict[str, object] = {}
    for name, factory in CANDIDATES.items():
        model = factory()
        model.fit(X_train, train_labels)
        fitted[name] = model
        metrics = evaluate(model, X_dev, dev_labels)
        candidate_metrics[name] = metrics
        print(
            f"Dev {name:<20} accuracy {metrics['accuracy']:.3f}  "
            f"macro-F1 {metrics['macro_f1']:.3f}"
        )

    best_name = max(candidate_metrics, key=lambda n: candidate_metrics[n]["macro_f1"])
    print(f"\nSelected: {best_name}\n")

    # Refit the winner on train+dev (test stays untouched) for the shipped model.
    final_model = CANDIDATES[best_name]()
    final_model.fit(vectorizer.fit_transform(train_texts + dev_texts), train_labels + dev_labels)

    test_metrics = evaluate(final_model, vectorizer.transform(test_texts), test_labels)
    threshold_info = suggest_threshold(
        final_model.predict_proba(vectorizer.transform(dev_texts)),
        dev_labels,
        final_model.classes_,
    )

    print(f"Test accuracy        : {test_metrics['accuracy']:.3f}")
    print(f"Test macro-F1        : {test_metrics['macro_f1']:.3f}")
    print(f"Test weighted-F1     : {test_metrics['weighted_f1']:.3f}")
    print(f"Auto-accept >= {threshold_info['threshold']:.2f}: "
          f"{threshold_info['coverage'] * 100:.1f}% coverage at "
          f"{(threshold_info['accuracy'] or 0) * 100:.1f}% accuracy (dev)")

    print("\nPer-class (test):")
    pc = test_metrics["per_class"]
    for lab in labels_sorted:
        s = pc.get(lab, {})
        print(f"  {lab:28} P={s.get('precision', 0):.3f} R={s.get('recall', 0):.3f} "
              f"F1={s.get('f1-score', 0):.3f} support={s.get('support', 0)}")

    import joblib

    artifact = {
        "version": MODEL_VERSION,
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "dataset": {
            "path": str(args.data),
            "sha256": hashlib.sha256(args.data.read_bytes()).hexdigest(),
            "rows": len(rows),
            "train": len(train_texts),
            "dev": len(dev_texts),
            "test": len(test_texts),
            "labels": labels_sorted,
            "sources": "CUAD v1 + LEDGAR",
        },
        "chosen_model": best_name,
        "vectorizer": vectorizer,
        "model": final_model,
        "labels": labels_sorted,
        "other_label": "other",
        "threshold": threshold_info["threshold"],
        "metrics": {
            "dev": {name: {k: v for k, v in m.items() if k not in ("per_class", "confusion_matrix", "confusion_labels")} for name, m in candidate_metrics.items()},
            "test": {k: v for k, v in test_metrics.items() if k not in ("per_class",)},
            "test_per_class": test_metrics["per_class"],
            "confusion_matrix": test_metrics["confusion_matrix"],
            "confusion_labels": test_metrics["confusion_labels"],
            "threshold": threshold_info,
        },
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(artifact, args.out, compress=3)
    print(f"\nSaved model  -> {args.out}")

    report = {
        "version": MODEL_VERSION,
        "generated_at": artifact["trained_at"],
        "dataset": artifact["dataset"],
        "chosen_model": best_name,
        "threshold": threshold_info,
        "candidate_dev_metrics": {
            name: {k: v for k, v in m.items() if k not in ("per_class", "confusion_matrix", "confusion_labels")}
            for name, m in candidate_metrics.items()
        },
        "test_metrics": {k: v for k, v in test_metrics.items() if k != "per_class"},
        "test_per_class": test_metrics["per_class"],
        "confusion_matrix": test_metrics["confusion_matrix"],
        "confusion_labels": test_metrics["confusion_labels"],
        "test_label_support": dict(Counter(test_labels)),
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Saved report -> {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
