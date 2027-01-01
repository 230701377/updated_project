"""Prepare CUAD v1 into the datasets the clause pipeline trains and scores on.

Outputs (all under ``backend/ml/datasets/``):

  * ``cuad_clauses.jsonl``    labelled clause units (gold spans + negatives)
  * ``cuad_contracts.jsonl``  contract id, split, mapped contract type
  * ``cuad_document_labels.json``  binary clause-presence labels per contract
  * ``cuad_meta.json``        mapping table, counts, drops and split audit

Everything is computed locally with the standard library; nothing is
uploaded and no paid service is involved.

Usage (from backend/):
    .venv/Scripts/python scripts/prepare_cuad_dataset.py
    .venv/Scripts/python scripts/prepare_cuad_dataset.py --cuad-dir ../CUAD_v1
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from cuad_common import (
    CLM_CONTRACT_TYPES,
    CUAD_TO_CLM,
    DATASETS_DIR,
    UNMAPPED_REASONS,
    assign_splits,
    build_clause_units,
    document_labels,
    load_contracts,
    resolve_cuad_dir,
    write_jsonl,
)

MIN_TRAIN_PER_CLASS = 40
MIN_TEST_PER_CLASS = 15


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cuad-dir", type=Path, default=None)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--negatives-per-contract", type=int, default=4)
    parser.add_argument("--out-dir", type=Path, default=DATASETS_DIR)
    args = parser.parse_args()

    cuad_dir = resolve_cuad_dir(args.cuad_dir)
    print(f"CUAD folder : {cuad_dir}")

    contracts = load_contracts(cuad_dir)
    print(f"Contracts   : {len(contracts)}")

    split_of = assign_splits(contracts, seed=args.seed)
    contract_splits = Counter(split_of.values())

    units: list[dict] = []
    drop_totals: Counter = Counter()
    for contract in contracts:
        split = split_of[contract["id"]]
        rows, stats = build_clause_units(
            contract,
            split,
            negatives_per_contract=args.negatives_per_contract,
            seed=args.seed,
        )
        units.extend(rows)
        drop_totals.update(
            {key: value for key, value in stats.items() if key.startswith(("too_", "duplicate", "ambiguous", "unmapped"))}
        )

    # Keep only categories with enough support on both sides of the split, so a
    # single rare class cannot make macro-F1 look arbitrary.
    per_class_split: dict[str, Counter] = defaultdict(Counter)
    for row in units:
        per_class_split[row["label"]][row["split"]] += 1

    keep = set()
    excluded: dict[str, dict] = {}
    for label, counts in sorted(per_class_split.items()):
        if label == "other":
            keep.add(label)
            continue
        if counts["train"] >= MIN_TRAIN_PER_CLASS and counts["test"] >= MIN_TEST_PER_CLASS:
            keep.add(label)
        else:
            excluded[label] = dict(counts)

    units = [row for row in units if row["label"] in keep]
    labels = sorted(keep, key=lambda name: (name == "other", name))

    args.out_dir.mkdir(parents=True, exist_ok=True)
    clause_path = args.out_dir / "cuad_clauses.jsonl"
    n_rows = write_jsonl(clause_path, units)

    contract_rows = []
    doc_labels: dict[str, dict] = {}
    type_counts: Counter = Counter()
    for contract in contracts:
        clm_type = contract["clm_type"]
        type_counts[clm_type or "unmapped"] += 1
        contract_rows.append(
            {
                "id": contract["id"],
                "split": split_of[contract["id"]],
                "clm_type": clm_type,
                "cuad_type": contract["cuad_type"],
                "chars": len(contract["text"]),
                "n_spans": len(contract["spans"]),
            }
        )
        labels_for_doc = document_labels(contract)
        doc_labels[contract["id"]] = {
            "split": split_of[contract["id"]],
            "labels": labels_for_doc,
        }
    write_jsonl(args.out_dir / "cuad_contracts.jsonl", contract_rows)
    (args.out_dir / "cuad_document_labels.json").write_text(
        json.dumps(doc_labels, indent=2), encoding="utf-8"
    )

    support = {
        label: dict(per_class_split[label]) for label in labels
    }
    meta = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": {
            "dataset": "CUAD v1",
            "citation": (
                "Hendrycks, Burns, Chen, Ball. CUAD: An Expert-Annotated NLP Dataset "
                "for Legal Contract Review. NeurIPS 2021 Datasets & Benchmarks. "
                "DOI 10.5281/zenodo.4595826"
            ),
            "license": "CC BY 4.0",
            "folder": str(cuad_dir),
        },
        "seed": args.seed,
        "negatives_per_contract": args.negatives_per_contract,
        "counts": {
            "contracts": len(contracts),
            "contracts_by_split": dict(contract_splits),
            "clause_units": n_rows,
            "units_by_split": dict(Counter(row["split"] for row in units)),
            "gold_spans_available": sum(len(c["spans"]) for c in contracts),
            "dropped": dict(drop_totals),
        },
        "mapping": {
            "cuad_to_clm": CUAD_TO_CLM,
            "unmapped_reasons": UNMAPPED_REASONS,
            "labels_used": labels,
            "excluded_low_support": excluded,
            "min_train_per_class": MIN_TRAIN_PER_CLASS,
            "min_test_per_class": MIN_TEST_PER_CLASS,
        },
        "contract_types": {
            "label_space": list(CLM_CONTRACT_TYPES),
            "distribution_in_cuad": dict(type_counts),
            "note": (
                "Contract types are a keyword mapping this project applies to CUAD's "
                "free-text 'Document Name-Answer' field. They are not a CUAD "
                "ground-truth label, and mapping errors bound the measured accuracy."
            ),
        },
        "support_by_class": support,
    }
    (args.out_dir / "cuad_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

    print(f"Clause units: {n_rows} -> {clause_path}")
    print(f"Splits      : {dict(contract_splits)} contracts, "
          f"{dict(Counter(row['split'] for row in units))} units")
    print(f"Labels kept : {len(labels)} -> {labels}")
    if excluded:
        print(f"Excluded    : {excluded}")
    print(f"Dropped     : {dict(drop_totals)}")
    print(f"Types       : {dict(type_counts)}")
    print(f"Meta        : {args.out_dir / 'cuad_meta.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
