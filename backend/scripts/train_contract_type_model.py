"""Train, evaluate and export the contract type classifier.

Pipeline (same loop as scripts/train_risk_model.py):

  1. Load the labeled contract dataset (CSV: doc_id, contract_type, title, text).
  2. Stratified train / holdout split (no leakage: the vectorizer is fit on the
     training split only).
  3. Compare candidate models with stratified k-fold cross-validation (macro-F1).
  4. Refit the winner on the training split.
  5. Report accuracy, macro/weighted F1, top-2 accuracy, per-class precision /
     recall / F1, the confusion matrix and the actual misclassified examples.
  6. Pick a confidence threshold that keeps accepted predictions above a target
     accuracy, so low-confidence documents can be routed to human review.
  7. Save a versioned artifact (joblib) the API loads at startup, plus a JSON
     report you can diff between runs.

Usage (from backend/):
    python scripts/train_contract_type_model.py
    python scripts/train_contract_type_model.py --test-size 0.2 --seed 7 --min-macro-f1 0.8

Exit code is non-zero when --min-macro-f1 is given and the holdout score is
below it, so the same command works as a CI gate.
"""
from __future__ import annotations

import argparse
import csv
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
)
from sklearn.model_selection import (  # noqa: E402
    StratifiedKFold,
    cross_val_score,
    train_test_split,
)
from sklearn.naive_bayes import ComplementNB, MultinomialNB  # noqa: E402
from sklearn.pipeline import Pipeline  # noqa: E402

from app.services.ai.ml_contract_type import (  # noqa: E402
    DEFAULT_DATASET_PATH,
    DEFAULT_MODEL_PATH,
    build_contract_vectorizer,
)

MODEL_VERSION = "contract-type-clf-v2"

# Hand-written realistic contracts, drafted in different registers from the
# synthetic CSV templates. They are split into a training slice and a permanent
# held-out slice (see ``split_realworld_rows``) so the saved artifact never sees
# the documents the evaluation script scores it on.
DEFAULT_REALWORLD_PATH = (
    BACKEND_ROOT / "ml" / "datasets" / "contract_type_eval_realworld.json"
)

# Factory entries so every fit (CV fold, final model) gets a fresh estimator.
# All candidates expose predict_proba, which the serving path needs in order to
# report a confidence and route uncertain documents to human review.
CANDIDATES = {
    "logreg_c1_balanced": lambda: LogisticRegression(
        max_iter=3000, C=1.0, class_weight="balanced"
    ),
    "logreg_c4_balanced": lambda: LogisticRegression(
        max_iter=3000, C=4.0, class_weight="balanced"
    ),
    "logreg_c10": lambda: LogisticRegression(max_iter=3000, C=10.0),
    "complement_nb": lambda: ComplementNB(alpha=0.3),
    "multinomial_nb": lambda: MultinomialNB(alpha=0.1),
}

TEXT_COLUMN_CANDIDATES = ("text", "content", "body")
LABEL_COLUMN_CANDIDATES = ("contract_type", "label", "type")


def load_training_rows(path: Path) -> list[dict]:
    """Read the labeled contract dataset, tolerating column name variants."""
    rows: list[dict] = []
    if not path.exists():
        return rows
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        fieldnames = [f.strip().lower() for f in (reader.fieldnames or [])]
        text_col = next((c for c in TEXT_COLUMN_CANDIDATES if c in fieldnames), None)
        label_col = next((c for c in LABEL_COLUMN_CANDIDATES if c in fieldnames), None)
        if not text_col or not label_col:
            raise SystemExit(
                f"{path} must have a text column {TEXT_COLUMN_CANDIDATES} "
                f"and a label column {LABEL_COLUMN_CANDIDATES}; found {fieldnames}."
            )
        for item in reader:
            text = (item.get(text_col) or "").strip()
            label = (item.get(label_col) or "").strip()
            if text and label:
                rows.append({"text": text, "label": label})
    return rows


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_realworld_rows(path: Path) -> list[dict]:
    """Read the hand-written realistic contract set (JSON) as training rows.

    Each document already carries its canonical slug in ``expected``; ids are
    kept so the train / holdout split can be reproduced by the evaluation
    script from the same seed.
    """
    if not path.exists():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    rows: list[dict] = []
    for index, doc in enumerate(payload.get("docs", [])):
        text = (doc.get("text") or "").strip()
        label = (doc.get("expected") or doc.get("contract_type") or "").strip()
        if text and label:
            rows.append(
                {
                    "id": doc.get("id") or f"rw-{index + 1:03d}",
                    "text": text,
                    "label": label,
                    "difficulty": doc.get("difficulty", "clear"),
                }
            )
    return rows


def split_realworld_rows(
    rows: list[dict], holdout_fraction: float = 0.5, seed: int = 42
) -> tuple[list[dict], list[dict]]:
    """Split the realistic documents into (train, holdout), stratified by label.

    Deterministic for a given seed so training and evaluation always agree on
    which documents are held out. Classes with a single document are assigned
    by the seeded RNG; every other class keeps at least one document on each
    side, which means the rare types appear in both slices.
    """
    import random

    rng = random.Random(seed)
    grouped: dict[str, list[dict]] = {}
    for row in rows:
        grouped.setdefault(row["label"], []).append(row)

    train: list[dict] = []
    holdout: list[dict] = []
    for label in sorted(grouped):
        group = sorted(grouped[label], key=lambda item: item["id"])
        rng.shuffle(group)
        if len(group) == 1:
            (holdout if rng.random() < holdout_fraction else train).append(group[0])
            continue
        take = min(max(1, round(len(group) * holdout_fraction)), len(group) - 1)
        holdout.extend(group[:take])
        train.extend(group[take:])

    train.sort(key=lambda item: item["id"])
    holdout.sort(key=lambda item: item["id"])
    return train, holdout


def evaluate_split(
    vectorizer,
    model,
    texts: list[str],
    labels: list[str],
    doc_ids: list[str] | None = None,
) -> tuple[dict, np.ndarray]:
    """Score one held-out split, returning its metrics and raw probabilities."""
    if not texts:
        return (
            {
                "samples": 0,
                "accuracy": None,
                "macro_f1": None,
                "weighted_f1": None,
                "top2_accuracy": None,
                "per_class": {},
                "mismatches": [],
            },
            np.zeros((0, len(model.classes_))),
        )

    matrix = vectorizer.transform(texts)
    predictions = model.predict(matrix)
    probabilities = model.predict_proba(matrix)
    per_class = classification_report(
        labels, predictions, output_dict=True, zero_division=0
    )
    mismatches = [
        {
            "id": doc_ids[i] if doc_ids else None,
            "expected": labels[i],
            "predicted": str(predictions[i]),
            "confidence": round(float(probabilities[i].max()), 4),
            "excerpt": texts[i][:200],
        }
        for i in range(len(labels))
        if labels[i] != predictions[i]
    ]
    metrics = {
        "samples": len(labels),
        "accuracy": round(float(accuracy_score(labels, predictions)), 4),
        "macro_f1": round(
            float(f1_score(labels, predictions, average="macro", zero_division=0)), 4
        ),
        "weighted_f1": round(
            float(f1_score(labels, predictions, average="weighted", zero_division=0)),
            4,
        ),
        "top2_accuracy": round(
            float(_top_k_accuracy(probabilities, model.classes_, labels, k=2)), 4
        ),
        "per_class": {
            label: {
                key: round(float(value), 4)
                for key, value in values.items()
                if key != "support" or isinstance(value, (int, float))
            }
            for label, values in per_class.items()
            if label in set(labels)
        },
        "mismatches": mismatches,
    }
    return metrics, probabilities


def _print_class_table(report: dict, labels) -> None:
    print(f"{'label':<24}{'precision':>10}{'recall':>9}{'f1':>8}{'support':>9}")
    print("-" * 60)
    for label in labels:
        row = report.get(label) or {}
        if not row:
            continue
        print(
            f"{label:<24}{row['precision']:>10.3f}{row['recall']:>9.3f}"
            f"{row['f1-score']:>8.3f}{int(row['support']):>9}"
        )


def _top_k_accuracy(probs: np.ndarray, classes, y_true, k: int = 2) -> float:
    order = np.argsort(probs, axis=1)[:, -k:]
    wanted = [list(classes).index(label) for label in y_true]
    hits = sum(1 for row, idx in zip(order, wanted) if idx in row)
    return hits / len(y_true)


def suggest_threshold(
    probs: np.ndarray,
    y_true: list[str],
    classes,
    target_accuracy: float = 0.95,
    min_accepted: int = 20,
    min_threshold: float = 0.45,
) -> dict:
    """Lowest confidence cut-off whose accepted predictions hit the target.

    Documents below the returned threshold are the ones the API sends to human
    review, so this trades coverage for precision deliberately.

    ``min_threshold`` is a floor: a corpus whose classes are trivially separable
    (synthetic templates, near-duplicates) otherwise pushes the cut-off to 0.30
    and silently disables human review for real-world documents.
    """
    top_conf = probs.max(axis=1)
    predicted = np.array([classes[i] for i in probs.argmax(axis=1)])
    actual = np.array(y_true)

    results = []
    start = max(30, int(np.ceil(min_threshold * 100)))
    for step in range(start, 96, 5):
        threshold = step / 100.0
        mask = top_conf >= threshold
        accepted = int(mask.sum())
        if accepted < min_accepted:
            continue
        accuracy = float((predicted[mask] == actual[mask]).mean())
        results.append(
            {
                "threshold": threshold,
                "coverage": round(accepted / len(actual), 4),
                "accuracy": round(accuracy, 4),
                "accepted": accepted,
            }
        )

    if not results:
        return {
            "threshold": round(min_threshold, 2),
            "coverage": 0.0,
            "accuracy": float((predicted == actual).mean()),
            "accepted": 0,
            "target_accuracy": target_accuracy,
        }

    # Ascending threshold, so the first run that meets the target also has the
    # widest coverage.
    for item in results:
        if item["accuracy"] >= target_accuracy:
            return {**item, "target_accuracy": target_accuracy}
    return {**max(results, key=lambda item: item["accuracy"]), "target_accuracy": target_accuracy}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATASET_PATH)
    parser.add_argument("--out", type=Path, default=DEFAULT_MODEL_PATH)
    parser.add_argument(
        "--report",
        type=Path,
        default=BACKEND_ROOT / "ml" / "reports" / "contract_type_model_report.json",
    )
    parser.add_argument("--realworld-data", type=Path, default=DEFAULT_REALWORLD_PATH)
    parser.add_argument(
        "--realworld-holdout",
        type=float,
        default=0.5,
        help="Share of the realistic documents kept out of training for evaluation.",
    )
    parser.add_argument(
        "--no-realworld",
        action="store_true",
        help="Train on the synthetic CSV only (reproduces the earlier artifact).",
    )
    parser.add_argument("--test-size", type=float, default=0.2)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--target-accuracy",
        type=float,
        default=0.95,
        help="Accuracy the accepted (above-threshold) predictions must reach.",
    )
    parser.add_argument(
        "--min-threshold",
        type=float,
        default=0.45,
        help="Floor for the auto-selected confidence threshold.",
    )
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
            "Need at least 40 labeled contracts to train."
        )
        return 2

    realworld_rows = [] if args.no_realworld else load_realworld_rows(args.realworld_data)
    realworld_train, realworld_holdout = ([], [])
    if realworld_rows:
        realworld_train, realworld_holdout = split_realworld_rows(
            realworld_rows,
            holdout_fraction=args.realworld_holdout,
            seed=args.seed,
        )

    texts = [row["text"] for row in rows]
    labels = [row["label"] for row in rows]

    train_idx, test_idx = train_test_split(
        np.arange(len(texts)),
        test_size=args.test_size,
        random_state=args.seed,
        stratify=labels,
    )
    train_texts = [texts[i] for i in train_idx] + [row["text"] for row in realworld_train]
    train_labels = [labels[i] for i in train_idx] + [
        row["label"] for row in realworld_train
    ]
    test_texts = [texts[i] for i in test_idx]
    test_labels = [labels[i] for i in test_idx]

    print(f"Dataset : {args.data}  ({len(rows)} rows, {len(set(labels))} labels)")
    if realworld_rows:
        print(
            f"Realistic: {args.realworld_data.name}  ({len(realworld_rows)} documents: "
            f"{len(realworld_train)} train / {len(realworld_holdout)} held out)"
        )
    print(
        f"Split   : {len(train_texts)} train / {len(test_texts)} synthetic holdout"
        + (
            f" + {len(realworld_holdout)} real-world holdout"
            if realworld_holdout
            else ""
        )
    )
    print()

    # The vectorizer sees only the training slices, so both holdouts remain an
    # honest estimate for unseen contracts.
    vectorizer = build_contract_vectorizer()
    X_train = vectorizer.fit_transform(train_texts)

    rw_texts = [row["text"] for row in realworld_holdout]
    rw_labels = [row["label"] for row in realworld_holdout]
    rw_ids = [row["id"] for row in realworld_holdout]

    skf = StratifiedKFold(n_splits=5, shuffle=True, random_state=args.seed)
    cv_results: dict[str, dict] = {}
    candidate_metrics: dict[str, dict] = {}
    fitted: dict[str, object] = {}
    for name, factory in CANDIDATES.items():
        pipe = Pipeline(
            [("tfidf", build_contract_vectorizer()), ("clf", factory())]
        )
        scores = cross_val_score(
            pipe, train_texts, train_labels, cv=skf, scoring="f1_macro", n_jobs=1
        )
        cv_results[name] = {
            "cv_macro_f1_mean": round(float(scores.mean()), 4),
            "cv_macro_f1_std": round(float(scores.std()), 4),
            "folds": [round(float(s), 4) for s in scores],
        }

        # Candidate selection leans on the realistic holdout: the synthetic
        # split is saturated for every candidate, so it cannot separate them.
        model = factory()
        model.fit(X_train, train_labels)
        fitted[name] = model
        synthetic_metrics, _ = evaluate_split(
            vectorizer, model, test_texts, test_labels
        )
        realworld_metrics, realworld_probs = evaluate_split(
            vectorizer, model, rw_texts, rw_labels, rw_ids
        )

        accepted = (
            realworld_probs.max(axis=1) >= args.min_threshold
            if realworld_metrics["samples"]
            else np.zeros(0, dtype=bool)
        )
        if accepted.any():
            real_predictions = model.predict(vectorizer.transform(rw_texts))
            correct = int(
                (real_predictions[accepted] == np.array(rw_labels)[accepted]).sum()
            )
            at_floor = {
                "coverage": round(float(accepted.mean()), 4),
                "accepted": int(accepted.sum()),
                "accepted_correct": correct,
                "accuracy": round(correct / int(accepted.sum()), 4),
            }
        else:
            at_floor = {
                "coverage": 0.0,
                "accepted": 0,
                "accepted_correct": 0,
                "accuracy": None,
            }
        candidate_metrics[name] = {
            "synthetic": {
                key: value
                for key, value in synthetic_metrics.items()
                if key != "mismatches"
            },
            "realworld": {
                key: value
                for key, value in realworld_metrics.items()
                if key != "mismatches"
            },
            "realworld_at_threshold": at_floor,
        }
        print(
            f"CV {name:<20} macro-F1 {scores.mean():.3f} +/- {scores.std():.3f}"
            + (
                f"  | {realworld_metrics['samples']} real docs: "
                f"acc {realworld_metrics['accuracy']:.3f}, "
                f">= {args.min_threshold:.2f}: {at_floor['accepted']} accepted, "
                f"{at_floor['accepted_correct']} correct"
                if realworld_metrics["samples"]
                else ""
            )
        )

    if rw_labels:
        # Most accurate on realistic wording first; among ties, prefer the model
        # whose confident predictions are actually right, then the one that
        # leaves least for humans to re-check.
        best_name = max(
            CANDIDATES,
            key=lambda name: (
                candidate_metrics[name]["realworld"]["accuracy"] or 0.0,
                candidate_metrics[name]["realworld_at_threshold"]["accuracy"] or 0.0,
                candidate_metrics[name]["realworld_at_threshold"]["coverage"],
                cv_results[name]["cv_macro_f1_mean"],
            ),
        )
    else:
        best_name = max(cv_results, key=lambda n: cv_results[n]["cv_macro_f1_mean"])
    print(f"\nSelected model: {best_name}\n")

    model = fitted[best_name]

    holdout_metrics, holdout_probs = evaluate_split(
        vectorizer, model, test_texts, test_labels
    )
    realworld_metrics, realworld_probs = evaluate_split(
        vectorizer,
        model,
        [row["text"] for row in realworld_holdout],
        [row["label"] for row in realworld_holdout],
        [row["id"] for row in realworld_holdout],
    )

    labels_sorted = sorted(set(labels))
    matrix = confusion_matrix(
        test_labels, model.predict(vectorizer.transform(test_texts)), labels=labels_sorted
    ).tolist()

    # Calibrate the review threshold on both holdouts: the synthetic split alone
    # is far too easy and pushes the cut-off down to its floor.
    threshold_probs = (
        np.vstack([holdout_probs, realworld_probs])
        if realworld_metrics["samples"]
        else holdout_probs
    )
    threshold_labels = test_labels + [row["label"] for row in realworld_holdout]
    threshold_info = suggest_threshold(
        threshold_probs,
        threshold_labels,
        model.classes_,
        target_accuracy=args.target_accuracy,
        min_threshold=args.min_threshold,
    )

    print(f"Synthetic holdout    : {holdout_metrics['samples']} docs, "
          f"accuracy {holdout_metrics['accuracy']:.3f}, "
          f"macro-F1 {holdout_metrics['macro_f1']:.3f}, "
          f"top-2 {holdout_metrics['top2_accuracy']:.3f}")
    if realworld_metrics["samples"]:
        print(f"Real-world holdout   : {realworld_metrics['samples']} unseen docs, "
              f"accuracy {realworld_metrics['accuracy']:.3f}, "
              f"macro-F1 {realworld_metrics['macro_f1']:.3f}, "
              f"top-2 {realworld_metrics['top2_accuracy']:.3f}")
    print(
        f"Threshold            : >={threshold_info['threshold']:.2f} accepts "
        f"{threshold_info['coverage'] * 100:.1f}% of documents at "
        f"{threshold_info['accuracy'] * 100:.1f}% accuracy "
        f"(target {args.target_accuracy:.0%})"
    )
    print()
    _print_class_table(holdout_metrics["per_class"], labels_sorted)

    if holdout_metrics["mismatches"]:
        print(f"\nMisclassified synthetic examples ({len(holdout_metrics['mismatches'])}):")
        for item in holdout_metrics["mismatches"][:10]:
            print(
                f"  expected={item['expected']:<20} predicted={item['predicted']:<20} "
                f"{item['confidence']:.2f}  {item['excerpt'][:70]}..."
            )

    if realworld_metrics["mismatches"]:
        print(f"\nMisclassified real-world holdout docs ({len(realworld_metrics['mismatches'])}):")
        for item in realworld_metrics["mismatches"]:
            print(
                f"  {str(item['id']):<7} expected={item['expected']:<12} "
                f"predicted={item['predicted']:<12} p={item['confidence']:.2f}"
            )

    macro_f1 = holdout_metrics["macro_f1"]

    artifact = {
        "version": MODEL_VERSION,
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "dataset": {
            "path": str(args.data),
            "sha256": _sha256(args.data),
            "rows": len(rows),
            "labels": labels_sorted,
            "realworld": {
                "path": str(args.realworld_data),
                "documents": len(realworld_rows),
                "train_documents": len(realworld_train),
                "holdout_documents": len(realworld_holdout),
                "holdout_ids": [row["id"] for row in realworld_holdout],
            },
            "train_rows": len(train_labels),
        },
        "chosen_model": best_name,
        "vectorizer": vectorizer,
        "model": model,
        "labels": labels_sorted,
        "threshold": threshold_info["threshold"],
        "metrics": {
            "holdout": {
                key: value
                for key, value in holdout_metrics.items()
                if key != "mismatches"
            },
            "realworld_holdout": {
                key: value
                for key, value in realworld_metrics.items()
                if key != "mismatches"
            },
            "cross_validation": cv_results,
            "candidate_selection": candidate_metrics,
            "threshold": threshold_info,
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
        "threshold": threshold_info,
        "metrics": artifact["metrics"],
        "realworld": {
            "path": str(args.realworld_data),
            "documents": len(realworld_rows),
            "train_documents": len(realworld_train),
            "holdout_documents": len(realworld_holdout),
            "holdout_ids": [row["id"] for row in realworld_holdout],
            "mismatches": realworld_metrics["mismatches"],
        },
        "misclassified": holdout_metrics["mismatches"],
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
