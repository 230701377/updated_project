"""Neural (legal-domain transformer) baseline: availability check and, when the
optional packages are installed, a frozen-encoder linear probe.

Fair-comparison rules
---------------------
* Same dataset and same contract-held-out split as every other benchmark:
  ``ml/datasets/cuad_clauses.jsonl``.
* Same 12 scored labels. The 29-label task is reported separately and is never
  mixed into this table.
* The probe's ``C`` is chosen on the development split. The test split is read
  once, after the choice is fixed.
* The comparison is aligned by row order and checked with McNemar against both
  the deployed system and the Linear SVM baseline.
* No paid API. The encoder is open weights, loaded locally, and the script
  cannot download unless ``NEURAL_BASELINE_ALLOW_DOWNLOAD=1`` is set.

If torch/transformers are missing, the script writes a status file that says so.
It does not write a score.

Usage (from backend/):
    .venv/Scripts/python.exe scripts/evaluate_neural_baseline.py --check
    .venv/Scripts/python.exe scripts/evaluate_neural_baseline.py --model legal-bert
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from cuad_common import DATASETS_DIR, REPORTS_DIR  # noqa: E402

DATASET = DATASETS_DIR / "cuad_clauses.jsonl"
STATUS_REPORT = REPORTS_DIR / "neural_baseline_status.json"
SYSTEM_PREDICTIONS = REPORTS_DIR / "cuad_clause_predictions.jsonl"
SVM_PREDICTIONS = REPORTS_DIR / "external_baseline_svm_predictions.jsonl"
SEED = 42
C_GRID = (0.1, 1.0, 10.0)


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def write_status(available: bool, model_key: str, reason: str | None) -> dict:
    status = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "status": "available" if available else "unavailable",
        "model_key": model_key,
        "reason": reason,
        "note": (
            "A transformer baseline was not measured. The paper must not report a "
            "transformer number until this status becomes 'available' and the "
            "measurement is rerun."
        ),
        "install": "pip install -r requirements-experimental.txt",
        "allow_download_env": "NEURAL_BASELINE_ALLOW_DOWNLOAD=1",
    }
    STATUS_REPORT.parent.mkdir(parents=True, exist_ok=True)
    STATUS_REPORT.write_text(json.dumps(status, indent=2), encoding="utf-8")
    return status


def main() -> int:
    from app.services.ai.neural_baseline import NeuralBaseline, availability

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="legal-bert",
                        help="model key: legal-bert (default) or distilbert")
    parser.add_argument("--checkpoint", default=None,
                        help="local checkpoint directory (default: hub cache)")
    parser.add_argument("--check", action="store_true",
                        help="only report availability; measure nothing")
    parser.add_argument("--output", default=None,
                        help="report path (default: ml/reports/neural_baseline_<model>.json)")
    args = parser.parse_args()

    info = availability(args.model, args.checkpoint)
    print(json.dumps(info, indent=2))
    if args.check:
        return 0
    if not info["available"]:
        status = write_status(False, args.model, info["reason"])
        print(f"\nNot measured: {status['reason']}")
        print(f"Status written -> {STATUS_REPORT}")
        return 0

    if not DATASET.exists():
        raise SystemExit(f"Dataset not found: {DATASET}")

    import numpy as np
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import accuracy_score, f1_score

    from app.services.ai.model_comparison import DEPLOYED_SCOPE, compare_systems

    rows = read_jsonl(DATASET)
    train = [row for row in rows if row["split"] == "train"]
    dev = [row for row in rows if row["split"] == "dev"]
    test = [row for row in rows if row["split"] == "test"]
    if not train or not dev or not test:
        raise SystemExit("dataset split is incomplete")

    print(f"train={len(train)} dev={len(dev)} test={len(test)}")
    baseline = NeuralBaseline(args.model, args.checkpoint).load()
    print(f"encoder: {baseline.describe()}")

    started = time.perf_counter()
    X_train = baseline.encode([row["text"] for row in train])
    X_dev = baseline.encode([row["text"] for row in dev])
    X_test = baseline.encode([row["text"] for row in test])
    encode_seconds = time.perf_counter() - started

    dev_truth = [row["label"] for row in dev]
    train_truth = [row["label"] for row in train]
    best = None
    search = []
    for c_value in C_GRID:
        probe = LogisticRegression(C=c_value, max_iter=2000, class_weight="balanced",
                                   random_state=SEED)
        probe.fit(X_train, train_truth)
        macro = f1_score(dev_truth, probe.predict(X_dev), average="macro", zero_division=0)
        search.append({"C": c_value, "dev_macro_f1": round(float(macro), 4)})
        if best is None or macro > best[1]:
            best = (c_value, float(macro), probe)
    chosen_c, dev_macro, probe = best

    test_truth = [row["label"] for row in test]
    predictions = list(probe.predict(X_test))
    labels = sorted(set(test_truth) | set(predictions))
    neural_accuracy = float(accuracy_score(test_truth, predictions))
    neural_macro = float(f1_score(test_truth, predictions, average="macro", zero_division=0))

    # Aligned comparison against the saved predictions of the other systems.
    systems = {"neural_linear_probe": predictions}
    scopes = {"neural_linear_probe": "12-label"}
    if len(SYSTEM_PREDICTIONS) and len(SVM_PREDICTIONS) == len(test):
        systems["linear_svm"] = [row["svm_prediction"] for row in read_jsonl(SVM_PREDICTIONS)]
        scopes["linear_svm"] = "12-label"
    system_rows = read_jsonl(SYSTEM_PREDICTIONS)
    if len(system_rows) == len(test):
        systems["deployed_logreg_29label_trained"] = [row["improved_prediction"]
                                                       for row in system_rows]
        scopes["deployed_logreg_29label_trained"] = DEPLOYED_SCOPE
    row_ids = [f"{row['contract_id']}:{index}" for index, row in enumerate(test)]

    comparison = None
    try:
        comparison = compare_systems(test_truth, systems, row_ids=row_ids,
                                     baseline="deployed_logreg_29label_trained"
                                     if "deployed_logreg_29label_trained" in systems
                                     else next(iter(systems)),
                                     scopes=scopes)
    except Exception as exc:  # alignment failure must be visible, not fatal
        comparison = {"error": str(exc)}

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "task": "Legal-domain transformer (frozen encoder + linear probe)",
        "scope": "12-label CUAD-mapped subset; 29-label task is separate",
        "encoder": baseline.describe(),
        "protocol": {
            "dataset": str(DATASET),
            "split": {"train": len(train), "dev": len(dev), "test": len(test)},
            "labels": labels,
            "probe": "LogisticRegression(class_weight=balanced)",
            "c_grid_dev_only": list(C_GRID),
            "chosen_C": chosen_c,
            "dev_macro_f1": round(dev_macro, 4),
            "seed": SEED,
        },
        "dev_search": search,
        "test": {
            "samples": len(test_truth),
            "accuracy": round(neural_accuracy, 4),
            "macro_f1": round(neural_macro, 4),
        },
        "comparison": comparison,
        "resources": {"encode_seconds": round(encode_seconds, 1),
                      "vectors": int(X_train.shape[1])},
        "limitations": [
            "Frozen encoder with a linear probe is not fine-tuned LEGAL-BERT.",
            "CPU only; no confidence interval is computed.",
            "The deployed model and this baseline are scored on the same rows but "
            "were trained on different label scopes.",
        ],
    }
    output = Path(args.output) if args.output else REPORTS_DIR / f"neural_baseline_{args.model}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")

    with (REPORTS_DIR / f"neural_baseline_{args.model}_predictions.jsonl").open(
            "w", encoding="utf-8") as fh:
        for row, truth, prediction in zip(test, test_truth, predictions):
            fh.write(json.dumps({
                "contract_id": row["contract_id"],
                "label": truth,
                "neural_prediction": prediction,
                "text_head": row["text"][:200],
            }, ensure_ascii=False) + "\n")

    print(f"chosen C={chosen_c} (dev macro-F1 {dev_macro:.4f})")
    print(f"test accuracy {neural_accuracy:.4f}  macro-F1 {neural_macro:.4f}")
    print(f"Saved -> {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
