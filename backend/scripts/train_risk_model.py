"""Train, evaluate and export the contract risk classifier.

Pipeline (this is the "dataset -> training -> checking" loop):

  1. Load the labeled clause dataset (JSONL: text, label, severity).
  2. Stratified train / holdout split (no leakage: vectorizer is fit on train only).
  3. Compare candidate models with stratified k-fold cross-validation (macro-F1).
  4. Refit the winner on the full training split.
  5. Report accuracy, macro/weighted F1, per-class precision/recall/F1,
     confusion matrix, top-2 accuracy and the actual misclassified examples.
  6. Save a versioned artifact (joblib) that the API loads at startup, plus a
     JSON report you can diff between runs.

Usage (from backend/):
    python scripts/train_risk_model.py
    python scripts/train_risk_model.py --test-size 0.2 --seed 7 --min-macro-f1 0.8

Exit code is non-zero when --min-macro-f1 is given and the holdout score is
below it, so the same command works as a CI gate.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

import numpy as np  # noqa: E402
from sklearn.linear_model import LogisticRegression  # noqa: E402
from sklearn.metrics import (  # noqa: E402
    accuracy_score,
    classification_report,
    confusion_matrix,
    f1_score,
    roc_auc_score,
)
from sklearn.model_selection import (  # noqa: E402
    StratifiedKFold,
    cross_val_score,
    train_test_split,
)
from sklearn.naive_bayes import ComplementNB, MultinomialNB  # noqa: E402
from sklearn.pipeline import Pipeline  # noqa: E402

from app.services.ai.ml_risk_engine import (  # noqa: E402
    DEFAULT_DATASET_PATH,
    DEFAULT_MODEL_PATH,
    SAFE_LABEL,
    build_vectorizer,
    load_training_rows,
)

MODEL_VERSION = "risk-clf-v2"

# Each entry is a factory so every fit (CV fold, final, binary head) gets a
# fresh unfitted estimator.
CANDIDATES = {
    "complement_nb": lambda: ComplementNB(alpha=0.3),
    "logreg_c4_balanced": lambda: LogisticRegression(
        max_iter=3000, C=4.0, class_weight="balanced"
    ),
    "logreg_c1_balanced": lambda: LogisticRegression(
        max_iter=3000, C=1.0, class_weight="balanced"
    ),
    "multinomial_nb": lambda: MultinomialNB(alpha=0.1),
}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _severity_map(rows) -> dict:
    seen: dict[str, list[str]] = {}
    for row in rows:
        seen.setdefault(row["label"], []).append(row["severity"])
    # Most frequent severity per label (ties keep the first).
    out = {}
    for label, values in seen.items():
        out[label] = max(set(values), key=values.count)
    return out


def _print_class_table(report: dict, labels) -> None:
    print(f"{'label':<28}{'precision':>10}{'recall':>9}{'f1':>8}{'support':>9}")
    print("-" * 64)
    for label in labels:
        row = report.get(label) or {}
        if not row:
            continue
        print(
            f"{label:<28}{row['precision']:>10.3f}{row['recall']:>9.3f}"
            f"{row['f1-score']:>8.3f}{int(row['support']):>9}"
        )


def _top_k_accuracy(probs: np.ndarray, classes, y_true, k: int = 2) -> float:
    order = np.argsort(probs, axis=1)[:, -k:]
    wanted = [list(classes).index(label) for label in y_true]
    hits = sum(1 for row, idx in zip(order, wanted) if idx in row)
    return hits / len(y_true)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATASET_PATH)
    parser.add_argument("--out", type=Path, default=DEFAULT_MODEL_PATH)
    parser.add_argument(
        "--report",
        type=Path,
        default=BACKEND_ROOT / "ml" / "reports" / "risk_model_report.json",
    )
    parser.add_argument("--test-size", type=float, default=0.25)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--min-macro-f1",
        type=float,
        default=0.0,
        help="Fail the run when the holdout macro-F1 is below this value.",
    )
    args = parser.parse_args()

    rows = load_training_rows(args.data)
    if len(rows) < 40:
        print(
            f"Dataset {args.data} has only {len(rows)} rows. "
            "Need at least 40 labeled clauses to train."
        )
        return 2

    texts = [row["text"] for row in rows]
    labels = [row["label"] for row in rows]
    binary = [0 if label == SAFE_LABEL else 1 for label in labels]

    missing_safe = SAFE_LABEL not in set(labels)
    if missing_safe:
        print(f"Warning: dataset has no '{SAFE_LABEL}' examples.")

    train_idx, test_idx = train_test_split(
        np.arange(len(texts)),
        test_size=args.test_size,
        random_state=args.seed,
        stratify=labels,
    )
    train_texts = [texts[i] for i in train_idx]
    test_texts = [texts[i] for i in test_idx]
    train_labels = [labels[i] for i in train_idx]
    test_labels = [labels[i] for i in test_idx]
    train_binary = [binary[i] for i in train_idx]
    test_binary = [binary[i] for i in test_idx]

    print(f"Dataset : {args.data}  ({len(rows)} rows, {len(set(labels))} labels)")
    print(f"Split   : {len(train_texts)} train / {len(test_texts)} holdout")
    print()

    skf = StratifiedKFold(n_splits=5, shuffle=True, random_state=args.seed)
    cv_results = {}
    for name, factory in CANDIDATES.items():
        pipe = Pipeline([("tfidf", build_vectorizer()), ("clf", factory())])
        scores = cross_val_score(
            pipe, train_texts, train_labels, cv=skf, scoring="f1_macro", n_jobs=1
        )
        cv_results[name] = {
            "cv_macro_f1_mean": round(float(scores.mean()), 4),
            "cv_macro_f1_std": round(float(scores.std()), 4),
            "folds": [round(float(s), 4) for s in scores],
        }
        print(
            f"CV  {name:<18} macro-F1 {scores.mean():.3f} +/- {scores.std():.3f}"
        )

    best_name = max(cv_results, key=lambda n: cv_results[n]["cv_macro_f1_mean"])
    print(f"\nSelected model: {best_name}\n")

    # Final fit: vectorizer is fit on the training split only, so the holdout
    # score is an honest estimate for unseen clauses.
    vectorizer = build_vectorizer()
    X_train = vectorizer.fit_transform(train_texts)
    X_test = vectorizer.transform(test_texts)

    category_model = CANDIDATES[best_name]()
    category_model.fit(X_train, train_labels)
    predictions = category_model.predict(X_test)

    accuracy = float(accuracy_score(test_labels, predictions))
    macro_f1 = float(f1_score(test_labels, predictions, average="macro"))
    weighted_f1 = float(f1_score(test_labels, predictions, average="weighted"))
    per_class = classification_report(
        test_labels, predictions, output_dict=True, zero_division=0
    )
    labels_sorted = sorted(set(labels))
    matrix = confusion_matrix(test_labels, predictions, labels=labels_sorted).tolist()

    top2 = None
    if hasattr(category_model, "predict_proba"):
        probs = category_model.predict_proba(X_test)
        top2 = float(_top_k_accuracy(probs, category_model.classes_, test_labels, k=2))

    mismatches = [
        {
            "text": test_texts[i][:200],
            "expected": test_labels[i],
            "predicted": str(predictions[i]),
        }
        for i in range(len(test_labels))
        if test_labels[i] != predictions[i]
    ]

    # Binary risk head (risky vs safe) used by the API to gate ML findings.
    binary_model = CANDIDATES[best_name]()
    binary_model.fit(X_train, train_binary)
    binary_pred = binary_model.predict(X_test)
    binary_accuracy = float(accuracy_score(test_binary, binary_pred))
    binary_auc = None
    if hasattr(binary_model, "predict_proba") and len(set(test_binary)) == 2:
        binary_auc = round(
            float(roc_auc_score(test_binary, binary_model.predict_proba(X_test)[:, 1])),
            4,
        )

    print(f"Holdout accuracy     : {accuracy:.3f}")
    print(f"Holdout macro-F1     : {macro_f1:.3f}")
    print(f"Holdout weighted-F1  : {weighted_f1:.3f}")
    if top2 is not None:
        print(f"Holdout top-2 acc    : {top2:.3f}")
    print(f"Binary risky/safe acc: {binary_accuracy:.3f}"
          + (f"  (AUC {binary_auc:.3f})" if binary_auc is not None else ""))
    print()
    _print_class_table(per_class, labels_sorted)

    if mismatches:
        print(f"\nMisclassified holdout examples ({len(mismatches)}):")
        for item in mismatches[:10]:
            print(
                f"  expected={item['expected']:<24} predicted={item['predicted']:<24} "
                f"{item['text'][:80]}..."
            )

    artifact = {
        "version": MODEL_VERSION,
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "dataset": {
            "path": str(args.data),
            "sha256": _sha256(args.data),
            "rows": len(rows),
            "labels": labels_sorted,
        },
        "chosen_model": best_name,
        "vectorizer": vectorizer,
        "binary_model": binary_model,
        "category_model": category_model,
        "category_severities": _severity_map(rows),
        "metrics": {
            "holdout": {
                "accuracy": round(accuracy, 4),
                "macro_f1": round(macro_f1, 4),
                "weighted_f1": round(weighted_f1, 4),
                "top2_accuracy": None if top2 is None else round(top2, 4),
                "binary_accuracy": round(binary_accuracy, 4),
                "binary_roc_auc": binary_auc,
                "samples": len(test_labels),
            },
            "cross_validation": cv_results,
            "per_class": {
                label: {
                    key: round(float(value), 4)
                    for key, value in per_class[label].items()
                }
                for label in labels_sorted
                if label in per_class
            },
            "confusion_matrix": {
                "labels": labels_sorted,
                "matrix": [[int(v) for v in row] for row in matrix],
            },
        },
    }

    args.out.parent.mkdir(parents=True, exist_ok=True)
    import joblib

    joblib.dump(artifact, args.out, compress=3)
    print(f"\nSaved model   -> {args.out}")

    report = {
        "version": MODEL_VERSION,
        "generated_at": artifact["trained_at"],
        "dataset": artifact["dataset"],
        "chosen_model": best_name,
        "metrics": artifact["metrics"],
        "misclassified": mismatches,
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Saved report  -> {args.report}")

    if macro_f1 < args.min_macro_f1:
        print(
            f"\nFAIL: holdout macro-F1 {macro_f1:.3f} is below "
            f"--min-macro-f1 {args.min_macro_f1:.3f}"
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
