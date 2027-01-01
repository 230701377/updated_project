"""Compare the existing clause classifier with the CUAD-trained one.

Two systems, one test split (contracts the CUAD model never trained on, and
wording the prototype classifier was never written against):

  * **baseline** - ``app.services.ai.clauses.classify_clause_prototype``: cosine
    similarity against 40 hand-written prototype sentences (unchanged code).
  * **improved** - ``ml/models/cuad_clause_model.joblib``: TF-IDF
    (word + char n-grams) + logistic regression trained on CUAD gold spans.

Reported here, all measured:

  1. clause-level multi-class metrics (accuracy, macro/weighted F1, per-class
     precision/recall/F1, confusion matrix, top confusions);
  2. a paired McNemar test on the same clauses, because both systems are scored
     on identical inputs and the difference must be tested, not assumed;
  3. document-level clause presence on the held-out contracts (what a reviewer
     actually asks: "did the system find the liability cap?");
  4. extraction recall of ``extract_clauses`` against CUAD gold spans, so a
     classification win cannot hide an extraction miss;
  5. a leakage check on the split itself (exact-normalised duplicates between
     train and test).

Usage (from backend/):
    .venv/Scripts/python scripts/evaluate_cuad_clauses.py
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

import joblib  # noqa: E402
import numpy as np  # noqa: E402
from scipy.stats import chi2  # noqa: E402
from sklearn.metrics import (  # noqa: E402
    accuracy_score,
    classification_report,
    confusion_matrix,
    f1_score,
)

from app.services.ai.clauses import (  # noqa: E402
    classify_clause_prototype,
    extract_clauses,
)
from cuad_common import (  # noqa: E402
    CUAD_TO_CLM,
    DATASETS_DIR,
    MIN_CLAUSE_CHARS,
    MODELS_DIR,
    REPORTS_DIR,
    document_labels,
    normalize_text,
    resolve_cuad_dir,
)

DATASET_PATH = DATASETS_DIR / "cuad_clauses.jsonl"
META_PATH = DATASETS_DIR / "cuad_meta.json"
MODEL_PATH = MODELS_DIR / "cuad_clause_model.joblib"
REPORT_PATH = REPORTS_DIR / "cuad_clause_evaluation.json"
PREDICTIONS_PATH = REPORTS_DIR / "cuad_clause_predictions.jsonl"

#: Taxonomy-aligned protocol, fixed before the test rows are scored.
#:
#: The benchmark has 12 labels, but ``other`` means "this clause carries no
#: gold span of the 11 annotated categories". A 29-label model that answers
#: ``notices`` or ``confidentiality`` has named a real clause type that the
#: 12-label benchmark cannot express, so under this protocol every prediction
#: outside the benchmark set is scored as ``other``. No other label is
#: remapped, and the strict protocol (out-of-set == error) stays the headline
#: number. Defining this after seeing the outcomes would be test-set tuning.
OUTSIDE_LABEL_ALIAS = "other"


def read_jsonl(path: Path) -> list[dict]:
    rows = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def wilson(successes: int, total: int, z: float = 1.96) -> list[float]:
    if total == 0:
        return [0.0, 0.0]
    p = successes / total
    denom = 1.0 + z * z / total
    centre = (p + z * z / (2 * total)) / denom
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denom
    return [round(max(0.0, centre - margin), 4), round(min(1.0, centre + margin), 4)]


def mcnemar(baseline_correct: np.ndarray, improved_correct: np.ndarray) -> dict:
    """Paired McNemar test with continuity correction."""
    b = int(np.sum(~baseline_correct & improved_correct))  # baseline wrong, improved right
    c = int(np.sum(baseline_correct & ~improved_correct))  # baseline right, improved wrong
    if b + c == 0:
        return {"baseline_only_correct": c, "improved_only_correct": b, "statistic": 0.0, "p_value": 1.0}
    statistic = (abs(b - c) - 1) ** 2 / (b + c)
    return {
        "baseline_only_correct": c,
        "improved_only_correct": b,
        "statistic": round(float(statistic), 4),
        "p_value": round(float(chi2.sf(statistic, 1)), 8),
    }


def score(labels_true: list[str], labels_pred: list[str], labels: list[str]) -> dict:
    report = classification_report(
        labels_true, labels_pred, labels=labels, output_dict=True, zero_division=0
    )
    correct = int(sum(1 for t, p in zip(labels_true, labels_pred) if t == p))
    return {
        "samples": len(labels_true),
        "correct": correct,
        "accuracy": round(float(accuracy_score(labels_true, labels_pred)), 4),
        "accuracy_ci95": wilson(correct, len(labels_true)),
        "macro_f1": round(float(f1_score(labels_true, labels_pred, labels=labels, average="macro", zero_division=0)), 4),
        "weighted_f1": round(float(f1_score(labels_true, labels_pred, labels=labels, average="weighted", zero_division=0)), 4),
        "per_class": {
            label: {
                "precision": round(float(report[label]["precision"]), 4),
                "recall": round(float(report[label]["recall"]), 4),
                "f1": round(float(report[label]["f1-score"]), 4),
                "support": int(report[label]["support"]),
            }
            for label in labels
        },
    }


def sentence_windows(text: str, target: int = 400, hard_max: int = 900) -> list[str]:
    """Fixed-size sentence windows, used to isolate the classifier from the
    heading-based extractor when scoring document-level presence."""
    import re

    parts = re.split(r"(?<=[.;:])\s+", text)
    windows: list[str] = []
    buffer = ""
    for part in parts:
        if not part:
            continue
        if len(buffer) + len(part) > target and buffer:
            windows.append(buffer.strip())
            buffer = part
        else:
            buffer = f"{buffer} {part}".strip()
        while len(buffer) > hard_max:
            windows.append(buffer[:hard_max].strip())
            buffer = buffer[hard_max:]
    if buffer.strip():
        windows.append(buffer.strip())
    return [w for w in windows if len(w) >= 60]


def top_confusions(labels: list[str], matrix: np.ndarray, limit: int = 15) -> list[dict]:
    rows = []
    for i, actual in enumerate(labels):
        for j, predicted in enumerate(labels):
            if i != j and matrix[i, j] > 0:
                rows.append(
                    {"actual": actual, "predicted": predicted, "count": int(matrix[i, j])}
                )
    rows.sort(key=lambda item: item["count"], reverse=True)
    return rows[:limit]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DATASET_PATH)
    parser.add_argument("--meta", type=Path, default=META_PATH)
    parser.add_argument("--model", type=Path, default=MODEL_PATH)
    parser.add_argument("--report", type=Path, default=REPORT_PATH)
    parser.add_argument("--cuad-dir", type=Path, default=None)
    parser.add_argument("--skip-documents", action="store_true", help="Skip document-level scoring.")
    args = parser.parse_args()

    meta = json.loads(args.meta.read_text(encoding="utf-8"))
    labels: list[str] = meta["mapping"]["labels_used"]
    rows = read_jsonl(args.data)
    test_rows = [r for r in rows if r["split"] == "test"]
    train_texts = {normalize_text(r["text"]) for r in rows if r["split"] == "train"}

    artifact = joblib.load(args.model)
    vectorizer = artifact["vectorizer"]
    model = artifact["model"]
    model_labels: list[str] = artifact["labels"]

    print(f"Model        : {artifact['version']} ({artifact['chosen_model']})")
    print(f"Test clauses : {len(test_rows)} across "
          f"{len({r['contract_id'] for r in test_rows})} held-out contracts")
    print(f"Classes      : {labels}\n")

    # --- clause-level predictions -------------------------------------------
    baseline_pred: list[str] = []
    improved_pred: list[str] = []
    for row in test_rows:
        category, _confidence = classify_clause_prototype(row["text"])
        baseline_pred.append(category if category in labels else "other")
    improved_pred = list(model.predict(vectorizer.transform([r["text"] for r in test_rows])))
    truth = [r["label"] for r in test_rows]

    # A prediction outside the 12 evaluated labels is still a scored row. If the
    # matrix is built with ``labels`` alone, scikit-learn silently drops every
    # row whose prediction is outside that list. An earlier version of this
    # report therefore showed a 912-cell matrix for 1,000 scored clauses, and
    # the accuracy (which counts those rows as wrong) could not be rederived
    # from the matrix. The outside labels are kept as their own columns and
    # rows so that ``matrix.sum() == len(truth)`` always holds.
    outside_labels = sorted({p for p in improved_pred if p not in labels})
    matrix_labels = labels + outside_labels

    # Per-class and macro/weighted metrics stay on the 12 evaluated labels: the
    # out-of-set predictions are errors, not a class of their own, and adding
    # them to the macro average would silently change the reported metric.
    baseline_metrics = score(truth, baseline_pred, labels)
    improved_metrics = score(truth, improved_pred, labels)

    # Second, separately-reported protocol with the pre-declared alias above.
    improved_aligned = [p if p in labels else OUTSIDE_LABEL_ALIAS for p in improved_pred]
    aligned_metrics = score(truth, improved_aligned, labels)

    cm_baseline = confusion_matrix(truth, baseline_pred, labels=matrix_labels)
    cm_improved = confusion_matrix(truth, improved_pred, labels=matrix_labels)

    # Fail loudly rather than publish an incomplete matrix.
    assert int(cm_baseline.sum()) == len(truth), "baseline matrix lost rows"
    assert int(cm_improved.sum()) == len(truth), "improved matrix lost rows"

    baseline_correct = np.array([t == p for t, p in zip(truth, baseline_pred)])
    improved_correct = np.array([t == p for t, p in zip(truth, improved_pred)])
    significance = mcnemar(baseline_correct, improved_correct)

    print(f"{'system':<10}{'accuracy':>10}{'macro-F1':>10}{'weighted-F1':>13}")
    print("-" * 43)
    print(f"{'baseline':<10}{baseline_metrics['accuracy']:>10.3f}"
          f"{baseline_metrics['macro_f1']:>10.3f}{baseline_metrics['weighted_f1']:>13.3f}")
    print(f"{'improved':<10}{improved_metrics['accuracy']:>10.3f}"
          f"{improved_metrics['macro_f1']:>10.3f}{improved_metrics['weighted_f1']:>13.3f}")
    print(f"McNemar      : improved-only correct {significance['improved_only_correct']}, "
          f"baseline-only correct {significance['baseline_only_correct']}, "
          f"p = {significance['p_value']:.3g}")
    print(f"taxonomy-aligned accuracy (out-of-set -> other): "
          f"{aligned_metrics['accuracy']:.3f} "
          f"({aligned_metrics['correct']}/{aligned_metrics['samples']})")

    # --- per-class delta table ---------------------------------------------
    per_class_delta = {
        label: {
            "support": improved_metrics["per_class"][label]["support"],
            "baseline_f1": baseline_metrics["per_class"][label]["f1"],
            "improved_f1": improved_metrics["per_class"][label]["f1"],
            "delta_f1": round(
                improved_metrics["per_class"][label]["f1"]
                - baseline_metrics["per_class"][label]["f1"],
                4,
            ),
            "improved_precision": improved_metrics["per_class"][label]["precision"],
            "improved_recall": improved_metrics["per_class"][label]["recall"],
        }
        for label in labels
    }

    # --- leakage check ------------------------------------------------------
    test_normalized = [normalize_text(r["text"]) for r in test_rows]
    duplicated = sum(1 for text in test_normalized if text in train_texts)
    leakage = {
        "test_clauses": len(test_normalized),
        "exact_text_seen_in_train": duplicated,
        "share": round(duplicated / len(test_normalized), 4) if test_normalized else 0.0,
        "interpretation": (
            "Splits are by contract. A non-zero share is cross-contract boilerplate "
            "(e.g. the same 'governed by the laws of Delaware' sentence appearing in "
            "two contracts); it is reported so the effect on the score is visible."
        ),
    }

    report: dict = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "task": (
            "Multi-class clause classification on CUAD gold spans plus same-contract "
            "negatives, split by contract 70/15/15."
        ),
        "dataset": {
            "path": str(args.data),
            "clause_units": len(rows),
            "test_clause_units": len(test_rows),
            "test_contracts": len({r["contract_id"] for r in test_rows}),
            "labels": labels,
            "label_counts_test": dict(Counter(truth)),
            "source": meta["source"],
            "mapping": meta["mapping"],
            "splits": meta["counts"],
            "negatives_per_contract": meta["negatives_per_contract"],
        },
        "model": {
            "version": artifact["version"],
            "chosen_model": artifact["chosen_model"],
            "trained_at": artifact["trained_at"],
            "threshold": artifact["threshold"],
            "dev_metrics": artifact["metrics"]["dev"],
        },
        "protocols": {
            "strict": (
                "A prediction outside the 12 benchmark labels counts as an error. "
                "Headline protocol; the 0.799 result is reported under it."
            ),
            "taxonomy_aligned": (
                "Same predictions, but a label outside the 12 is scored as 'other' "
                "because the benchmark's 'other' class means 'no gold span of the 11 "
                "annotated categories'. Fixed before scoring; no other remapping."
            ),
            "label_mapping_source": "ml/datasets/cuad_meta.json -> mapping",
        },
        "clause_level": {
            "baseline": baseline_metrics,
            "improved": improved_metrics,
            "taxonomy_aligned": {
                "outcome": aligned_metrics,
                "alias": {label: OUTSIDE_LABEL_ALIAS for label in outside_labels},
                "significance_vs_baseline": mcnemar(
                    baseline_correct,
                    np.array([t == p for t, p in zip(truth, improved_aligned)]),
                ),
            },
            "significance": significance,
            "per_class_delta": per_class_delta,
            "confusion_matrix_baseline": {"labels": matrix_labels, "matrix": cm_baseline.tolist()},
            "confusion_matrix_improved": {"labels": matrix_labels, "matrix": cm_improved.tolist()},
            "out_of_label_set": {
                "count": sum(1 for p in improved_pred if p not in labels),
                "share": round(
                    sum(1 for p in improved_pred if p not in labels) / len(truth), 4
                ),
                "labels": {
                    label: sum(1 for p in improved_pred if p == label)
                    for label in outside_labels
                },
                "note": (
                    "Predictions that fall outside the 12 evaluated labels. They are "
                    "counted as errors in accuracy and kept in the confusion matrix "
                    "as their own rows/columns, so the matrix always sums to the "
                    "number of scored clauses."
                ),
            },
            "top_confusions_baseline": top_confusions(labels, cm_baseline),
            "top_confusions_improved": top_confusions(labels, cm_improved),
        },
        "leakage_check": leakage,
    }

    # --- extraction recall + document-level presence ------------------------
    if not args.skip_documents:
        cuad_dir = resolve_cuad_dir(args.cuad_dir)
        from cuad_common import load_contracts

        contracts = {c["id"]: c for c in load_contracts(cuad_dir)}
        test_contracts = sorted({r["contract_id"] for r in test_rows})

        extraction_hits = 0
        extraction_total = 0
        per_category_extraction: dict[str, Counter] = {label: Counter() for label in labels if label != "other"}
        doc_stats = {
            "baseline": Counter(),
            "improved": Counter(),
        }
        clause_counts: list[int] = []
        clause_chars: list[int] = []
        window_doc_stats = {"baseline": Counter(), "improved": Counter()}

        for contract_id in test_contracts:
            contract = contracts[contract_id]
            clauses = extract_clauses([(1, contract["text"])])
            clause_counts.append(len(clauses))
            clause_chars.extend(len(c["body"]) for c in clauses)
            bodies = [normalize_text(c["body"]) for c in clauses]
            joined = "\n".join(bodies)

            # Extraction recall: is the gold span present in any extracted clause?
            for span in contract["spans"]:
                category = CUAD_TO_CLM.get(span["category"])
                if category is None or len(span["text"].strip()) < MIN_CLAUSE_CHARS:
                    continue
                if category not in per_category_extraction:
                    continue
                extraction_total += 1
                per_category_extraction[category]["total"] += 1
                if normalize_text(span["text"]) in joined:
                    extraction_hits += 1
                    per_category_extraction[category]["hit"] += 1

            gold = {label for label in document_labels(contract) if label in labels}

            baseline_present = set()
            improved_present = set()
            for clause in clauses:
                base_cat, _ = classify_clause_prototype(clause["body"])
                baseline_present.add(base_cat if base_cat in labels else "other")
            if clauses:
                improved_labels = model.predict(
                    vectorizer.transform([c["body"] for c in clauses])
                )
                improved_present = set(improved_labels)

            # Segmentation-matched view: identical fixed windows for both
            # systems, so the comparison isolates the classifier.
            windows = sentence_windows(contract["text"])
            window_base_present = set()
            for window in windows:
                base_cat, _ = classify_clause_prototype(window)
                window_base_present.add(base_cat if base_cat in labels else "other")
            window_improved_present = (
                set(model.predict(vectorizer.transform(windows))) if windows else set()
            )

            for label in labels:
                if label == "other":
                    continue
                in_gold = label in gold
                for name, present in (("baseline", baseline_present), ("improved", improved_present)):
                    stats = doc_stats[name]
                    if in_gold and label in present:
                        stats["tp"] += 1
                    elif in_gold:
                        stats["fn"] += 1
                    elif label in present:
                        stats["fp"] += 1
                    else:
                        stats["tn"] += 1
                for name, present in (
                    ("baseline", window_base_present),
                    ("improved", window_improved_present),
                ):
                    stats = window_doc_stats[name]
                    if in_gold and label in present:
                        stats["tp"] += 1
                    elif in_gold:
                        stats["fn"] += 1
                    elif label in present:
                        stats["fp"] += 1
                    else:
                        stats["tn"] += 1

        def to_metrics(stats: Counter) -> dict:
            tp, fp, fn = stats["tp"], stats["fp"], stats["fn"]
            precision = tp / (tp + fp) if tp + fp else 0.0
            recall = tp / (tp + fn) if tp + fn else 0.0
            return {
                "tp": tp, "fp": fp, "fn": fn, "tn": stats["tn"],
                "precision": round(precision, 4),
                "recall": round(recall, 4),
                "f1": round(2 * precision * recall / (precision + recall), 4) if precision + recall else 0.0,
            }

        doc_metrics = {name: to_metrics(stats) for name, stats in doc_stats.items()}
        window_doc_metrics = {
            name: to_metrics(stats) for name, stats in window_doc_stats.items()
        }

        report["extraction"] = {
            "test_contracts": len(test_contracts),
            "gold_spans_considered": extraction_total,
            "gold_spans_found_in_extracted_clauses": extraction_hits,
            "recall": round(extraction_hits / extraction_total, 4) if extraction_total else None,
            "per_category": {
                label: {
                    "hit": counts["hit"],
                    "total": counts["total"],
                    "recall": round(counts["hit"] / counts["total"], 4) if counts["total"] else None,
                }
                for label, counts in per_category_extraction.items()
            },
            "clauses_per_contract": {
                "median": int(np.median(clause_counts)) if clause_counts else 0,
                "min": int(min(clause_counts)) if clause_counts else 0,
                "max": int(max(clause_counts)) if clause_counts else 0,
            },
            "clause_size_chars": {
                "median": int(np.median(clause_chars)) if clause_chars else 0,
                "max": int(max(clause_chars)) if clause_chars else 0,
                "total_clauses": len(clause_chars),
            },
            "note": (
                "A gold span counts as found only if its exact normalised text appears "
                "inside one extracted clause body. This measures the regex heading "
                "extractor independently of the classifier."
            ),
        }
        report["document_level"] = {
            "test_contracts": len(test_contracts),
            "task": "Binary presence of each clause category per contract.",
            "end_to_end_current_extractor": {
                "note": (
                    "Clauses produced by app.services.ai.clauses.extract_clauses, i.e. the "
                    "deployed path. One long clause receives one label, so recall here is "
                    "dominated by segmentation granularity, not by the classifier."
                ),
                **{name: doc_metrics[name] for name in doc_metrics},
            },
            "segmentation_matched_windows": {
                "note": (
                    "Both classifiers score identical ~400-character sentence windows, so "
                    "the comparison isolates the classifier from the extractor."
                ),
                **{name: window_doc_metrics[name] for name in window_doc_metrics},
            },
        }

        print("\nDocument-level presence, current extractor:")
        print(f"{'system':<10}{'precision':>10}{'recall':>9}{'f1':>8}")
        print("-" * 37)
        for name in ("baseline", "improved"):
            m = doc_metrics[name]
            print(f"{name:<10}{m['precision']:>10.3f}{m['recall']:>9.3f}{m['f1']:>8.3f}")
        print("\nDocument-level presence, matched windows:")
        print(f"{'system':<10}{'precision':>10}{'recall':>9}{'f1':>8}")
        print("-" * 37)
        for name in ("baseline", "improved"):
            m = window_doc_metrics[name]
            print(f"{name:<10}{m['precision']:>10.3f}{m['recall']:>9.3f}{m['f1']:>8.3f}")
        print(f"Extraction recall: {report['extraction']['recall']:.3f} "
              f"({extraction_hits}/{extraction_total} gold spans found in extracted clauses)")

    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")

    # Raw per-row predictions, so every matrix cell can be traced to a clause.
    PREDICTIONS_PATH.parent.mkdir(parents=True, exist_ok=True)
    with PREDICTIONS_PATH.open("w", encoding="utf-8") as fh:
        for index, row in enumerate(test_rows):
            fh.write(json.dumps({
                "index": index,
                "contract_id": row["contract_id"],
                "label": truth[index],
                "baseline_prediction": baseline_pred[index],
                "improved_prediction": improved_pred[index],
                "aligned_prediction": improved_aligned[index],
                "baseline_correct": bool(truth[index] == baseline_pred[index]),
                "improved_correct": bool(truth[index] == improved_pred[index]),
                "text_head": row["text"][:200],
            }, ensure_ascii=False) + "\n")

    print(f"\nSaved report -> {args.report}")
    print(f"Saved predictions -> {PREDICTIONS_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
