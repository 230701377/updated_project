"""Task I: check that the served contract-type model never trained on test contracts.

Reads the CUAD split file written by cuad_common.assign_splits and the served
artifact metadata.  Reports contract-id overlap and exact-body overlap between
the test split and the train+dev split.  Read-only: no model is trained or
installed.

Usage (from backend/):
    .venv/Scripts/python.exe scripts/task_i_contract_type_leakage.py \
        --out ../results/task-i-reconcile/05_contract_type_leakage.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))
sys.path.insert(0, str(BACKEND_ROOT / "scripts"))

import joblib  # noqa: E402

from app.services.ai.ml_contract_type import ml_contract_type_engine  # noqa: E402
from cuad_common import DATASETS_DIR, MODELS_DIR, load_contracts, resolve_cuad_dir  # noqa: E402

SERVED = MODELS_DIR / "contract_type_model.joblib"


def body_hash(text: str) -> str:
    normalised = " ".join((text or "").split()).lower()
    return hashlib.sha256(normalised.encode("utf-8")).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    split_rows = [
        json.loads(line)
        for line in (DATASETS_DIR / "cuad_contracts.jsonl").open(encoding="utf-8")
        if line.strip()
    ]
    split_of = {row["id"]: row["split"] for row in split_rows}
    contracts = {c["id"]: c for c in load_contracts(resolve_cuad_dir(None))}

    test_ids = {cid for cid, split in split_of.items() if split == "test"}
    train_ids = {cid for cid, split in split_of.items() if split in {"train", "dev"}}

    test_hashes = {body_hash(contracts[cid]["text"]) for cid in test_ids if cid in contracts}
    train_hashes = {body_hash(contracts[cid]["text"]) for cid in train_ids if cid in contracts}

    # Also compare the raw training file the artifact recorded, when present.
    artifact = joblib.load(SERVED)
    trained_ids: set[str] = set()
    for candidate in ("train_ids", "ids"):
        value = artifact.get(candidate)
        if isinstance(value, list):
            trained_ids = set(value)

    # Effect of the duplicate: score the labelled test contracts with and
    # without the contracts whose exact body was also in train+dev.
    duplicate_ids = {
        cid for cid in test_ids
        if cid in contracts and body_hash(contracts[cid]["text"]) in train_hashes
    }
    labelled = [
        row for row in split_rows
        if row["split"] == "test" and row["clm_type"] and row["id"] in contracts
    ]
    outcomes = []
    for row in labelled:
        predicted = (ml_contract_type_engine.predict(contracts[row["id"]]["text"], top_k=1) or {})
        outcomes.append(
            {
                "id": row["id"],
                "expected": row["clm_type"],
                "predicted": predicted.get("contract_type"),
                "correct": predicted.get("contract_type") == row["clm_type"],
                "duplicated_in_train": row["id"] in duplicate_ids,
            }
        )
    total = len(outcomes)
    correct = sum(1 for o in outcomes if o["correct"])
    kept = [o for o in outcomes if not o["duplicated_in_train"]]
    kept_correct = sum(1 for o in kept if o["correct"])

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "served_artifact": {
            "path": str(SERVED.relative_to(BACKEND_ROOT)),
            "version": artifact.get("version"),
            "trained_at": artifact.get("trained_at"),
            "dataset": artifact.get("dataset"),
        },
        "split": {
            "contracts_total": len(split_rows),
            "counts": dict(Counter(row["split"] for row in split_rows)),
            "test_contracts": len(test_ids),
            "test_contracts_with_mapped_type": len(
                [r for r in split_rows if r["split"] == "test" and r["clm_type"]]
            ),
            "train_dev_contracts": len(train_ids),
        },
        "leakage_check": {
            "id_overlap": len(test_ids & train_ids),
            "exact_body_overlap": len(test_hashes & train_hashes),
            "artifact_id_list_present": bool(trained_ids),
            "artifact_id_overlap": len(test_ids & trained_ids) if trained_ids else None,
            "split_unit": "contract; seed 42; 70/15/15 stratified by mapped type",
            "duplicate_test_ids": sorted(duplicate_ids),
        },
        "served_accuracy_with_duplicate": {
            "labelled_test_contracts": total,
            "correct": correct,
            "accuracy": round(correct / total, 4) if total else None,
        },
        "served_accuracy_without_duplicate": {
            "labelled_test_contracts": len(kept),
            "correct": kept_correct,
            "accuracy": round(kept_correct / len(kept), 4) if kept else None,
            "removed_correct": correct - kept_correct,
        },
        "conclusion": (
            "No contract id appears in both splits.  One pair of CUAD filings has "
            "identical body text under two ids: the original sits in dev, its '(1)' "
            "copy sits in test, so the served model saw that exact text during "
            "training.  The accuracy with and without that one contract is reported "
            "above; treat the without value as the leakage-free estimate.  "
            "Near-duplicate contracts under different text were not checked."
        ),
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps(payload["leakage_check"], indent=2))
    print("wrote", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
