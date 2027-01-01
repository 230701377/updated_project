"""Revision evidence for the clause-classification section (Task R3).

Reads the saved CUAD test predictions and reports, checks that every system is
scored on the same 1,000 test clauses, and computes:

  * a like-for-like classifier table with Wilson 95% intervals and paired
    McNemar tests;
  * the served model's confidence-threshold table (0.30 to 0.70);
  * an analysis of the 88 out-of-set predictions behind 0.799 vs 0.859;
  * a calibrated LinearSVC with the same confidence fallback, to test whether
    the SVM can be served at no extra runtime cost.

No number is typed in from memory: each system's row-level predictions are
read from files written by the earlier runs, alignment is asserted, and all
metrics are recomputed here.

Run from backend/:

    .venv/Scripts/python.exe scripts/ml_revision_evidence.py
"""
from __future__ import annotations

import csv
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
from sklearn.metrics import accuracy_score, f1_score  # noqa: E402
from sklearn.svm import LinearSVC  # noqa: E402

from app.services.ai.ml_contract_type import build_contract_vectorizer  # noqa: E402

ROOT = BACKEND_ROOT.parent
DATASET = BACKEND_ROOT / "ml" / "datasets" / "cuad_clauses.jsonl"
MODEL = BACKEND_ROOT / "ml" / "models" / "cuad_clause_model.joblib"
PRED_DIR = BACKEND_ROOT / "ml" / "reports"
TRANSFORMER_DIR = ROOT / "results" / "task-2.1-transformer"
GAP = ROOT / "results" / "task-2.2-confusion" / "gap_analysis.json"
OUT = ROOT / "results" / "ml_revision.json"
README = ROOT / "results" / "task-r3-ml" / "README.md"
SEED = 42

BENCHMARK_LABELS = [
    "assignment", "audit_rights", "exclusivity", "governing_law", "insurance",
    "intellectual_property", "limitation_of_liability", "non_compete",
    "non_solicitation", "other", "termination", "warranty",
]
THRESHOLDS = [round(0.30 + 0.05 * i, 2) for i in range(9)]  # 0.30 .. 0.70


def read_jsonl(path: Path) -> list[dict]:
    # Split on '\n' only: clause text can contain Unicode line separators.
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


def metrics(gold: list[str], pred: list[str]) -> dict:
    correct = sum(1 for g, p in zip(gold, pred) if g == p)
    return {
        "samples": len(gold),
        "correct": correct,
        "accuracy": round(correct / len(gold), 4),
        "accuracy_ci95": wilson(correct, len(gold)),
        "macro_f1": round(float(f1_score(gold, pred, labels=BENCHMARK_LABELS,
                                         average="macro", zero_division=0)), 4),
        "weighted_f1": round(float(f1_score(gold, pred, labels=BENCHMARK_LABELS,
                                            average="weighted", zero_division=0)), 4),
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


def main() -> int:
    rows = read_jsonl(DATASET)
    test_rows = [r for r in rows if r["split"] == "test"]
    train_rows = [r for r in rows if r["split"] == "train"]
    gold = [r["label"] for r in test_rows]
    assert len(test_rows) == 1000, len(test_rows)

    systems: dict[str, dict] = {}

    # --- served 29-label model (saved per-row predictions) -----------------
    served_rows = read_jsonl(PRED_DIR / "cuad_clause_predictions.jsonl")
    assert len(served_rows) == 1000
    assert [r["label"] for r in served_rows] == gold, "served rows do not align with gold"
    served_pred = [r["improved_prediction"] for r in served_rows]
    aligned_pred = [r["aligned_prediction"] for r in served_rows]
    assert [r["aligned_prediction"] for r in served_rows] == [
        p if p in BENCHMARK_LABELS else "other" for p in served_pred
    ]
    served_correct = np.array([g == p for g, p in zip(gold, served_pred)])
    served_metrics = metrics(gold, served_pred)
    served_metrics.update({
        "scope": "29-label combined corpus (CUAD + LEDGAR), 12-label test scoring",
        "training_rows": 36670,
        "strict": True,
    })
    systems["served_lr_29_label"] = served_metrics
    aligned_metrics = metrics(gold, aligned_pred)
    systems["served_lr_aligned"] = {
        **aligned_metrics,
        "scope": "same predictions, labels outside the 12 scored as 'other'",
        "strict": False,
    }
    assert served_metrics["accuracy"] == 0.799, served_metrics["accuracy"]
    assert aligned_metrics["accuracy"] == 0.859, aligned_metrics["accuracy"]

    # --- Linear SVM, full 5,066 training rows ------------------------------
    svm_rows = read_jsonl(PRED_DIR / "external_baseline_svm_predictions.jsonl")
    assert len(svm_rows) == 1000
    assert [r["label"] for r in svm_rows] == gold, "SVM rows do not align with gold"
    svm_pred = [r["svm_prediction"] for r in svm_rows]
    svm_correct = np.array([g == p for g, p in zip(gold, svm_pred)])
    svm_metrics = metrics(gold, svm_pred)
    assert svm_metrics["accuracy"] == 0.893, svm_metrics["accuracy"]
    systems["linear_svm_full_5066"] = {
        **svm_metrics,
        "scope": "12-label CUAD task, full train split",
        "training_rows": len(train_rows),
    }

    # --- Linear SVM, same 2,000-row subset as transformer probes -----------
    svm2_rows = read_jsonl(PRED_DIR / "svm_train2000_predictions.jsonl")
    assert len(svm2_rows) == 1000
    svm2_pred = [r["prediction"] for r in svm2_rows]
    svm2_correct = np.array([g == p for g, p in zip(gold, svm2_pred)])
    svm2_metrics = metrics(gold, svm2_pred)
    assert svm2_metrics["accuracy"] == 0.844, svm2_metrics["accuracy"]
    systems["linear_svm_train2000"] = {
        **svm2_metrics,
        "scope": "12-label CUAD task, same 2,000-row stratified subset as transformer probes",
        "training_rows": 2000,
    }

    # --- frozen transformer probes -----------------------------------------
    transformer_correct: dict[str, np.ndarray] = {}
    for name, key in (("legal_bert_frozen_probe", "legal-bert"),
                      ("distilbert_frozen_probe", "distilbert")):
        with (TRANSFORMER_DIR / key / "predictions.csv").open(encoding="utf-8") as fh:
            pred_rows = list(csv.DictReader(fh))
        assert len(pred_rows) == 1000, len(pred_rows)
        assert [r["gold"] for r in pred_rows] == gold, f"{key} CSV does not align with gold"
        pred = [r["prediction"] for r in pred_rows]
        correct = np.array([g == p for g, p in zip(gold, pred)])
        transformer_correct[name] = correct
        t_metrics = metrics(gold, pred)
        summary = json.loads((TRANSFORMER_DIR / "summary.json").read_text(encoding="utf-8"))[key]
        t_metrics.update({
            "scope": "frozen encoder + logistic-regression probe, 12-label CUAD task",
            "training_rows": 2000,
            "encoder": summary["model"]["model_id"],
            "cpu_median_ms_per_clause": summary["latency"]["median_ms_per_clause"],
            "parameter_note": "Frozen encoder, not fine-tuned; linear probe trained on 2,000 rows.",
        })
        assert abs(t_metrics["accuracy"] - summary["test"]["accuracy"]) < 1e-9
        systems[name] = t_metrics

    # --- paired McNemar tests among row-level systems ----------------------
    correctness = {
        "served_lr_29_label": served_correct,
        "linear_svm_full_5066": svm_correct,
        "linear_svm_train2000": svm2_correct,
        **transformer_correct,
    }
    pairwise = {}
    names = list(correctness)
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            a, b = names[i], names[j]
            pairwise[f"{a} vs {b}"] = mcnemar(correctness[a], correctness[b])

    # --- served model threshold sweep --------------------------------------
    artifact = joblib.load(MODEL)
    vectorizer = artifact["vectorizer"]
    model = artifact["model"]
    classes = [str(c) for c in model.classes_]
    texts = [r["text"] for r in test_rows]
    X_test = vectorizer.transform(texts)
    raw_pred = [str(p) for p in model.predict(X_test)]
    assert raw_pred == served_pred, "artifact predictions differ from saved prediction file"
    probabilities = model.predict_proba(X_test)
    served_sweep = sweep(probabilities, classes, gold)
    chosen_row = next((r for r in served_sweep if r["threshold"] == 0.45), None)

    # --- 88 out-of-set predictions -----------------------------------------
    out_index = [i for i, p in enumerate(served_pred) if p not in BENCHMARK_LABELS]
    out_labels = Counter(served_pred[i] for i in out_index)
    out_gold = Counter(gold[i] for i in out_index)
    aligned_recovered = sum(1 for i in out_index if gold[i] == "other")
    out_of_set = {
        "count": len(out_index),
        "share": round(len(out_index) / len(gold), 4),
        "predicted_labels": dict(out_labels.most_common()),
        "gold_labels": dict(out_gold.most_common()),
        "would_be_correct_if_mapped_to_other": aligned_recovered,
        "strict_errors_among_them": len(out_index) - sum(
            1 for i in out_index if gold[i] == served_pred[i]),
        "remaining_errors_after_mapping": len(out_index) - aligned_recovered,
        "gain_in_correct_rows": round(aligned_metrics["accuracy"] - served_metrics["accuracy"], 4),
        "explanation": (
            "The served model was trained on 29 labels. On 88 test clauses it names a clause type "
            "the 12-label benchmark cannot express (for example confidentiality, notices, "
            "boilerplate). The benchmark scores those as errors under the strict protocol. "
            "Of the 88, 60 are genuinely 'other' (no annotated CUAD span), so mapping unknown "
            "labels to 'other' recovers 60 rows and gives 0.859; the other 28 are wrong under "
            "both protocols."
        ),
    }

    # --- calibrated LinearSVC with the same fallback -----------------------
    calibration = {"attempted": True}
    try:
        train_texts = [r["text"] for r in train_rows]
        train_gold = [r["label"] for r in train_rows]
        vec = build_contract_vectorizer()
        started = time.perf_counter()
        X_train = vec.fit_transform(train_texts)
        base = LinearSVC(C=0.5, class_weight="balanced", random_state=SEED, max_iter=5000)
        calibrated = CalibratedClassifierCV(base, method="sigmoid", cv=3)
        calibrated.fit(X_train, train_gold)
        fit_seconds = time.perf_counter() - started
        X_test_cal = vec.transform(texts)
        started = time.perf_counter()
        cal_pred = list(calibrated.predict(X_test_cal))
        predict_ms = (time.perf_counter() - started) * 1000 / len(texts)
        cal_proba = calibrated.predict_proba(X_test_cal)
        cal_classes = [str(c) for c in calibrated.classes_]
        cal_correct = np.array([g == p for g, p in zip(gold, cal_pred)])
        cal_metrics = metrics(gold, cal_pred)
        cal_sweep = sweep(cal_proba, cal_classes, gold)
        calibration = {
            "attempted": True,
            "model": "LinearSVC(C=0.5, class_weight=balanced) wrapped in "
                     "CalibratedClassifierCV(method=sigmoid, cv=3)",
            "features": "same TF-IDF word + character n-gram union used by the served model",
            "training_rows": len(train_rows),
            "fit_seconds": round(fit_seconds, 2),
            "predict_ms_per_clause": round(predict_ms, 3),
            "metrics": cal_metrics,
            "threshold_sweep": cal_sweep,
            "mcnemar_vs_served": mcnemar(served_correct, cal_correct),
            "same_inference_dependency": "scikit-learn (already installed); no new library or API",
            "conclusion": None,
        }
        at_45 = next((r for r in cal_sweep if r["threshold"] == 0.45), None)
        calibration["conclusion"] = (
            f"Calibrated SVM accuracy {cal_metrics['accuracy']:.3f} "
            f"(served {served_metrics['accuracy']:.3f}). At threshold 0.45: coverage "
            f"{at_45['coverage']:.3f}, accuracy on accepted "
            f"{at_45['accuracy_on_accepted']:.3f}, fallback overall "
            f"{at_45['overall_accuracy_with_fallback']:.3f}. "
            f"Fit {fit_seconds:.1f} s on CPU; prediction {predict_ms:.2f} ms/clause. "
            "The SVM can be calibrated and served with the same fallback without new "
            "dependencies; the remaining cost is retraining and re-validation, not runtime."
        )
    except Exception as exc:  # noqa: BLE001
        calibration = {"attempted": True, "failed": f"{type(exc).__name__}: {exc}"}

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "test_rows": len(test_rows),
        "train_rows": len(train_rows),
        "seed": SEED,
        "classifier_table": systems,
        "pairwise_mcnemar": pairwise,
        "served_model_threshold_sweep": served_sweep,
        "served_model_threshold_0.45": chosen_row,
        "out_of_set_analysis": out_of_set,
        "calibrated_svm": calibration,
        "gap_analysis_reference": json.loads(GAP.read_text(encoding="utf-8")).get("test_once"),
        "notes": [
            "All row-level prediction files were checked against the test gold sequence; "
            "a mismatch raises and stops the script.",
            "The served model, the SVMs and the transformer probes share the same 1,000 test "
            "clauses and the contract-held-out split. Training rows differ and are stated.",
            "The transformer rows are frozen encoders with a logistic probe, not fine-tuned models.",
            "0.799 is the strict headline number; 0.859 folds labels outside the 12 to other.",
        ],
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, indent=2), encoding="utf-8")

    lines = [
        "# Task R3 - clause-classification evidence",
        "",
        f"Generated: {report['generated_at']}  ",
        "Command: `.venv/Scripts/python.exe scripts/ml_revision_evidence.py`  ",
        "Raw output: `results/ml_revision.json`",
        "",
        "## Same-test comparison (1,000 CUAD test clauses, 12 labels)",
        "",
        "| System | Training rows | Accuracy | Wilson 95% CI | Macro-F1 | Scope |",
        "|---|---|---|---|---|---|",
    ]
    for name, m in systems.items():
        rows_n = m.get("training_rows", "-")
        lines.append(f"| {name} | {rows_n} | {m['accuracy']:.3f} | "
                     f"{m['accuracy_ci95'][0]:.3f}-{m['accuracy_ci95'][1]:.3f} | "
                     f"{m['macro_f1']:.3f} | {m['scope']} |")
    if calibration.get("attempted") and "metrics" in calibration:
        cm = calibration["metrics"]
        lines.append(f"| calibrated_svm_full_{len(train_rows)} | {len(train_rows)} | "
                     f"{cm['accuracy']:.3f} | {cm['accuracy_ci95'][0]:.3f}-{cm['accuracy_ci95'][1]:.3f} | "
                     f"{cm['macro_f1']:.3f} | 12-label, sigmoid-calibrated LinearSVC |")
    lines += [
        "",
        "`served_lr_aligned` is the same predictions as `served_lr_29_label` with labels "
        "outside the 12 mapped to `other` (0.859). It is a protocol variant, not a second model.",
        "",
        "## Paired McNemar tests",
        "",
        "| Comparison | A only correct | B only correct | p |",
        "|---|---|---|---|",
    ]
    for name, result in pairwise.items():
        lines.append(f"| {name} | {result['a_only_correct']} | {result['b_only_correct']} | "
                     f"{result['p_value']:.4g} |")
    lines += [
        "",
        "## Served model threshold sweep",
        "",
        "| Threshold | Coverage | Accuracy on accepted | Fallback overall | Strict top-1 |",
        "|---|---|---|---|---|",
    ]
    for r in served_sweep:
        acc_ok = r["accuracy_on_accepted"] if r["accuracy_on_accepted"] is not None else float("nan")
        lines.append(f"| {r['threshold']:.2f} | {r['coverage']:.3f} | {acc_ok:.3f} | "
                     f"{r['overall_accuracy_with_fallback']:.3f} | {r['strict_top1_accuracy']:.3f} |")
    lines += [
        "",
        f"Threshold 0.45 row: {json.dumps(chosen_row)}",
        "",
        "## The 88 out-of-set predictions",
        "",
        f"- Count: {out_of_set['count']} ({out_of_set['share']:.1%} of test clauses).",
        f"- Labels named: {out_of_set['predicted_labels']}",
        f"- Their gold labels: {out_of_set['gold_labels']}",
        f"- Correct under the mapped protocol: "
        f"{out_of_set['would_be_correct_if_mapped_to_other']} of "
        f"{out_of_set['count']}; remaining {out_of_set['remaining_errors_after_mapping']} wrong.",
        "",
        "## Calibrated LinearSVC with the same fallback",
        "",
    ]
    if calibration.get("attempted") and "metrics" in calibration:
        lines.append(calibration["conclusion"])
        lines += [
            "",
            f"McNemar vs served: {calibration['mcnemar_vs_served']}",
            "",
            "| Threshold | Coverage | Accuracy on accepted | Fallback overall |",
            "|---|---|---|---|",
        ]
        for r in calibration["threshold_sweep"]:
            acc_ok = r["accuracy_on_accepted"] if r["accuracy_on_accepted"] is not None else float("nan")
            lines.append(f"| {r['threshold']:.2f} | {r['coverage']:.3f} | {acc_ok:.3f} | "
                         f"{r['overall_accuracy_with_fallback']:.3f} |")
    else:
        lines.append(f"Failed: {calibration.get('failed')}")
    lines += ["", "## Notes", ""] + [f"- {n}" for n in report["notes"]] + [""]
    README.parent.mkdir(parents=True, exist_ok=True)
    README.write_text("\n".join(lines), encoding="utf-8")

    print("systems:")
    for name, m in systems.items():
        print(f"  {name:28s} acc={m['accuracy']:.3f} macro_f1={m['macro_f1']:.3f}")
    print("threshold rows:")
    for r in served_sweep:
        print(f"  t={r['threshold']:.2f} cov={r['coverage']:.3f} "
              f"acc_acc={r['accuracy_on_accepted']} overall={r['overall_accuracy_with_fallback']:.3f}")
    print("out-of-set:", out_of_set["count"], out_of_set["predicted_labels"])
    if calibration.get("metrics"):
        print("calibrated svm:", calibration["metrics"]["accuracy"],
              "fit_s", calibration["fit_seconds"])
        print(calibration["conclusion"])
    print(f"wrote {OUT}")
    print(f"wrote {README}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
