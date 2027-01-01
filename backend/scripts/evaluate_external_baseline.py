"""Classical external baseline for clause classification.

The paper compares five in-house systems. This script adds one outside
reference trained on the *same* data and scored on the *same* held-out
contracts:

  * Linear SVM (``LinearSVC``) over word 1-2 gram and character 3-5 gram
    TF-IDF, class-balanced.

It is a classical baseline, not a transformer. No transformer encoder is
installed in this environment (torch, transformers and sentence-transformers
are absent), so no legal-domain encoder result is claimed here.

Protocol, identical to ``evaluate_cuad_clauses.py``:
  * splits from ``ml/datasets/cuad_clauses.jsonl`` (contract-held-out);
  * 12 benchmark labels, seed 42, C chosen on the development split only;
  * the test split is read once, after the configuration is fixed.

Usage (from backend/):
    .venv/Scripts/python.exe scripts/evaluate_external_baseline.py
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes
import json
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

import numpy as np  # noqa: E402
from scipy.stats import chi2  # noqa: E402
from sklearn.feature_extraction.text import TfidfVectorizer  # noqa: E402
from sklearn.metrics import (  # noqa: E402
    accuracy_score,
    classification_report,
    confusion_matrix,
    f1_score,
)
from sklearn.pipeline import FeatureUnion  # noqa: E402
from sklearn.svm import LinearSVC  # noqa: E402

from cuad_common import DATASETS_DIR, REPORTS_DIR  # noqa: E402

DATASET = DATASETS_DIR / "cuad_clauses.jsonl"
REPORT = REPORTS_DIR / "external_baseline_svm.json"
PREDICTIONS = REPORTS_DIR / "external_baseline_svm_predictions.jsonl"
SYSTEM_PREDICTIONS = REPORTS_DIR / "cuad_clause_predictions.jsonl"
SEED = 42
C_GRID = (0.25, 0.5, 1.0, 2.0, 4.0)


def working_set_mb() -> float:
    """Current process working set in MB (Windows)."""
    if sys.platform != "win32":
        return float("nan")
    try:
        class PMC(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.wintypes.DWORD),
                ("PageFaultCount", ctypes.wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = PMC()
        counters.cb = ctypes.sizeof(PMC)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = ctypes.wintypes.HANDLE
        handle = kernel32.GetCurrentProcess()
        # Without argtypes the 64-bit pseudo-handle is truncated and the call
        # fails with a zero return value.
        get_info = kernel32.K32GetProcessMemoryInfo
        get_info.argtypes = [ctypes.wintypes.HANDLE, ctypes.POINTER(PMC), ctypes.wintypes.DWORD]
        get_info.restype = ctypes.wintypes.BOOL
        if not get_info(handle, ctypes.byref(counters), counters.cb):
            return float("nan")
        return round(counters.WorkingSetSize / (1024 * 1024), 1)
    except Exception:
        return float("nan")


def read_rows() -> list[dict]:
    rows = []
    with DATASET.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def build_features() -> FeatureUnion:
    return FeatureUnion([
        ("word", TfidfVectorizer(analyzer="word", ngram_range=(1, 2), min_df=2,
                                 max_features=30000, sublinear_tf=True,
                                 strip_accents="unicode")),
        ("char", TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), min_df=2,
                                 max_features=50000, sublinear_tf=True)),
    ])


def metrics(y_true, y_pred, labels) -> dict:
    report = classification_report(y_true, y_pred, labels=labels, output_dict=True,
                                   zero_division=0)
    return {
        "samples": len(y_true),
        "accuracy": round(float(accuracy_score(y_true, y_pred)), 4),
        "macro_precision": round(float(report["macro avg"]["precision"]), 4),
        "macro_recall": round(float(report["macro avg"]["recall"]), 4),
        "macro_f1": round(float(f1_score(y_true, y_pred, labels=labels, average="macro",
                                         zero_division=0)), 4),
        "weighted_f1": round(float(f1_score(y_true, y_pred, labels=labels,
                                            average="weighted", zero_division=0)), 4),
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


def mcnemar(correct_a: np.ndarray, correct_b: np.ndarray) -> dict:
    b = int(np.sum(~correct_a & correct_b))
    c = int(np.sum(correct_a & ~correct_b))
    if b + c == 0:
        return {"only_a_correct": c, "only_b_correct": b, "statistic": 0.0, "p_value": 1.0}
    statistic = (abs(b - c) - 1) ** 2 / (b + c)
    return {
        "only_a_correct": c,
        "only_b_correct": b,
        "statistic": round(float(statistic), 4),
        "p_value": round(float(chi2.sf(statistic, 1)), 8),
    }


def main() -> int:
    rows = read_rows()
    train = [r for r in rows if r["split"] == "train"]
    dev = [r for r in rows if r["split"] == "dev"]
    test = [r for r in rows if r["split"] == "test"]
    labels = sorted({r["label"] for r in rows})
    print(f"train={len(train)} dev={len(dev)} test={len(test)} labels={len(labels)}")
    print(f"baseline working set before fit: {working_set_mb()} MB")

    vectorizer = build_features()
    t0 = time.perf_counter()
    X_train = vectorizer.fit_transform([r["text"] for r in train])
    X_dev = vectorizer.transform([r["text"] for r in dev])
    fit_vectorizer_s = time.perf_counter() - t0
    print(f"features: {X_train.shape} in {fit_vectorizer_s:.1f}s")

    # C is chosen on the development split only.
    dev_truth = [r["label"] for r in dev]
    search = []
    best = None
    for c_value in C_GRID:
        model = LinearSVC(C=c_value, class_weight="balanced", random_state=SEED,
                          max_iter=5000, dual=True)
        t0 = time.perf_counter()
        model.fit(X_train, [r["label"] for r in train])
        train_s = time.perf_counter() - t0
        macro = f1_score(dev_truth, model.predict(X_dev), average="macro", zero_division=0)
        search.append({"C": c_value, "dev_macro_f1": round(float(macro), 4),
                       "fit_seconds": round(train_s, 1)})
        print(f"  C={c_value}: dev macro-F1 {macro:.4f} ({train_s:.1f}s)")
        if best is None or macro > best[1]:
            best = (c_value, float(macro), model)
    chosen_c, dev_macro, model = best

    X_test = vectorizer.transform([r["text"] for r in test])
    truth = [r["label"] for r in test]

    # Inference latency, per clause, after a warm-up call.
    model.predict(X_test[:10])
    timings = []
    for i in range(0, len(test), 50):
        t0 = time.perf_counter()
        model.predict(X_test[i:i + 50])
        timings.append(((time.perf_counter() - t0) * 1000.0) / max(1, len(range(i, min(i + 50, len(test))))))
    pred = list(model.predict(X_test))

    peak_mb = working_set_mb()
    result = metrics(truth, pred, labels)
    cm = confusion_matrix(truth, pred, labels=labels)
    assert int(cm.sum()) == len(truth), "confusion matrix lost rows"

    # Paired comparison against the deployed system on the same 1,000 clauses.
    comparison = None
    if SYSTEM_PREDICTIONS.exists():
        system_rows = [json.loads(line) for line in
                       SYSTEM_PREDICTIONS.read_text(encoding="utf-8").splitlines() if line.strip()]
        if len(system_rows) == len(test) and all(
            a["contract_id"] == b["contract_id"] for a, b in zip(system_rows, test)
        ):
            system_correct = np.array([r["improved_correct"] for r in system_rows])
            svm_correct = np.array([t == p for t, p in zip(truth, pred)])
            comparison = {
                "paired_rows": len(test),
                "system_accuracy": round(float(system_correct.mean()), 4),
                "svm_accuracy": round(float(svm_correct.mean()), 4),
                "mcnemar": mcnemar(system_correct, svm_correct),
                "note": "a = deployed TF-IDF + logistic regression; b = Linear SVM baseline",
            }
        else:
            comparison = {"error": "system predictions do not align with the test rows"}

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "task": "Classical external baseline (Linear SVM) on the identical CUAD contract-held-out split.",
        "baseline_type": "classical (LinearSVC); NOT a transformer and not a legal-domain encoder",
        "why_not_transformer": (
            "torch, transformers and sentence-transformers are not installed; no legal-domain "
            "encoder was trained, so no transformer number is reported."
        ),
        "protocol": {
            "dataset": str(DATASET),
            "split": {"train": len(train), "dev": len(dev), "test": len(test)},
            "labels": labels,
            "seed": SEED,
            "c_grid_dev_only": list(C_GRID),
            "chosen_C": chosen_c,
            "feature_space": {
                "word": {"ngram_range": [1, 2], "min_df": 2, "max_features": 30000,
                         "sublinear_tf": True},
                "char_wb": {"ngram_range": [3, 5], "min_df": 2, "max_features": 50000,
                            "sublinear_tf": True},
            },
            "class_weight": "balanced",
            "max_iter": 5000,
        },
        "dev_search": search,
        "dev_macro_f1": round(dev_macro, 4),
        "test": {
            **result,
            "confusion_matrix": {"labels": labels, "matrix": cm.tolist()},
        },
        "resources": {
            "feature_matrix_shapes": {"train": list(X_train.shape), "test": list(X_test.shape)},
            "vectorizer_fit_seconds": round(fit_vectorizer_s, 1),
            "inference_ms_per_clause_mean": round(statistics.fmean(timings), 3),
            "inference_ms_per_clause_median": round(statistics.median(timings), 3),
            "process_working_set_mb_after_fit": peak_mb,
            "cpu": "Intel Core 7 240H, single process, default BLAS threads",
        },
        "comparison_with_deployed_system": comparison,
        "limitations": [
            "Linear SVM shares the TF-IDF feature family with the in-house system, so it is a "
            "strong classical reference, not an independent representation.",
            "No transformer baseline was measured on this machine.",
            "Single run, single seed; no confidence interval is reported for the baseline.",
        ],
    }
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2), encoding="utf-8")

    with PREDICTIONS.open("w", encoding="utf-8") as fh:
        for row, truth_label, prediction in zip(test, truth, pred):
            fh.write(json.dumps({
                "contract_id": row["contract_id"],
                "label": truth_label,
                "svm_prediction": prediction,
                "text_head": row["text"][:200],
            }, ensure_ascii=False) + "\n")

    print(f"\nchosen C={chosen_c} (dev macro-F1 {dev_macro:.4f})")
    print(f"test accuracy {result['accuracy']:.4f}  macro-F1 {result['macro_f1']:.4f}  "
          f"weighted-F1 {result['weighted_f1']:.4f}")
    if comparison and "mcnemar" in comparison:
        print(f"vs deployed system: {comparison['mcnemar']}")
    print(f"Saved -> {REPORT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
