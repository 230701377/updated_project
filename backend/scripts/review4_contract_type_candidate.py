"""Review fixes 4, Part 3: contract-type candidate on hand-written and CUAD data.

Compares the served pipeline (artifact plus title/keyword corrections) with a
CUAD-trained ``logreg_c4_balanced`` candidate on:
  * the 13 held-out hand-written documents;
  * the 50 CUAD test contracts with mapped labels, with and without titles and
    with the duplicated "(1)" contract removed.

The candidate is trained from the same recipe as
``evaluate_cuad_contract_type.py`` and saved to a separate artifact.  It is not
installed; the served default stays unchanged.

Usage (from backend/):
    .venv/Scripts/python.exe scripts/review4_contract_type_candidate.py
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "scripts"))

import joblib  # noqa: E402
import numpy as np  # noqa: E402
from sklearn.metrics import confusion_matrix, f1_score  # noqa: E402

from app.services.ai.ml_contract_type import (  # noqa: E402
    DEFAULT_DATASET_PATH, build_contract_vectorizer, ml_contract_type_engine,
)
from cuad_common import DATASETS_DIR, MODELS_DIR, load_contracts, resolve_cuad_dir  # noqa: E402
from evaluate_cuad_contract_type import read_jsonl, strip_document_name  # noqa: E402
from train_contract_type_model import (  # noqa: E402
    CANDIDATES, DEFAULT_REALWORLD_PATH, load_realworld_rows, load_training_rows,
    split_realworld_rows,
)

OUT_DIR = ROOT / "results" / "review-fixes-4"
CANDIDATE_PATH = MODELS_DIR / "contract_type_model_v4_candidate.joblib"


def score(truth: list[str], pred: list[str]) -> dict:
    labels = sorted(set(truth) | set(pred))
    correct = sum(1 for t, p in zip(truth, pred) if t == p)
    return {
        "n": len(truth),
        "correct": correct,
        "accuracy": round(correct / len(truth), 4),
        "macro_f1": round(float(f1_score(truth, pred, average="macro", zero_division=0)), 4),
        "confusion_matrix": {"labels": labels,
                             "matrix": confusion_matrix(truth, pred, labels=labels).tolist()},
    }


def paired(truth: list[str], a: list[str], b: list[str]) -> dict:
    a_correct = [t == p for t, p in zip(truth, a)]
    b_correct = [t == p for t, p in zip(truth, b)]
    return {
        "served_only_correct": sum(1 for x, y in zip(a_correct, b_correct) if x and not y),
        "candidate_only_correct": sum(1 for x, y in zip(a_correct, b_correct) if y and not x),
        "both_correct": sum(1 for x, y in zip(a_correct, b_correct) if x and y),
        "both_wrong": sum(1 for x, y in zip(a_correct, b_correct) if not x and not y),
    }


def train_candidate(seed: int) -> dict:
    texts = {c["id"]: c["text"] for c in load_contracts(resolve_cuad_dir(None))}
    rows = read_jsonl(DATASETS_DIR / "cuad_contracts.jsonl")
    labelled = [r for r in rows if r["clm_type"]]
    by_split = {name: [r for r in labelled if r["split"] == name]
                for name in ("train", "dev", "test")}
    synthetic = load_training_rows(DEFAULT_DATASET_PATH)
    realworld = load_realworld_rows(DEFAULT_REALWORLD_PATH)
    rw_train, rw_holdout = split_realworld_rows(realworld, holdout_fraction=0.5, seed=seed)
    train_rows = list(synthetic) + [{"text": r["text"], "label": r["label"]} for r in rw_train]
    train_rows += [{"text": texts[r["id"]], "label": r["clm_type"]} for r in by_split["train"]]
    dev_rows = [{"text": texts[r["id"]], "label": r["clm_type"]} for r in by_split["dev"]]
    vectorizer = build_contract_vectorizer()
    final_texts = [r["text"] for r in train_rows] + [r["text"] for r in dev_rows]
    final_labels = [r["label"] for r in train_rows] + [r["label"] for r in dev_rows]
    model = CANDIDATES["logreg_c4_balanced"]()
    model.fit(vectorizer.fit_transform(final_texts), final_labels)
    artifact = {
        "version": "contract-type-clf-v4-cuad-candidate",
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "dataset": {
            "path": str(DATASETS_DIR / "cuad_contracts.jsonl"),
            "sha256": hashlib.sha256((DATASETS_DIR / "cuad_contracts.jsonl").read_bytes()).hexdigest(),
            "rows": len(final_texts),
        },
        "chosen_model": "logreg_c4_balanced",
        "vectorizer": vectorizer,
        "model": model,
        "labels": sorted(set(final_labels)),
        "threshold": ml_contract_type_engine.threshold,
        "skip_title_override": True,
        "metrics": {},
    }
    CANDIDATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(artifact, CANDIDATE_PATH, compress=3)
    return artifact


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--retrain", action="store_true")
    args = ap.parse_args()
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    payload = joblib.load(CANDIDATE_PATH) if CANDIDATE_PATH.exists() and not args.retrain else train_candidate(args.seed)
    vectorizer, model = payload["vectorizer"], payload["model"]

    # --- hand-written held-out 13 ------------------------------------------
    rw = load_realworld_rows(DEFAULT_REALWORLD_PATH)
    _, holdout = split_realworld_rows(rw, holdout_fraction=0.5, seed=args.seed)
    hw_truth, hw_served, hw_cand, hw_docs = [], [], [], []
    for row in holdout:
        truth = row["label"]
        served = ml_contract_type_engine.predict(row["text"], top_k=1) or {}
        cand = str(model.predict(vectorizer.transform([row["text"]]))[0])
        hw_truth.append(truth)
        hw_served.append(served.get("contract_type", "other"))
        hw_cand.append(cand)
        hw_docs.append({"id": row["id"], "expected": truth,
                        "served": served.get("contract_type"), "candidate": cand})
    hand = {
        "served": score(hw_truth, hw_served),
        "candidate": score(hw_truth, hw_cand),
        "paired": paired(hw_truth, hw_served, hw_cand),
        "documents": hw_docs,
    }

    # --- CUAD 50 test contracts --------------------------------------------
    texts = {c["id"]: c["text"] for c in load_contracts(resolve_cuad_dir(None))}
    rows = read_jsonl(DATASETS_DIR / "cuad_contracts.jsonl")
    test = [r for r in rows if r["split"] == "test" and r["clm_type"] and r["id"] in texts]
    all_rows = [r for r in rows if r["clm_type"] and r["id"] in texts]
    train_hashes = {hashlib.sha256(" ".join(texts[r["id"]].split()).lower().encode()).hexdigest()
                    for r in rows if r["split"] in {"train", "dev"} and r["id"] in texts}
    duplicate = {r["id"] for r in test
                 if hashlib.sha256(" ".join(texts[r["id"]].split()).lower().encode()).hexdigest()
                 in train_hashes}
    truth = [r["clm_type"] for r in test]
    served = [(ml_contract_type_engine.predict(texts[r["id"]], top_k=1) or {}).get(
        "contract_type", "other") for r in test]
    cand = [str(model.predict(vectorizer.transform([texts[r["id"]]]))[0]) for r in test]
    stripped = [strip_document_name(texts[r["id"]], r["cuad_type"]) for r in test]
    served_strip = [(ml_contract_type_engine.predict(t, top_k=1) or {}).get(
        "contract_type", "other") for t in stripped]
    cand_strip = [str(model.predict(vectorizer.transform([t]))[0]) for t in stripped]
    keep = [i for i, r in enumerate(test) if r["id"] not in duplicate]
    keep_truth = [truth[i] for i in keep]

    cuad = {
        "test_contracts": len(test),
        "duplicate_ids": sorted(duplicate),
        "with_titles": {"served": score(truth, served), "candidate": score(truth, cand),
                         "paired": paired(truth, served, cand)},
        "without_titles": {"served": score(truth, served_strip),
                           "candidate": score(truth, cand_strip),
                           "paired": paired(truth, served_strip, cand_strip)},
        "duplicate_removed": {
            "served": score(keep_truth, [served[i] for i in keep]),
            "candidate": score(keep_truth, [cand[i] for i in keep]),
            "paired": paired(keep_truth, [served[i] for i in keep],
                             [cand[i] for i in keep]),
        },
        "predictions": [{"id": r["id"], "expected": t, "served": s, "candidate": c,
                         "served_stripped": ss, "candidate_stripped": cs}
                        for r, t, s, c, ss, cs in zip(test, truth, served, cand,
                                                      served_strip, cand_strip)],
    }

    # --- leakage ------------------------------------------------------------
    split_of = {r["id"]: r["split"] for r in rows}
    test_ids = {r["id"] for r in test}
    train_ids = {r["id"] for r in rows if r["split"] in {"train", "dev"}}
    leakage = {
        "id_overlap": len(test_ids & train_ids),
        "exact_body_duplicate_test_ids": sorted(duplicate),
        "candidate_training_dataset": payload["dataset"],
        "note": "Candidate trains on CUAD train+dev only; no test contract id is used.",
    }

    verdict = {
        "hand_written_tolerance": 1,
        "hand_written_served_correct": hand["served"]["correct"],
        "hand_written_candidate_correct": hand["candidate"]["correct"],
        "hand_written_holds": (hand["served"]["correct"] - hand["candidate"]["correct"]) <= 1,
        "cuad_candidate_better": cuad["with_titles"]["candidate"]["accuracy"]
                                 > cuad["with_titles"]["served"]["accuracy"],
    }
    verdict["install_ready"] = bool(verdict["hand_written_holds"] and verdict["cuad_candidate_better"])
    result = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "label_disclaimer": ("Contract-type labels are this project's keyword mapping of the "
                             "CUAD 'Document Name-Answer' field, not CUAD ground truth."),
        "candidate_artifact": {"path": str(CANDIDATE_PATH.relative_to(BACKEND)),
                               "version": payload["version"],
                               "chosen_model": payload["chosen_model"],
                               "skip_title_override": payload.get("skip_title_override", False)},
        "served_version": ml_contract_type_engine.model_version,
        "hand_written": hand,
        "cuad": cuad,
        "leakage": leakage,
        "verdict": verdict,
    }
    (OUT_DIR / "contract_type_candidate.json").write_text(json.dumps(result, indent=2), encoding="utf-8")

    def line(name, obj):
        return (f"| {name} | {obj['served']['accuracy']:.4f} / {obj['served']['macro_f1']:.4f} | "
                f"{obj['candidate']['accuracy']:.4f} / {obj['candidate']['macro_f1']:.4f} | "
                f"{obj['paired']['served_only_correct']} / {obj['paired']['candidate_only_correct']} |")
    md = ["# Contract-type candidate on hand-written and CUAD data", "",
          "Labels are a keyword mapping made by this project, not CUAD ground truth.", "",
          "| Set | Served pipeline accuracy / macro-F1 | Candidate accuracy / macro-F1 | Paired served-only / candidate-only correct |",
          "|---|---|---|---|",
          line("Hand-written 13 (held out)", hand),
          line("CUAD 50, with titles", cuad["with_titles"]),
          line("CUAD 50, titles stripped", cuad["without_titles"]),
          line("CUAD 49, duplicate removed", cuad["duplicate_removed"]),
          "", f"Candidate artifact: `{CANDIDATE_PATH.relative_to(BACKEND)}`, version "
          f"`{payload['version']}`, model `{payload['chosen_model']}`. Not installed; served "
          f"default stays `{ml_contract_type_engine.model_version}`.", "",
          f"Verdict: hand-written holds = {verdict['hand_written_holds']}; CUAD candidate "
          f"better = {verdict['cuad_candidate_better']}; install ready = {verdict['install_ready']}.", "",
          "## Switch and rollback (only if installed)", "",
          "Switch: set `CONTRACT_TYPE_MODEL_PATH=ml/models/contract_type_model_v4_candidate.joblib` "
          "and restart the API. The artifact marks `skip_title_override: true`, so the served "
          "title correction is bypassed and the model argmax is used.", "",
          "Rollback: unset `CONTRACT_TYPE_MODEL_PATH` and restart. The default artifact remains "
          "`ml/models/contract_type_model.joblib` (`contract-type-clf-v3-cuad`).", "",
          f"Leakage: id overlap {leakage['id_overlap']}; duplicate test ids "
          f"{leakage['exact_body_duplicate_test_ids'] or 'none'}."]
    (OUT_DIR / "contract_type_candidate.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(json.dumps({"verdict": verdict, "hand": {k: hand[k]["correct"] for k in ("served", "candidate")},
                      "cuad": {k: cuad[k]["candidate"]["accuracy"] for k in ("with_titles", "without_titles", "duplicate_removed")},
                      "artifact": str(CANDIDATE_PATH)}, indent=2))
    print("wrote contract_type_candidate.json/.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
