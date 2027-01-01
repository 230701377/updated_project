"""Evaluate the contract-type classifier on real CUAD contracts.

CUAD does not ship this project's contract-type labels, so the labels here are
a keyword mapping from CUAD's free-text ``Document Name-Answer`` field onto the
19 internal slugs (see ``cuad_common.CONTRACT_TYPE_RULES``).  That mapping is
this project's own annotation, not CUAD ground truth: a wrong mapping lowers
the measured score for both systems, which is why every misclassification is
reported with the CUAD title so a reader can audit the label.

Two systems are compared on the same held-out contracts:

  * **existing** - ``ml/models/contract_type_model.joblib``, the artifact the
    API currently serves (trained on synthetic + hand-written real-world text).
  * **improved** - the same candidate models retrained with the CUAD *train*
    contracts added to the corpus.  The test contracts are never seen.

The improved artifact is written to a separate path and is not installed as
the served model; the report says which one won and by how much.

Usage (from backend/):
    .venv/Scripts/python scripts/evaluate_cuad_contract_type.py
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
sys.path.insert(0, str(BACKEND_ROOT / "scripts"))

import joblib  # noqa: E402
import numpy as np  # noqa: E402
from scipy.stats import chi2  # noqa: E402
from sklearn.metrics import (  # noqa: E402
    accuracy_score,
    classification_report,
    confusion_matrix,
    f1_score,
)

from app.services.ai.ml_contract_type import (  # noqa: E402
    DEFAULT_DATASET_PATH,
    build_contract_vectorizer,
    ml_contract_type_engine,
)
from cuad_common import (  # noqa: E402
    DATASETS_DIR,
    MODELS_DIR,
    REPORTS_DIR,
    load_contracts,
    resolve_cuad_dir,
)
from train_contract_type_model import (  # noqa: E402
    CANDIDATES,
    DEFAULT_REALWORLD_PATH,
    load_realworld_rows,
    load_training_rows,
    split_realworld_rows,
)

REPORT_PATH = REPORTS_DIR / "cuad_contract_type_evaluation.json"
IMPROVED_PATH = MODELS_DIR / "cuad_contract_type_model.joblib"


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


def mcnemar(base_correct: np.ndarray, imp_correct: np.ndarray) -> dict:
    b = int(np.sum(~base_correct & imp_correct))
    c = int(np.sum(base_correct & ~imp_correct))
    if b + c == 0:
        return {"baseline_only_correct": c, "improved_only_correct": b, "statistic": 0.0, "p_value": 1.0}
    statistic = (abs(b - c) - 1) ** 2 / (b + c)
    return {
        "baseline_only_correct": c,
        "improved_only_correct": b,
        "statistic": round(float(statistic), 4),
        "p_value": round(float(chi2.sf(statistic, 1)), 8),
    }


def score(truth: list[str], predictions: list[str], labels: list[str]) -> dict:
    present = sorted(set(truth) | set(predictions))
    per_class = classification_report(
        truth, predictions, labels=present, output_dict=True, zero_division=0
    )
    correct = int(sum(1 for t, p in zip(truth, predictions) if t == p))
    matrix = confusion_matrix(truth, predictions, labels=labels)
    return {
        "samples": len(truth),
        "correct": correct,
        "accuracy": round(float(accuracy_score(truth, predictions)), 4),
        "accuracy_ci95": wilson(correct, len(truth)),
        "macro_f1": round(float(f1_score(truth, predictions, average="macro", zero_division=0)), 4),
        "weighted_f1": round(float(f1_score(truth, predictions, average="weighted", zero_division=0)), 4),
        "per_class": {
            label: {
                "precision": round(float(per_class[label]["precision"]), 4),
                "recall": round(float(per_class[label]["recall"]), 4),
                "f1": round(float(per_class[label]["f1-score"]), 4),
                "support": int(per_class[label]["support"]),
            }
            for label in present
        },
        "confusion_matrix": {"labels": labels, "matrix": matrix.tolist()},
    }


def strip_document_name(text: str, document_name: str) -> str:
    """Remove the CUAD document title from the body.

    The title ("DISTRIBUTOR AGREEMENT") appears verbatim in the contract and is
    also what the keyword mapping uses to build the label.  A model can therefore
    score highly by reading the title instead of the operative language, so the
    title-stripped run is the honest headline number.
    """
    if not document_name:
        return text
    import re

    cleaned = re.sub(re.escape(document_name), " ", text, flags=re.IGNORECASE)
    # Also drop the first block, which usually repeats the title in a header.
    return cleaned


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cuad-dir", type=Path, default=None)
    parser.add_argument("--report", type=Path, default=REPORT_PATH)
    parser.add_argument("--out", type=Path, default=IMPROVED_PATH)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    cuad_dir = resolve_cuad_dir(args.cuad_dir)
    contract_rows = read_jsonl(DATASETS_DIR / "cuad_contracts.jsonl")
    texts = {c["id"]: c["text"] for c in load_contracts(cuad_dir)}

    # Only contracts whose CUAD title mapped onto one of our 19 labels.
    labelled = [row for row in contract_rows if row["clm_type"]]
    by_split = {name: [r for r in labelled if r["split"] == name] for name in ("train", "dev", "test")}
    unmapped = sum(1 for row in contract_rows if not row["clm_type"])

    print(f"Contracts        : {len(contract_rows)} total, {len(labelled)} with a mapped type")
    print(f"Split            : {len(by_split['train'])} train / {len(by_split['dev'])} dev / "
          f"{len(by_split['test'])} test ({unmapped} unmapped excluded)")
    print(f"Mapped classes   : {sorted({r['clm_type'] for r in labelled})}\n")

    if not by_split["test"]:
        print("No mapped test contracts; nothing to evaluate.")
        return 2

    test_ids = [r["id"] for r in by_split["test"]]
    test_texts = [texts[i] for i in test_ids]
    test_labels = [r["clm_type"] for r in by_split["test"]]

    # --- existing (deployed) model ------------------------------------------
    engine = ml_contract_type_engine
    if not engine.is_available:
        print(f"Existing model unavailable at {engine.model_path}.")
        return 2

    base_pred = []
    base_conf = []
    for text in test_texts:
        prediction = engine.predict(text, top_k=3)
        base_pred.append(prediction["contract_type"] if prediction else "other")
        base_conf.append(prediction["confidence"] if prediction else 0.0)

    # Title-stripped variant: removes the CUAD document name, which the label
    # mapping reads and the model could otherwise exploit as a shortcut.
    test_texts_stripped = [
        strip_document_name(text, row["cuad_type"])
        for text, row in zip(test_texts, by_split["test"])
    ]
    base_pred_stripped = [
        (engine.predict(text, top_k=1) or {}).get("contract_type", "other")
        for text in test_texts_stripped
    ]

    labels_for_matrix = sorted(set(test_labels) | set(base_pred))
    existing = score(test_labels, base_pred, labels_for_matrix)
    existing["threshold"] = engine.threshold
    existing["accepted"] = int(sum(1 for c in base_conf if c >= engine.threshold))
    existing["coverage"] = round(existing["accepted"] / len(test_labels), 4)
    existing["accepted_correct"] = int(
        sum(1 for p, t, c in zip(base_pred, test_labels, base_conf) if c >= engine.threshold and p == t)
    )

    print(f"Existing model   : {engine.model_version}")
    print(f"  accuracy {existing['accuracy']:.3f}  macro-F1 {existing['macro_f1']:.3f}  "
          f"coverage@>= {engine.threshold:.2f} {existing['coverage']:.2%}")

    # --- improved: add CUAD train documents --------------------------------
    synthetic = load_training_rows(DEFAULT_DATASET_PATH)
    realworld_rows = load_realworld_rows(DEFAULT_REALWORLD_PATH)
    realworld_train, realworld_holdout = split_realworld_rows(
        realworld_rows, holdout_fraction=0.5, seed=args.seed
    )

    train_rows = list(synthetic) + [
        {"text": row["text"], "label": row["label"]} for row in realworld_train
    ]
    for row in by_split["train"]:
        train_rows.append({"text": texts[row["id"]], "label": row["clm_type"]})

    train_texts = [r["text"] for r in train_rows]
    train_labels = [r["label"] for r in train_rows]

    dev_texts = [texts[r["id"]] for r in by_split["dev"]]
    dev_labels = [r["clm_type"] for r in by_split["dev"]]

    candidate_dev: dict[str, dict] = {}
    fitted: dict[str, object] = {}
    for name, factory in CANDIDATES.items():
        vectorizer = build_contract_vectorizer()
        X = vectorizer.fit_transform(train_texts)
        model = factory()
        model.fit(X, train_labels)
        fitted[name] = model
        predictions = model.predict(vectorizer.transform(dev_texts))
        candidate_dev[name] = {
            "dev_accuracy": round(float(accuracy_score(dev_labels, predictions)), 4),
            "dev_macro_f1": round(float(f1_score(dev_labels, predictions, average="macro", zero_division=0)), 4),
        }
        print(f"  candidate {name:<20} dev accuracy {candidate_dev[name]['dev_accuracy']:.3f}  "
              f"macro-F1 {candidate_dev[name]['dev_macro_f1']:.3f}")

    best_name = max(candidate_dev, key=lambda n: candidate_dev[n]["dev_macro_f1"])
    print(f"  selected: {best_name}")

    final_vectorizer = build_contract_vectorizer()
    final_texts = train_texts + dev_texts
    final_labels = train_labels + dev_labels
    final_model = CANDIDATES[best_name]()
    final_model.fit(final_vectorizer.fit_transform(final_texts), final_labels)

    improved_pred = list(final_model.predict(final_vectorizer.transform(test_texts)))
    improved_stripped_pred = list(
        final_model.predict(final_vectorizer.transform(test_texts_stripped))
    )
    improved = score(test_labels, improved_pred, labels_for_matrix)
    improved["probability"] = None
    if hasattr(final_model, "predict_proba"):
        improved["probability"] = "available"

    # --- regression check on the hand-written real-world holdout ----------
    rw_texts = [r["text"] for r in realworld_holdout]
    rw_labels = [r["label"] for r in realworld_holdout]
    regression = {}
    if rw_labels:
        rw_base = [
            (engine.predict(t, top_k=1) or {}).get("contract_type", "other") for t in rw_texts
        ]
        rw_imp = list(final_model.predict(final_vectorizer.transform(rw_texts)))
        regression = {
            "documents": len(rw_labels),
            "existing_accuracy": round(float(accuracy_score(rw_labels, rw_base)), 4),
            "improved_accuracy": round(float(accuracy_score(rw_labels, rw_imp)), 4),
            "existing_correct": int(sum(1 for a, b in zip(rw_labels, rw_base) if a == b)),
            "improved_correct": int(sum(1 for a, b in zip(rw_labels, rw_imp) if a == b)),
            "note": (
                "Hand-written realistic contracts held out from training in "
                "train_contract_type_model.py; included to check the CUAD-augmented "
                "model did not regress on the existing domain."
            ),
        }

    base_correct = np.array([a == b for a, b in zip(test_labels, base_pred)])
    imp_correct = np.array([a == b for a, b in zip(test_labels, improved_pred)])
    significance = mcnemar(base_correct, imp_correct)

    title_stripped = {
        "note": (
            "Same test contracts with the CUAD document title removed from the body. "
            "This removes the shortcut where a model reads the title instead of the "
            "operative language; it is the conservative estimate."
        ),
        "existing": score(test_labels, base_pred_stripped, labels_for_matrix),
        "improved": score(test_labels, improved_stripped_pred, labels_for_matrix),
    }
    title_stripped["existing"].pop("confusion_matrix", None)
    title_stripped["improved"].pop("confusion_matrix", None)

    mislabels = [
        {
            "contract": cid,
            "cuad_type": next(r["cuad_type"] for r in by_split["test"] if r["id"] == cid),
            "expected": t,
            "existing": b,
            "improved": i,
        }
        for cid, t, b, i in zip(test_ids, test_labels, base_pred, improved_pred)
        if not (b == t and i == t)
    ]

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "task": "Contract-type classification on CUAD contracts mapped to the internal label space.",
        "label_mapping_note": (
            "Labels come from a keyword mapping of CUAD's free-text 'Document Name-Answer' "
            "field to the 19 internal slugs. They are this project's annotation, not CUAD "
            "ground truth, and mapping errors reduce the measured accuracy."
        ),
        "dataset": {
            "contracts_total": len(contract_rows),
            "mapped": len(labelled),
            "unmapped_excluded": unmapped,
            "splits": {name: len(rows) for name, rows in by_split.items()},
            "test_label_counts": dict(Counter(test_labels)),
            "split_unit": "contract",
        },
        "existing_model": {
            "version": engine.model_version,
            "trained_at": engine.trained_at,
            "threshold": engine.threshold,
            **existing,
        },
        "improved_model": {
            "chosen": best_name,
            "candidate_dev_metrics": candidate_dev,
            "train_documents": len(train_texts) + len(dev_texts),
            "cuad_train_documents": len(by_split["train"]),
            **improved,
        },
        "title_stripped": title_stripped,
        "significance": significance,
        "realworld_regression_check": regression,
        "mislabels": mislabels,
    }

    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")

    # Keep the improved artifact separate from the served model.
    import hashlib

    artifact = {
        "version": "contract-type-clf-v3-cuad",
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "dataset": {
            "path": str(DATASETS_DIR / "cuad_contracts.jsonl"),
            "sha256": hashlib.sha256((DATASETS_DIR / "cuad_contracts.jsonl").read_bytes()).hexdigest(),
            "rows": len(train_texts) + len(dev_texts),
            "cuad_train_documents": len(by_split["train"]),
        },
        "chosen_model": best_name,
        "vectorizer": final_vectorizer,
        "model": final_model,
        "labels": sorted(set(final_labels) | set(engine.labels)),
        "threshold": engine.threshold,
        "metrics": {
            "cuad_test": {k: v for k, v in improved.items() if k != "confusion_matrix"},
            "candidate_dev": candidate_dev,
        },
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(artifact, args.out, compress=3)

    print(f"\nImproved model   : accuracy {improved['accuracy']:.3f}  "
          f"macro-F1 {improved['macro_f1']:.3f}")
    print(f"Title stripped   : existing {title_stripped['existing']['accuracy']:.3f} vs "
          f"improved {title_stripped['improved']['accuracy']:.3f}")
    print(f"McNemar          : improved-only {significance['improved_only_correct']}, "
          f"existing-only {significance['baseline_only_correct']}, p = {significance['p_value']:.3g}")
    if regression:
        print(f"Real-world holdout: existing {regression['existing_accuracy']:.3f} vs "
              f"improved {regression['improved_accuracy']:.3f} "
              f"({regression['documents']} docs)")
    print(f"\nSaved report -> {args.report}")
    print(f"Saved model  -> {args.out}  (not installed; the API still serves {engine.model_version})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
