"""Task F2: train and evaluate a calibrated LinearSVC on the 29-label corpus.

The earlier SVM comparison (0.893) was trained on the 12-label CUAD split,
while the served model is a logistic regression trained on the 29-label
CUAD + LEDGAR corpus (36,670 train rows, 6,617 dev rows). That comparison was
not fair: the model with the better score covers fewer labels.

This script trains a drop-in candidate on the same data and features:

* training rows: combined_clauses.jsonl train + dev (the same rows the served
  artifact was fitted on);
* features: build_contract_vectorizer() (word 1-2 + char 3-5 TF-IDF union);
* estimator: LinearSVC(C=0.5, class_weight=balanced) wrapped in
  CalibratedClassifierCV(method=sigmoid, cv=3), so predict_proba returns a
  calibrated per-class probability;
* threshold: the same suggest_threshold() rule used for the served artifact
  (dev split, target accuracy 0.90, start 0.45).

The candidate artifact is written NEXT TO the served artifact. The served
artifact is not replaced. Selection is a config flag (CLAUSE_MODEL, default
served).

Evaluations:
  1. 12-label CUAD test (1,000 clauses): strict + aligned accuracy, macro-F1;
  2. 29-class combined test (7,175 clauses): accuracy, macro-F1, weighted-F1;
  3. paired McNemar and Wilson intervals vs the served model on both;
  4. threshold table 0.30-0.70: coverage, accuracy on accepted, fallback;
  5. weakest classes (non_compete, warranty, exclusivity) before and after;
  6. latency per clause and fit time;
  7. calibration of the confidence score.

Outputs: results/task-f2-ml/metrics.json, README.md, RECOMMENDATION.md,
svm_29label_12_test_predictions.jsonl, svm_29label_29_test_predictions.jsonl
and backend/ml/models/cuad_clause_model_svm_calibrated.joblib.

Run from backend/:

    .venv/Scripts/python.exe scripts/task_f2_svm_29label.py
"""
from __future__ import annotations

import json
import math
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

import joblib  # noqa: E402
import numpy as np  # noqa: E402
from scipy.stats import chi2  # noqa: E402
from sklearn.calibration import CalibratedClassifierCV  # noqa: E402
from sklearn.metrics import classification_report, f1_score  # noqa: E402
from sklearn.svm import LinearSVC  # noqa: E402

from app.services.ai.ml_contract_type import build_contract_vectorizer  # noqa: E402

ROOT = BACKEND_ROOT.parent
DATASETS = BACKEND_ROOT / "ml" / "datasets"
MODELS = BACKEND_ROOT / "ml" / "models"
REPORTS = BACKEND_ROOT / "ml" / "reports"
COMBINED = DATASETS / "combined_clauses.jsonl"
CUAD = DATASETS / "cuad_clauses.jsonl"
SERVED_MODEL = MODELS / "cuad_clause_model.joblib"
SERVED_PREDICTIONS = REPORTS / "cuad_clause_predictions.jsonl"
CANDIDATE_MODEL = MODELS / "cuad_clause_model_svm_calibrated.joblib"
OUT_DIR = ROOT / "results" / "task-f2-ml"
SEED = 42

BENCHMARK_LABELS = [
    "assignment", "audit_rights", "exclusivity", "governing_law", "insurance",
    "intellectual_property", "limitation_of_liability", "non_compete",
    "non_solicitation", "other", "termination", "warranty",
]
WEAK_CLASSES = ["non_compete", "warranty", "exclusivity"]
THRESHOLDS = [round(0.30 + 0.05 * i, 2) for i in range(9)]  # 0.30 .. 0.70


def read_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def wilson(successes: int, total: int, z: float = 1.96) -> list[float]:
    if total == 0:
        return [0.0, 0.0]
    p = successes / total
    denom = 1.0 + z * z / total
    centre = (p + z * z / (2 * total)) / denom
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denom
    return [round(max(0.0, centre - margin), 4), round(min(1.0, centre + margin), 4)]


def mcnemar(correct_a: np.ndarray, correct_b: np.ndarray) -> dict:
    a_only = int(np.sum(correct_a & ~correct_b))
    b_only = int(np.sum(~correct_a & correct_b))
    if a_only + b_only == 0:
        return {"a_only_correct": a_only, "b_only_correct": b_only,
                "statistic": 0.0, "p_value": 1.0}
    statistic = (abs(b_only - a_only) - 1) ** 2 / (b_only + a_only)
    return {"a_only_correct": a_only, "b_only_correct": b_only,
            "statistic": round(float(statistic), 4),
            "p_value": round(float(chi2.sf(statistic, 1)), 8)}


def metrics_12(gold: list[str], pred: list[str]) -> dict:
    correct = sum(1 for g, p in zip(gold, pred) if g == p)
    return {
        "samples": len(gold),
        "correct": correct,
        "accuracy": round(correct / len(gold), 4),
        "accuracy_ci95": wilson(correct, len(gold)),
        "macro_f1": round(float(f1_score(
            gold, pred, labels=BENCHMARK_LABELS, average="macro", zero_division=0)), 4),
        "weighted_f1": round(float(f1_score(
            gold, pred, labels=BENCHMARK_LABELS, average="weighted", zero_division=0)), 4),
    }


def metrics_29(gold: list[str], pred: list[str], labels: list[str]) -> dict:
    correct = sum(1 for g, p in zip(gold, pred) if g == p)
    return {
        "samples": len(gold),
        "correct": correct,
        "accuracy": round(correct / len(gold), 4),
        "accuracy_ci95": wilson(correct, len(gold)),
        "macro_f1": round(float(f1_score(
            gold, pred, labels=labels, average="macro", zero_division=0)), 4),
        "weighted_f1": round(float(f1_score(
            gold, pred, labels=labels, average="weighted", zero_division=0)), 4),
        "label_count": len(labels),
    }


def sweep(probabilities: np.ndarray, classes: list[str], gold: list[str]) -> list[dict]:
    """Threshold table under both shared acceptance definitions (docs/METRICS.md)."""
    from app.services.ai.metrics import (
        ACCEPTANCE_DEFINITIONS,
        accuracy_on_accepted,
        overall_with_fallback,
    )

    best_index = probabilities.argmax(axis=1)
    raw = [classes[i] for i in best_index]
    confidence = probabilities[np.arange(len(gold)), best_index].tolist()
    rows = []
    for t in THRESHOLDS:
        lab = accuracy_on_accepted(gold, raw, confidence, t, "label_and_probability", BENCHMARK_LABELS)
        lab_all = overall_with_fallback(gold, raw, confidence, t, "label_and_probability", BENCHMARK_LABELS)
        bench = accuracy_on_accepted(gold, raw, confidence, t, "benchmark_labels_with_probability", BENCHMARK_LABELS)
        bench_all = overall_with_fallback(gold, raw, confidence, t, "benchmark_labels_with_probability", BENCHMARK_LABELS)
        prob_only = overall_with_fallback(gold, raw, confidence, t, "probability_only")
        rows.append({
            "threshold": t,
            "coverage": bench["coverage"],
            "coverage_label_and_probability": lab["coverage"],
            "coverage_benchmark_labels_with_probability": bench["coverage"],
            "coverage_probability_only": prob_only["coverage"],
            "accepted": bench["accepted"],
            "accepted_probability_only": prob_only["accepted"],
            "accuracy_on_accepted": bench["accuracy_on_accepted"],
            "accuracy_on_accepted_label_and_probability": lab["accuracy_on_accepted"],
            "accuracy_on_accepted_probability_only": prob_only["accuracy_on_accepted"],
            "overall_accuracy_with_fallback": bench_all["overall_accuracy_with_fallback"],
            "overall_accuracy_with_fallback_label_and_probability": lab_all["overall_accuracy_with_fallback"],
            "overall_accuracy_with_fallback_probability_only": prob_only["overall_accuracy_with_fallback"],
            "strict_top1_accuracy": round(
                sum(1 for g, p in zip(gold, raw) if g == p) / len(gold), 4),
            "definitions": ACCEPTANCE_DEFINITIONS,
        })
    return rows


def suggest_threshold(probs: np.ndarray, true_labels: list[str], classes,
                      target: float = 0.90) -> dict:
    """Same rule as train_combined_clause_model.suggest_threshold."""
    confidence = probs.max(axis=1)
    predicted = np.array([str(classes[i]) for i in probs.argmax(axis=1)])
    actual = np.array(true_labels)
    curve = []
    for step in range(45, 96, 5):
        threshold = step / 100.0
        mask = confidence >= threshold
        if mask.sum() < 150:
            continue
        curve.append({
            "threshold": threshold,
            "coverage": round(float(mask.mean()), 4),
            "accuracy": round(float((predicted[mask] == actual[mask]).mean()), 4),
            "accepted": int(mask.sum()),
        })
    chosen = next((item for item in curve if item["accuracy"] >= target), None)
    if chosen is None and curve:
        chosen = max(curve, key=lambda item: (item["accuracy"], item["coverage"]))
    chosen = chosen or {"threshold": 0.5, "coverage": 0.0, "accuracy": None, "accepted": 0}
    return {**chosen, "target_accuracy": target, "curve": curve}


def calibration_summary(probs: np.ndarray, gold: list[str], classes: list[str],
                        bins: int = 10) -> dict:
    """Top-1 confidence vs empirical correctness (ECE, Brier)."""
    best = probs.argmax(axis=1)
    conf = probs[np.arange(len(gold)), best]
    correct = np.array([str(classes[i]) == g for i, g in zip(best, gold)], dtype=float)
    ece = 0.0
    table = []
    edges = np.linspace(0.0, 1.0, bins + 1)
    for lo, hi in zip(edges[:-1], edges[1:]):
        if lo == 0.0:
            mask = (conf >= lo) & (conf <= hi)
        else:
            mask = (conf > lo) & (conf <= hi)
        count = int(mask.sum())
        if count == 0:
            table.append({"range": [round(float(lo), 2), round(float(hi), 2)],
                          "count": 0, "mean_confidence": None, "accuracy": None})
            continue
        mean_conf = float(conf[mask].mean())
        acc = float(correct[mask].mean())
        ece += (count / len(gold)) * abs(acc - mean_conf)
        table.append({"range": [round(float(lo), 2), round(float(hi), 2)],
                      "count": count, "mean_confidence": round(mean_conf, 4),
                      "accuracy": round(acc, 4)})
    return {
        "bins": table,
        "ece_10bin": round(float(ece), 4),
        "brier_top1": round(float(np.mean((conf - correct) ** 2)), 4),
        "mean_confidence": round(float(conf.mean()), 4),
        "top1_accuracy": round(float(correct.mean()), 4),
        "mean_confidence_correct": round(float(conf[correct == 1].mean()), 4)
        if (correct == 1).any() else None,
        "mean_confidence_wrong": round(float(conf[correct == 0].mean()), 4)
        if (correct == 0).any() else None,
    }


def latency_ms(vectorizer, model, texts: list[str], repeats: int = 1) -> dict:
    """Median single-clause latency (transform + predict_proba + argmax)."""
    per_clause = []
    for _ in range(repeats):
        for text in texts:
            t0 = time.perf_counter()
            matrix = vectorizer.transform([text])
            probs = model.predict_proba(matrix)[0]
            _ = int(probs.argmax())
            per_clause.append((time.perf_counter() - t0) * 1000.0)
    started = time.perf_counter()
    matrix = vectorizer.transform(texts)
    model.predict_proba(matrix)
    batch_ms = (time.perf_counter() - started) * 1000.0 / len(texts)
    return {
        "median_ms_per_clause": round(float(np.median(per_clause)), 4),
        "p95_ms_per_clause": round(float(np.percentile(per_clause, 95)), 4),
        "batch_ms_per_clause": round(batch_ms, 4),
        "clauses_timed": len(per_clause),
    }


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    combined = read_jsonl(COMBINED)
    train_rows = [r for r in combined if r["split"] in ("train", "dev")]
    dev_rows = [r for r in combined if r["split"] == "dev"]
    test_rows = [r for r in combined if r["split"] == "test"]
    cuad_rows = read_jsonl(CUAD)
    cuad_test = [r for r in cuad_rows if r["split"] == "test"]
    assert len(test_rows) == 7175, len(test_rows)
    assert len(cuad_test) == 1000, len(cuad_test)
    print(f"combined: {len(train_rows)} train+dev, {len(dev_rows)} dev, {len(test_rows)} test")

    served = joblib.load(SERVED_MODEL)
    served_labels = [str(c) for c in served["model"].classes_]
    assert len(served_labels) == 29, len(served_labels)
    test_labels = [r["label"] for r in test_rows]
    test_texts = [r["text"] for r in test_rows]
    cuad_gold = [r["label"] for r in cuad_test]
    cuad_texts = [r["text"] for r in cuad_test]

    # --- served model on both test sets (recomputed here) -------------------
    served_X29 = served["vectorizer"].transform(test_texts)
    served_probs29 = served["model"].predict_proba(served_X29)
    served_classes = [str(c) for c in served["model"].classes_]
    served_pred29 = [served_classes[i] for i in served_probs29.argmax(axis=1)]
    served_metrics29 = metrics_29(test_labels, served_pred29, served_labels)
    print("served 29-class:", served_metrics29["accuracy"], served_metrics29["macro_f1"])
    assert abs(served_metrics29["accuracy"] - 0.9098) < 1e-4, served_metrics29["accuracy"]

    served_X12 = served["vectorizer"].transform(cuad_texts)
    served_probs12 = served["model"].predict_proba(served_X12)
    served_pred12 = [served_classes[i] for i in served_probs12.argmax(axis=1)]
    # Must equal the saved per-row prediction file (alignment check).
    saved = read_jsonl(SERVED_PREDICTIONS)
    assert [r["label"] for r in saved] == cuad_gold
    assert [r["improved_prediction"] for r in saved] == served_pred12, \
        "served artifact predictions differ from saved predictions"
    served_strict = metrics_12(cuad_gold, served_pred12)
    served_aligned_pred = [p if p in BENCHMARK_LABELS else "other" for p in served_pred12]
    served_aligned = metrics_12(cuad_gold, served_aligned_pred)
    assert served_strict["accuracy"] == 0.799, served_strict["accuracy"]
    assert served_aligned["accuracy"] == 0.859, served_aligned["accuracy"]

    # --- train candidate ----------------------------------------------------
    train_texts = [r["text"] for r in train_rows]
    train_gold = [r["label"] for r in train_rows]
    print(f"fitting candidate on {len(train_texts)} rows ...")
    fit_started = time.perf_counter()
    vectorizer = build_contract_vectorizer()
    X_fit = vectorizer.fit_transform(train_texts)
    base = LinearSVC(C=0.5, class_weight="balanced", random_state=SEED, max_iter=5000)
    calibrated = CalibratedClassifierCV(base, method="sigmoid", cv=3)
    calibrated.fit(X_fit, train_gold)
    fit_seconds = time.perf_counter() - fit_started
    candidate_labels = [str(c) for c in calibrated.classes_]
    assert candidate_labels == served_labels, (candidate_labels, served_labels)
    print(f"fit done in {fit_seconds:.1f} s")

    X_dev = vectorizer.transform([r["text"] for r in dev_rows])
    dev_gold = [r["label"] for r in dev_rows]
    threshold_info = suggest_threshold(
        calibrated.predict_proba(X_dev), dev_gold, calibrated.classes_)
    threshold = float(threshold_info["threshold"])
    print("candidate threshold:", threshold, "dev accuracy at threshold:",
          threshold_info.get("accuracy"))

    # --- 29-class test ------------------------------------------------------
    cand_probs29 = calibrated.predict_proba(vectorizer.transform(test_texts))
    cand_pred29 = [candidate_labels[i] for i in cand_probs29.argmax(axis=1)]
    cand_metrics29 = metrics_29(test_labels, cand_pred29, served_labels)
    print("candidate 29-class:", cand_metrics29["accuracy"], cand_metrics29["macro_f1"])
    corr_served29 = np.array([g == p for g, p in zip(test_labels, served_pred29)])
    corr_cand29 = np.array([g == p for g, p in zip(test_labels, cand_pred29)])
    mcnemar29 = mcnemar(corr_served29, corr_cand29)

    # --- 12-label CUAD test -------------------------------------------------
    cand_probs12 = calibrated.predict_proba(vectorizer.transform(cuad_texts))
    cand_pred12 = [candidate_labels[i] for i in cand_probs12.argmax(axis=1)]
    cand_strict = metrics_12(cuad_gold, cand_pred12)
    cand_aligned_pred = [p if p in BENCHMARK_LABELS else "other" for p in cand_pred12]
    cand_aligned = metrics_12(cuad_gold, cand_aligned_pred)
    print("candidate 12-label strict:", cand_strict["accuracy"],
          "aligned:", cand_aligned["accuracy"], "macro-F1:", cand_strict["macro_f1"])
    corr_served12 = np.array([g == p for g, p in zip(cuad_gold, served_pred12)])
    corr_cand12 = np.array([g == p for g, p in zip(cuad_gold, cand_pred12)])
    mcnemar12_strict = mcnemar(corr_served12, corr_cand12)
    corr_served_align = np.array([g == p for g, p in zip(cuad_gold, served_aligned_pred)])
    corr_cand_align = np.array([g == p for g, p in zip(cuad_gold, cand_aligned_pred)])
    mcnemar12_aligned = mcnemar(corr_served_align, corr_cand_align)

    # --- threshold tables ---------------------------------------------------
    cand_sweep = sweep(cand_probs12, candidate_labels, cuad_gold)
    served_sweep = sweep(served_probs12, served_classes, cuad_gold)

    # --- weakest classes before and after -----------------------------------
    def per_class(gold, pred):
        report = classification_report(
            gold, pred, labels=WEAK_CLASSES, output_dict=True, zero_division=0)
        return {
            label: {
                "precision": round(float(report[label]["precision"]), 4),
                "recall": round(float(report[label]["recall"]), 4),
                "f1": round(float(report[label]["f1-score"]), 4),
                "support": int(report[label]["support"]),
            }
            for label in WEAK_CLASSES
        }

    weak_before_after = {
        "before_served": per_class(cuad_gold, served_pred12),
        "after_candidate": per_class(cuad_gold, cand_pred12),
        "served_confusion_for_weak": {
            label: Counter(p for g, p in zip(cuad_gold, served_pred12) if g == label).most_common(5)
            for label in WEAK_CLASSES
        },
        "candidate_confusion_for_weak": {
            label: Counter(p for g, p in zip(cuad_gold, cand_pred12) if g == label).most_common(5)
            for label in WEAK_CLASSES
        },
    }

    # --- latency ------------------------------------------------------------
    served_latency = latency_ms(served["vectorizer"], served["model"], cuad_texts)
    cand_latency = latency_ms(vectorizer, calibrated, cuad_texts)
    print("latency served/candidate median ms:",
          served_latency["median_ms_per_clause"], cand_latency["median_ms_per_clause"])

    # --- calibration --------------------------------------------------------
    served_calibration = calibration_summary(served_probs12, cuad_gold, served_classes)
    cand_calibration = calibration_summary(cand_probs12, cuad_gold, candidate_labels)
    served_cal29 = calibration_summary(served_probs29, test_labels, served_classes)
    cand_cal29 = calibration_summary(cand_probs29, test_labels, candidate_labels)

    # --- save candidate artifact next to the served artifact ----------------
    artifact = {
        "version": "combined-clause-svm-calibrated-v1",
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "dataset": {
            "path": str(COMBINED),
            "train": len(train_rows),
            "dev": len(dev_rows),
            "test": len(test_rows),
            "labels": candidate_labels,
            "sources": "CUAD v1 + LEDGAR (same rows as the served artifact)",
        },
        "chosen_model": "linearsvc_c0.5_balanced_sigmoid_cv3",
        "vectorizer": vectorizer,
        "model": calibrated,
        "labels": candidate_labels,
        "other_label": "other",
        "threshold": threshold,
        "metrics": {
            "test_29": {k: v for k, v in cand_metrics29.items()},
            "test_12_strict": cand_strict,
            "test_12_aligned": cand_aligned,
            "threshold_selection": threshold_info,
        },
    }
    CANDIDATE_MODEL.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(artifact, CANDIDATE_MODEL, compress=3)
    print(f"wrote candidate artifact {CANDIDATE_MODEL}")

    # --- per-row predictions for audit --------------------------------------
    with (OUT_DIR / "svm_29label_12_test_predictions.jsonl").open("w", encoding="utf-8") as fh:
        for i, row in enumerate(cuad_test):
            fh.write(json.dumps({
                "index": i, "label": row["label"],
                "served_prediction": served_pred12[i],
                "candidate_prediction": cand_pred12[i],
                "candidate_confidence": round(float(cand_probs12[i].max()), 6),
            }, ensure_ascii=False) + "\n")
    with (OUT_DIR / "svm_29label_29_test_predictions.jsonl").open("w", encoding="utf-8") as fh:
        for i, row in enumerate(test_rows):
            fh.write(json.dumps({
                "index": i, "label": row["label"], "source": row.get("source"),
                "served_prediction": served_pred29[i],
                "candidate_prediction": cand_pred29[i],
                "candidate_confidence": round(float(cand_probs29[i].max()), 6),
            }, ensure_ascii=False) + "\n")

    at_threshold = {
        "candidate": next((r for r in cand_sweep if r["threshold"] == 0.45), None),
        "served": next((r for r in served_sweep if r["threshold"] == 0.45), None),
        "artifact_threshold": threshold,
    }
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "seed": SEED,
        "training_rows": len(train_rows),
        "dev_rows": len(dev_rows),
        "test_rows": len(test_rows),
        "test_12_rows": len(cuad_test),
        "candidate": {
            "estimator": "LinearSVC(C=0.5, class_weight='balanced', random_state=42, "
                         "max_iter=5000) in CalibratedClassifierCV(method='sigmoid', cv=3)",
            "features": "build_contract_vectorizer(): word (1,2) + char_wb (3,5) TF-IDF union",
            "labels": len(candidate_labels),
            "fit_seconds": round(fit_seconds, 2),
            "threshold": threshold,
            "threshold_dev_curve": threshold_info.get("curve"),
            "artifact_path": str(CANDIDATE_MODEL),
        },
        "served": {
            "artifact_path": str(SERVED_MODEL),
            "model": served.get("chosen_model"),
            "version": served.get("version"),
            "threshold": served.get("threshold"),
            "labels": len(served_labels),
        },
        "metrics_29_class": {
            "served": served_metrics29,
            "candidate": cand_metrics29,
            "mcnemar_candidate_vs_served": mcnemar29,
        },
        "metrics_12_label_cuad_test": {
            "served_strict": served_strict,
            "served_aligned": served_aligned,
            "candidate_strict": cand_strict,
            "candidate_aligned": cand_aligned,
            "mcnemar_strict_candidate_vs_served": mcnemar12_strict,
            "mcnemar_aligned_candidate_vs_served": mcnemar12_aligned,
        },
        "threshold_table": {
            "definition": "accepted = predicted label in the 12 benchmark labels and "
                          "confidence >= threshold; fallback = 'other'",
            "candidate": cand_sweep,
            "served": served_sweep,
            "at_0.45": at_threshold,
        },
        "weakest_classes": weak_before_after,
        "latency": {
            "served": served_latency,
            "candidate": cand_latency,
            "fit_seconds": round(fit_seconds, 2),
            "note": "single-clause median on the 1,000 CUAD test clauses, CPU, includes "
                    "vectorizer.transform + predict_proba + argmax",
        },
        "calibration": {
            "12_label_test": {
                "served": served_calibration,
                "candidate": cand_calibration,
            },
            "29_class_test": {
                "served": served_cal29,
                "candidate": cand_cal29,
            },
            "what_the_score_means": (
                "For the served logistic regression, predict_proba is the softmax "
                "probability of the class. For the candidate LinearSVC, the raw "
                "decision_function margin is not a probability; sigmoid (Platt) "
                "calibration inside cross-validated folds (cv=3) maps it to a "
                "per-class probability. The engine uses argmax and the max "
                "probability as confidence. The tables above show the empirical "
                "correctness of that confidence (ECE/Brier), so a threshold such as "
                "0.45 has a measured meaning."
            ),
        },
    }
    (OUT_DIR / "metrics.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"wrote {OUT_DIR / 'metrics.json'}")

    # --- README -------------------------------------------------------------
    wb = weak_before_after
    lines = [
        "# Task F2 - calibrated LinearSVC on the 29-label corpus",
        "",
        f"Generated: {report['generated_at']}  ",
        "Command: `.venv/Scripts/python.exe scripts/task_f2_svm_29label.py`  ",
        "Raw output: `results/task-f2-ml/metrics.json`  ",
        f"Candidate artifact: `{CANDIDATE_MODEL.name}` (served artifact not replaced)",
        "",
        "## Fair comparison on the 29-class combined test (7,175 clauses)",
        "",
        "| Model | Accuracy | Wilson 95% CI | Macro-F1 | Weighted-F1 |",
        "|---|---|---|---|---|",
        f"| served LR (29 labels) | {served_metrics29['accuracy']:.3f} | "
        f"{served_metrics29['accuracy_ci95'][0]:.3f}-{served_metrics29['accuracy_ci95'][1]:.3f} | "
        f"{served_metrics29['macro_f1']:.3f} | {served_metrics29['weighted_f1']:.3f} |",
        f"| calibrated SVM (29 labels) | {cand_metrics29['accuracy']:.3f} | "
        f"{cand_metrics29['accuracy_ci95'][0]:.3f}-{cand_metrics29['accuracy_ci95'][1]:.3f} | "
        f"{cand_metrics29['macro_f1']:.3f} | {cand_metrics29['weighted_f1']:.3f} |",
        "",
        f"Paired McNemar: served only correct {mcnemar29['a_only_correct']}, "
        f"candidate only correct {mcnemar29['b_only_correct']}, statistic {mcnemar29['statistic']}, "
        f"p = {mcnemar29['p_value']}.",
        "",
        "## 12-label CUAD test (1,000 clauses)",
        "",
        "| Model | Protocol | Accuracy | Wilson 95% CI | Macro-F1 |",
        "|---|---|---|---|---|",
        f"| served LR (29 labels) | strict | {served_strict['accuracy']:.3f} | "
        f"{served_strict['accuracy_ci95'][0]:.3f}-{served_strict['accuracy_ci95'][1]:.3f} | "
        f"{served_strict['macro_f1']:.3f} |",
        f"| served LR (29 labels) | aligned | {served_aligned['accuracy']:.3f} | "
        f"{served_aligned['accuracy_ci95'][0]:.3f}-{served_aligned['accuracy_ci95'][1]:.3f} | "
        f"{served_aligned['macro_f1']:.3f} |",
        f"| calibrated SVM (29 labels) | strict | {cand_strict['accuracy']:.3f} | "
        f"{cand_strict['accuracy_ci95'][0]:.3f}-{cand_strict['accuracy_ci95'][1]:.3f} | "
        f"{cand_strict['macro_f1']:.3f} |",
        f"| calibrated SVM (29 labels) | aligned | {cand_aligned['accuracy']:.3f} | "
        f"{cand_aligned['accuracy_ci95'][0]:.3f}-{cand_aligned['accuracy_ci95'][1]:.3f} | "
        f"{cand_aligned['macro_f1']:.3f} |",
        "",
        f"McNemar strict candidate vs served: served only {mcnemar12_strict['a_only_correct']}, "
        f"candidate only {mcnemar12_strict['b_only_correct']}, p = {mcnemar12_strict['p_value']}.",
        f"McNemar aligned candidate vs served: served only {mcnemar12_aligned['a_only_correct']}, "
        f"candidate only {mcnemar12_aligned['b_only_correct']}, p = {mcnemar12_aligned['p_value']}.",
        "",
        "## Threshold table (12-label test)",
        "",
        "| Threshold | Model | Coverage | Accuracy on accepted | Fallback overall | Strict top-1 |",
        "|---|---|---|---|---|---|",
    ]
    for t in THRESHOLDS:
        for name, rows_list in (("served", served_sweep), ("SVM", cand_sweep)):
            r = next(x for x in rows_list if x["threshold"] == t)
            acc_ok = r["accuracy_on_accepted"]
            lines.append(
                f"| {t:.2f} | {name} | {r['coverage']:.3f} | "
                f"{acc_ok:.3f} | {r['overall_accuracy_with_fallback']:.3f} | "
                f"{r['strict_top1_accuracy']:.3f} |")
    lines += [
        "",
        "## Weakest classes (12-label test)",
        "",
        "| Class | Support | Served P / R / F1 | SVM P / R / F1 |",
        "|---|---|---|---|",
    ]
    for label in WEAK_CLASSES:
        b = wb["before_served"][label]
        a = wb["after_candidate"][label]
        lines.append(
            f"| {label} | {b['support']} | {b['precision']:.3f} / {b['recall']:.3f} / "
            f"{b['f1']:.3f} | {a['precision']:.3f} / {a['recall']:.3f} / {a['f1']:.3f} |")
    lines += [
        "",
        "## Latency and fit time",
        "",
        f"- Fit time (29-label corpus, {len(train_rows)} rows, CPU): **{fit_seconds:.1f} s**.",
        f"- Served median per clause: {served_latency['median_ms_per_clause']:.3f} ms "
        f"(batch {served_latency['batch_ms_per_clause']:.3f} ms/clause).",
        f"- Candidate median per clause: {cand_latency['median_ms_per_clause']:.3f} ms "
        f"(batch {cand_latency['batch_ms_per_clause']:.3f} ms/clause).",
        "",
        "## Confidence score and calibration (12-label test)",
        "",
        "| Model | Mean confidence | Mean conf. correct | Mean conf. wrong | ECE (10 bins) | Brier |",
        "|---|---|---|---|---|---|",
        f"| served LR | {served_calibration['mean_confidence']:.3f} | "
        f"{served_calibration['mean_confidence_correct']:.3f} | "
        f"{served_calibration['mean_confidence_wrong']:.3f} | "
        f"{served_calibration['ece_10bin']:.3f} | {served_calibration['brier_top1']:.3f} |",
        f"| calibrated SVM | {cand_calibration['mean_confidence']:.3f} | "
        f"{cand_calibration['mean_confidence_correct']:.3f} | "
        f"{cand_calibration['mean_confidence_wrong']:.3f} | "
        f"{cand_calibration['ece_10bin']:.3f} | {cand_calibration['brier_top1']:.3f} |",
        "",
        report["calibration"]["what_the_score_means"],
        "",
        "## Files",
        "",
        "- `metrics.json` - all numbers above plus per-bin calibration tables.",
        "- `svm_29label_12_test_predictions.jsonl` - per-row predictions, 1,000 rows.",
        "- `svm_29label_29_test_predictions.jsonl` - per-row predictions, 7,175 rows.",
        "- `README.md`, `RECOMMENDATION.md`.",
        "",
    ]
    (OUT_DIR / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    # --- recommendation -----------------------------------------------------
    winner_29 = "candidate" if cand_metrics29["accuracy"] > served_metrics29["accuracy"] else "served"
    winner_12 = "candidate" if cand_strict["accuracy"] > served_strict["accuracy"] else "served"
    rec_lines = [
        "# RECOMMENDATION - CLAUSE_MODEL switch (Task F2)",
        "",
        f"Generated: {report['generated_at']}",
        "",
        "## Numbers",
        "",
        f"- 29-class combined test (7,175): served {served_metrics29['accuracy']:.3f} "
        f"(macro-F1 {served_metrics29['macro_f1']:.3f}) vs calibrated SVM "
        f"{cand_metrics29['accuracy']:.3f} (macro-F1 {cand_metrics29['macro_f1']:.3f}). "
        f"McNemar p = {mcnemar29['p_value']}.",
        f"- 12-label CUAD test (1,000), strict: served {served_strict['accuracy']:.3f} "
        f"(macro-F1 {served_strict['macro_f1']:.3f}) vs SVM {cand_strict['accuracy']:.3f} "
        f"(macro-F1 {cand_strict['macro_f1']:.3f}). McNemar p = {mcnemar12_strict['p_value']}.",
        f"- 12-label CUAD test (1,000), aligned: served {served_aligned['accuracy']:.3f} "
        f"vs SVM {cand_aligned['accuracy']:.3f}. McNemar p = {mcnemar12_aligned['p_value']}.",
        f"- Weakest classes (F1, served -> SVM): non_compete "
        f"{wb['before_served']['non_compete']['f1']:.3f} -> {wb['after_candidate']['non_compete']['f1']:.3f}; "
        f"warranty {wb['before_served']['warranty']['f1']:.3f} -> {wb['after_candidate']['warranty']['f1']:.3f}; "
        f"exclusivity {wb['before_served']['exclusivity']['f1']:.3f} -> {wb['after_candidate']['exclusivity']['f1']:.3f}.",
        f"- Latency (median ms/clause): served {served_latency['median_ms_per_clause']:.3f}, "
        f"SVM {cand_latency['median_ms_per_clause']:.3f}. Fit time {fit_seconds:.1f} s (CPU).",
        f"- Threshold {threshold:.2f}: candidate coverage "
        f"{next(r for r in cand_sweep if r['threshold'] == 0.45)['coverage']:.3f}, "
        f"accuracy on accepted "
        f"{next(r for r in cand_sweep if r['threshold'] == 0.45)['accuracy_on_accepted']:.3f}, "
        f"fallback overall "
        f"{next(r for r in cand_sweep if r['threshold'] == 0.45)['overall_accuracy_with_fallback']:.3f}.",
        "",
        "## Recommendation",
        "",
    ]
    if winner_29 == "candidate" and winner_12 == "candidate":
        rec_lines += [
            "**Switch** to the calibrated SVM candidate by setting `CLAUSE_MODEL=svm_calibrated`,"
            " after a short review of the weak-class shifts above.",
            "",
            "The candidate now covers the same 29 labels and the same test rows as the served"
            " model, so the comparison is fair. It beats the served LR on both protocols."
            " The default stays `served` until the owner confirms the switch; the candidate"
            " artifact sits beside the served artifact and no code path uses it unless"
            " `CLAUSE_MODEL=svm_calibrated` is set.",
            "",
            "What would be lost if the answer is no: the stronger 29-label accuracy and"
            " macro-F1 above, and the paper would have to keep describing the served"
            " model as the honest weak point (0.799 strict 12-label).",
        ]
    else:
        rec_lines += [
            "**Do not switch yet.** The fair 29-label comparison does not show the candidate"
            " winning on both protocols. Keep `CLAUSE_MODEL=served` and report the measured"
            " numbers honestly.",
            "",
            "What is lost if the answer is no: the candidate's gains on the weaker protocol"
            " (see table), which do not justify replacing the served artifact.",
        ]
    rec_lines += [
        "",
        "## Limits",
        "",
        "- The candidate is trained on the same combined CUAD + LEDGAR data; there is no new"
        " external data and no new dependency.",
        "- `CalibratedClassifierCV(cv=3)` calibrates scores by cross-validated sigmoid"
        " (Platt) scaling; the confidence is a calibrated probability, not a guarantee of"
        " correctness. See the calibration tables in `metrics.json`.",
        "- The threshold and the fallback rule are unchanged; `uncertain, send to human`"
        " behaves as before (tested in `backend/tests/test_clause_model_switch.py`).",
        "- The served artifact is untouched; selection is `CLAUSE_MODEL` (default `served`).",
        "",
    ]
    (OUT_DIR / "RECOMMENDATION.md").write_text("\n".join(rec_lines) + "\n", encoding="utf-8")
    print(f"wrote {OUT_DIR / 'README.md'} and RECOMMENDATION.md")
    print("done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
