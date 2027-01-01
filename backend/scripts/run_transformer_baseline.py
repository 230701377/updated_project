"""Full transformer baseline for the CUAD clause task (CPU, frozen encoder).

For each model in ``--models`` (default: legal-bert, distilbert):

* load the frozen open-weight encoder locally;
* encode the same contract-held-out splits as every other benchmark
  (``ml/datasets/cuad_clauses.jsonl``, seed 42);
* fit a logistic-regression probe, choosing C on the dev split only;
* read the test split once;
* report accuracy, macro/weighted precision/recall/F1, Wilson 95% CI,
  per-class F1, median CPU latency per clause, and encoder size;
* add the aligned McNemar comparisons against the served model and the Linear
  SVM that were already scored on the same rows;
* write per-example CSV (row id, contract, gold, prediction, confidence).

Outputs: ``results/task-2.1-transformer/<model>/report.json`` and
``predictions.csv``. No number is written unless the encoder actually ran.

Run from backend/:
    NEURAL_BASELINE_ALLOW_DOWNLOAD=1 .venv/Scripts/python.exe \
        scripts/run_transformer_baseline.py --models legal-bert distilbert
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

import numpy as np  # noqa: E402
from sklearn.linear_model import LogisticRegression  # noqa: E402
from sklearn.metrics import (  # noqa: E402
    accuracy_score,
    classification_report,
    f1_score,
    precision_recall_fscore_support,
)

from app.services.ai.model_comparison import compare_systems  # noqa: E402

DATASET = BACKEND_ROOT / "ml" / "datasets" / "cuad_clauses.jsonl"
REPORTS = BACKEND_ROOT / "ml" / "reports"
OUT_ROOT = BACKEND_ROOT.parent / "results" / "task-2.1-transformer"
SEED = 42
C_GRID = (0.1, 1.0, 10.0)


def read_jsonl(path: Path) -> list[dict]:
    # Split on newline only: str.splitlines() also splits on U+2028 and other
    # separators that appear inside JSON strings in this dataset.
    return [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n")
            if line.strip()]


def wilson(successes: int, total: int, z: float = 1.96) -> list[float]:
    if total == 0:
        return [0.0, 0.0]
    p = successes / total
    denom = 1.0 + z * z / total
    centre = (p + z * z / (2 * total)) / denom
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denom
    return [round(max(0.0, centre - margin), 4), round(min(1.0, centre + margin), 4)]


def encoder_bytes(baseline) -> int:
    model = baseline._model
    return int(sum(p.numel() * p.element_size() for p in model.parameters()))


def run_model(model_key: str, rows: list[dict], test_rows: list[dict],
              train_limit: int = 0, max_length: int = 192) -> dict:
    from app.services.ai.neural_baseline import NeuralBaseline

    out_dir = OUT_ROOT / model_key
    out_dir.mkdir(parents=True, exist_ok=True)
    train = [r for r in rows if r["split"] == "train"]
    if train_limit and len(train) > train_limit:
        # Clearly labelled compromise: CPU encoding is 0.7 s/clause, so the
        # probe is fit on a deterministic, label-stratified subset. Dev and
        # test stay complete; the limit is written into the report.
        import random

        rng = random.Random(SEED)
        by_label: dict[str, list[dict]] = {}
        for row in train:
            by_label.setdefault(row["label"], []).append(row)
        for group in by_label.values():
            rng.shuffle(group)
        picked, index = [], 0
        while len(picked) < train_limit:
            added = False
            for label in sorted(by_label):
                if index < len(by_label[label]) and len(picked) < train_limit:
                    picked.append(by_label[label][index])
                    added = True
            if not added:
                break
            index += 1
        train = picked
    dev = [r for r in rows if r["split"] == "dev"]
    test = [r for r in rows if r["split"] == "test"]

    started = time.perf_counter()
    baseline = NeuralBaseline(model_key, max_length=max_length, batch_size=32).load()
    load_seconds = time.perf_counter() - started
    print(f"[{model_key}] encoder loaded in {load_seconds:.1f}s")

    def encode_chunked(texts, label):
        parts = []
        for start in range(0, len(texts), 500):
            parts.append(baseline.encode(texts[start:start + 500]))
            print(f"[{model_key}] {label}: {min(start + 500, len(texts))}/{len(texts)}", flush=True)
        return np.vstack(parts) if parts else np.zeros((0, 768), dtype=np.float32)

    started = time.perf_counter()
    X_train = encode_chunked([r["text"] for r in train], "train")
    X_dev = encode_chunked([r["text"] for r in dev], "dev")
    X_test = encode_chunked([r["text"] for r in test], "test")
    encode_seconds = time.perf_counter() - started
    encoded_rows = len(train) + len(dev) + len(test)
    print(f"[{model_key}] encoded {encoded_rows} clauses in {encode_seconds:.1f}s")

    y_train = [r["label"] for r in train]
    y_dev = [r["label"] for r in dev]
    y_test = [r["label"] for r in test]

    search = []
    best = None
    for c_value in C_GRID:
        probe = LogisticRegression(C=c_value, max_iter=3000, class_weight="balanced",
                                   random_state=SEED)
        probe.fit(X_train, y_train)
        macro = float(f1_score(y_dev, probe.predict(X_dev), average="macro",
                               zero_division=0))
        search.append({"C": c_value, "dev_macro_f1": round(macro, 4)})
        if best is None or macro > best[1]:
            best = (c_value, macro, probe)
    chosen_c, dev_macro, probe = best
    print(f"[{model_key}] chosen C={chosen_c} dev macro-F1={dev_macro:.4f}")

    probabilities = probe.predict_proba(X_test)
    classes = list(probe.classes_)
    predictions = [classes[i] for i in probabilities.argmax(axis=1)]
    confidence = probabilities.max(axis=1)

    labels = sorted(set(y_test) | set(predictions))
    precise, recall, f1, support = precision_recall_fscore_support(
        y_test, predictions, labels=labels, zero_division=0)
    accuracy = float(accuracy_score(y_test, predictions))
    correct = int(sum(1 for g, p in zip(y_test, predictions) if g == p))
    macro = precision_recall_fscore_support(y_test, predictions, average="macro",
                                           zero_division=0)
    weighted = precision_recall_fscore_support(y_test, predictions, average="weighted",
                                               zero_division=0)

    # CPU latency: encode + probe one clause at a time, on 50 test clauses.
    latencies = []
    for row in test[:50]:
        t0 = time.perf_counter()
        vector = baseline.encode([row["text"]])
        probe.predict_proba(vector)
        latencies.append((time.perf_counter() - t0) * 1000.0)

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "task": "Frozen legal/general transformer encoder + logistic-regression probe",
        "model": {**baseline.describe(), "encoder_size_mb": round(encoder_bytes(baseline) / 1_000_000, 1)},
        "device": "cpu",
        "torch": __import__("torch").__version__,
        "transformers": __import__("transformers").__version__,
        "protocol": {
            "dataset": str(DATASET.relative_to(BACKEND_ROOT.parent)),
            "split": {"train": len(train), "dev": len(dev), "test": len(test)},
            "train_limit": train_limit or None,
            "train_limit_note": ("label-stratified deterministic subset; dev and test are complete"
                                 if train_limit else "full train split"),
            "max_length_tokens": max_length,
            "seed": SEED,
            "c_grid_dev_only": list(C_GRID),
            "chosen_C": chosen_c,
            "dev_macro_f1": round(dev_macro, 4),
            "test_read": "once, after C was fixed",
            "probe": "LogisticRegression(class_weight=balanced, max_iter=3000)",
        },
        "test": {
            "samples": len(y_test),
            "correct": correct,
            "accuracy": round(accuracy, 4),
            "accuracy_wilson_95": wilson(correct, len(y_test)),
            "macro_precision": round(float(macro[0]), 4),
            "macro_recall": round(float(macro[1]), 4),
            "macro_f1": round(float(macro[2]), 4),
            "weighted_precision": round(float(weighted[0]), 4),
            "weighted_recall": round(float(weighted[1]), 4),
            "weighted_f1": round(float(weighted[2]), 4),
            "per_class": {
                label: {"precision": round(float(precise[i]), 4),
                        "recall": round(float(recall[i]), 4),
                        "f1": round(float(f1[i]), 4),
                        "support": int(support[i])}
                for i, label in enumerate(labels)
            },
        },
        "latency": {
            "samples": len(latencies),
            "median_ms_per_clause": round(statistics.median(latencies), 1),
            "p95_ms_per_clause": round(sorted(latencies)[int(0.95 * (len(latencies) - 1))], 1),
            "encode_seconds_total": round(encode_seconds, 1),
            "clauses_encoded": encoded_rows,
        },
        "dev_search": search,
        "limitations": [
            "Frozen encoder + logistic probe, not fine-tuned LEGAL-BERT.",
            "CPU only; no GPU was used.",
            "Same 12-label CUAD task as the served model and the SVM.",
        ],
    }

    # Aligned McNemar against the two systems already scored on these rows.
    svm_rows = read_jsonl(REPORTS / "external_baseline_svm_predictions.jsonl")
    served_rows = read_jsonl(REPORTS / "cuad_clause_predictions.jsonl")
    systems = {model_key: predictions}
    scopes = {model_key: "12-label"}
    if len(svm_rows) == len(test):
        systems["linear_svm"] = [r["svm_prediction"] for r in svm_rows]
        scopes["linear_svm"] = "12-label"
    if len(served_rows) == len(test):
        systems["served_model"] = [r["improved_prediction"] for r in served_rows]
        scopes["served_model"] = "29-label"
    row_ids = [f"{r['contract_id']}:{i}" for i, r in enumerate(test)]
    report["comparison"] = compare_systems(
        y_test, systems, row_ids=row_ids, baseline=model_key, scopes=scopes)

    (out_dir / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    with (out_dir / "predictions.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["clause_id", "contract_id", "row_index", "gold",
                         "prediction", "confidence"])
        for index, (row, gold, pred, conf) in enumerate(
                zip(test, y_test, predictions, confidence)):
            # The dataset has no separate clause id; contract + row is the stable
            # key used by every other benchmark and by the McNemar alignment.
            clause_id = f"{row['contract_id']}:{index}"
            writer.writerow([clause_id, row["contract_id"], index, gold, pred,
                             round(float(conf), 4)])
    print(f"[{model_key}] test accuracy {accuracy:.4f} macro-F1 {macro[2]:.4f} -> {out_dir}")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", nargs="+", default=["legal-bert", "distilbert"])
    parser.add_argument("--train-limit", type=int, default=0,
                        help="label-stratified training subset (0 = full train split)")
    parser.add_argument("--max-length", type=int, default=192)
    args = parser.parse_args()

    rows = read_jsonl(DATASET)
    test_rows = [r for r in rows if r["split"] == "test"]
    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    reports = {}
    for model_key in args.models:
        try:
            reports[model_key] = run_model(model_key, rows, test_rows,
                                           train_limit=args.train_limit,
                                           max_length=args.max_length)
        except Exception as exc:  # noqa: BLE001 - the reason must be reported
            print(f"[{model_key}] FAILED: {type(exc).__name__}: {exc}")
            reports[model_key] = {"status": "unavailable",
                                  "reason": f"{type(exc).__name__}: {exc}"}
    (OUT_ROOT / "summary.json").write_text(json.dumps(reports, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
