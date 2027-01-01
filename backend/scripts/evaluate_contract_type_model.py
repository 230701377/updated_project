"""Honest out-of-distribution evaluation of the contract type classifier.

The holdout score printed by ``train_contract_type_model.py`` is measured on a
random split of the synthetic CSV, where every document restates its own type
name several times ("This Advisory and Consulting Agreement ..."). That number
says nothing about how the classifier behaves on a real contract, so this script
scores it against a separate hand-written set of realistic documents whose
wording was never part of training.

What it reports:

  * raw accuracy (argmax) with a 95% Wilson interval -- n is small, so the
    interval matters more than the point estimate;
  * accuracy split by ``difficulty`` (clear vs genuinely ambiguous documents);
  * how the deployed threshold behaves: what share of documents are accepted
    above the confidence floor, and how many of those accepted are wrong (that
    is the number that matters operationally, because everything below the
    floor goes to a human);
  * every misclassification, with the runner-up class and its probability;
  * a leakage check: cosine similarity of each evaluation document to its
    nearest training document, and the longest verbatim word sequence shared
    with the training corpus, so the "not trained on this wording" claim can be
    audited rather than assumed.

Usage (from backend/):
    python scripts/evaluate_contract_type_model.py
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

from app.services.ai.ml_contract_type import (  # noqa: E402
    DEFAULT_DATASET_PATH,
    ml_contract_type_engine,
)
from train_contract_type_model import (  # noqa: E402
    load_realworld_rows,
    load_training_rows,
    split_realworld_rows,
)

DEFAULT_EVAL_PATH = (
    BACKEND_ROOT / "ml" / "datasets" / "contract_type_eval_realworld.json"
)
DEFAULT_REPORT_PATH = (
    BACKEND_ROOT / "ml" / "reports" / "contract_type_realworld_eval.json"
)

SHINGLE_SIZE = 10


def wilson_interval(successes: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson score interval -- usable when ``total`` is only a few dozen."""
    if total == 0:
        return (0.0, 0.0)
    p = successes / total
    denom = 1.0 + z * z / total
    centre = (p + z * z / (2 * total)) / denom
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denom
    return (max(0.0, centre - margin), min(1.0, centre + margin))


def build_shingle_index(texts: list[str], size: int = SHINGLE_SIZE) -> dict:
    """Map each training word ``size``-gram to the (document, position) it occurs at."""
    index: dict[tuple[str, ...], list[tuple[int, int]]] = {}
    for doc_index, text in enumerate(texts):
        words = text.lower().split()
        for position in range(max(0, len(words) - size + 1)):
            index.setdefault(tuple(words[position : position + size]), []).append(
                (doc_index, position)
            )
    return index


def longest_shared_run(
    text: str,
    index: dict,
    train_words: list[list[str]],
    size: int = SHINGLE_SIZE,
) -> int:
    """Longest verbatim word sequence shared with any single training document.

    We only start measuring where a whole ``size``-gram already matches, then
    extend against that same training document so the reported run is a genuine
    contiguous overlap rather than a coincidence across two unrelated texts.
    """
    words = text.lower().split()
    best = 0
    for i in range(max(0, len(words) - size + 1)):
        for doc_index, position in index.get(tuple(words[i : i + size]), ()):
            reference = train_words[doc_index]
            length = size
            while (
                i + length < len(words)
                and position + length < len(reference)
                and words[i + length] == reference[position + length]
            ):
                length += 1
            best = max(best, length)
    return best


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DEFAULT_EVAL_PATH)
    parser.add_argument("--train-data", type=Path, default=DEFAULT_DATASET_PATH)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT_PATH)
    parser.add_argument(
        "--realworld-holdout",
        type=float,
        default=0.5,
        help="Must match the value used by train_contract_type_model.py.",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Must match the training seed so the split lines up.",
    )
    parser.add_argument(
        "--include-trained",
        action="store_true",
        help="Also score documents the current artifact was trained on (contaminated).",
    )
    args = parser.parse_args()

    payload = json.loads(args.data.read_text(encoding="utf-8"))
    docs = payload["docs"]

    # The realistic documents are now part of the training corpus, so scoring
    # all of them would measure memorisation. Reproduce the training split and
    # score only the slice the artifact never saw.
    realworld_rows = load_realworld_rows(args.data)
    _, held_out = split_realworld_rows(
        realworld_rows, holdout_fraction=args.realworld_holdout, seed=args.seed
    )
    held_out_ids = {row["id"] for row in held_out}
    excluded = 0 if args.include_trained else len(docs) - len(held_out_ids)
    scored_docs = docs if args.include_trained else [d for d in docs if d["id"] in held_out_ids]
    if not scored_docs:
        print("No held-out documents to score; check the split arguments.")
        return 2

    engine = ml_contract_type_engine
    if not engine.is_available:
        print(f"Model unavailable at {engine.model_path}; cannot evaluate.")
        return 2

    train_rows = load_training_rows(args.train_data)
    if not train_rows:
        print(f"Training corpus {args.train_data} not found; cannot run leakage check.")
        return 2

    # Leakage evidence: how close is each evaluation document to anything the
    # model actually saw? Cosine is a dot product because TF-IDF rows are L2
    # normalised.
    train_texts = [row["text"] for row in train_rows]
    train_matrix = engine.vectorizer.transform(train_texts)
    eval_matrix = engine.vectorizer.transform([doc["text"] for doc in scored_docs])
    similarities = (eval_matrix @ train_matrix.T).toarray()
    train_shingle_index = build_shingle_index(train_texts)
    train_words = [text.lower().split() for text in train_texts]

    results = []
    for index, doc in enumerate(scored_docs):
        prediction = engine.predict(doc["text"], top_k=3)
        nearest = float(similarities[index].max()) if similarities.shape[1] else 0.0
        if prediction is None:
            results.append(
                {
                    **{k: doc[k] for k in ("id", "expected", "difficulty", "note")},
                    "predicted": None,
                    "confidence": 0.0,
                    "correct": False,
                    "accepted": False,
                    "alternatives": [],
                    "nearest_train_cosine": round(nearest, 4),
                    "longest_verbatim_run": longest_shared_run(
                        doc["text"], train_shingle_index, train_words
                    ),
                    "chars": len(doc["text"]),
                }
            )
            continue
        predicted = prediction["contract_type"]
        confidence = prediction["confidence"]
        results.append(
            {
                **{k: doc[k] for k in ("id", "expected", "difficulty", "note")},
                "predicted": predicted,
                "confidence": confidence,
                "correct": predicted == doc["expected"],
                "accepted": confidence >= engine.threshold,
                "alternatives": prediction["alternatives"],
                "nearest_train_cosine": round(nearest, 4),
                "longest_verbatim_run": longest_shared_run(
                    doc["text"], train_shingle_index, train_words
                ),
                "chars": len(doc["text"]),
            }
        )

    total = len(results)
    correct = sum(r["correct"] for r in results)
    accepted = [r for r in results if r["accepted"]]
    accepted_correct = sum(r["correct"] for r in accepted)

    def subset(name: str) -> dict:
        rows = [r for r in results if r["difficulty"] == name]
        hits = sum(r["correct"] for r in rows)
        low, high = wilson_interval(hits, len(rows))
        return {
            "documents": len(rows),
            "correct": hits,
            "accuracy": round(hits / len(rows), 4) if rows else None,
            "ci95": [round(low, 4), round(high, 4)],
        }

    low, high = wilson_interval(correct, total)
    mislabels = [r for r in results if not r["correct"]]
    leakage_max = max(r["nearest_train_cosine"] for r in results)
    run_max = max(r["longest_verbatim_run"] for r in results)

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "model": {
            "path": str(engine.model_path),
            "version": engine.model_version,
            "trained_at": engine.trained_at,
            "threshold": engine.threshold,
            "labels": len(engine.labels),
            "holdout_accuracy_claimed": engine.metrics.get("holdout", {}).get("accuracy"),
        },
        "evaluation_set": {
            "path": str(args.data),
            "documents": total,
            "all_documents": len(docs),
            "excluded_as_training": excluded,
            "note": payload.get("description"),
            "difficulty_split": dict(Counter(r["difficulty"] for r in results)),
        },
        "accuracy": {
            "overall": round(correct / total, 4),
            "correct": correct,
            "documents": total,
            "ci95": [round(low, 4), round(high, 4)],
            "clear_documents": subset("clear"),
            "ambiguous_documents": subset("ambiguous"),
        },
        "threshold_behaviour": {
            "threshold": engine.threshold,
            "accepted": len(accepted),
            "coverage": round(len(accepted) / total, 4),
            "accepted_correct": accepted_correct,
            "accepted_accuracy": round(accepted_correct / len(accepted), 4) if accepted else None,
            "wrong_but_accepted": [
                {"id": r["id"], "expected": r["expected"], "predicted": r["predicted"],
                 "confidence": r["confidence"]}
                for r in accepted
                if not r["correct"]
            ],
            "corrected_by_review": len(mislabels) - sum(1 for r in mislabels if r["accepted"]),
        },
        "leakage_check": {
            "max_nearest_train_cosine": round(leakage_max, 4),
            "longest_verbatim_word_run": run_max,
            "observed_shingle_size": SHINGLE_SIZE,
            "interpretation": (
                "A max cosine near 1.0 or a verbatim run well above the shingle size "
                "would mean the evaluation wording overlaps training and the score is "
                "not out-of-distribution."
            ),
        },
        "mislabels": [
            {
                "id": r["id"],
                "expected": r["expected"],
                "predicted": r["predicted"],
                "confidence": r["confidence"],
                "accepted": r["accepted"],
                "difficulty": r["difficulty"],
                "runner_up": r["alternatives"][0] if r["alternatives"] else None,
                "nearest_train_cosine": r["nearest_train_cosine"],
                "note": r["note"],
            }
            for r in mislabels
        ],
        "documents": results,
    }

    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(f"Model          : {engine.model_version} (threshold {engine.threshold:.2f})")
    print(f"Evaluation set : {args.data}  ({total} documents)")
    print(
        f"Overall        : {correct}/{total} correct = {correct / total:.1%}"
        f"  (95% CI {low:.1%}-{high:.1%})"
    )
    for name in ("clear", "ambiguous"):
        block = report["accuracy"][f"{name}_documents"]
        if block["documents"]:
            print(
                f"  {name:<10}   : {block['correct']}/{block['documents']} = "
                f"{block['accuracy']:.1%}  (95% CI {block['ci95'][0]:.1%}-"
                f"{block['ci95'][1]:.1%})"
            )
    print(
        f"Above threshold: {len(accepted)}/{total} accepted "
        f"({len(accepted) / total:.1%} coverage), "
        f"{accepted_correct}/{len(accepted) if accepted else 0} correct"
        + (
            f" = {accepted_correct / len(accepted):.1%}"
            if accepted
            else ""
        )
    )
    print(
        f"Leakage        : max cosine to nearest training doc {leakage_max:.3f}; "
        f"longest verbatim word run {run_max} (shingle size {SHINGLE_SIZE})"
    )

    print(f"\nMislabels ({len(mislabels)}/{total}):")
    for r in mislabels:
        runner = r["alternatives"][0] if r["alternatives"] else None
        runner_text = (
            f", runner-up {runner['contract_type']} {runner['confidence']:.2f}"
            if runner
            else ""
        )
        print(
            f"  {r['id']:<7} expected={r['expected']:<12} predicted="
            f"{str(r['predicted']):<12} p={r['confidence']:.2f}{runner_text}"
            + ("" if r["accepted"] else "  [sent to human review]")
        )

    print(f"\nSaved report -> {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
