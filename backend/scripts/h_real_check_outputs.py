"""Task H-6: check the Task H evidence files and that no human label is filled.

Prints a JSON report and exits 1 if a required file is missing, if the manifest
does not have 60 rows with 10 per type, or if any human-label cell in the
annotator sheets is non-empty.
"""
from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "results" / "task-h-real"
KIT = OUT / "human_kit"

REQUIRED = [
    "manifest.csv", "collection_summary.json", "rejected_candidates.jsonl",
    "operational_contracts.json", "operational.json", "cuad_vs_real.json",
    "governance.json", "STUDY_SUMMARY.md", "README.md",
    "human_kit/README.md", "human_kit/label_definitions.md", "human_kit/kit_manifest.json",
    "human_kit/clauses_annotator1.csv", "human_kit/clauses_annotator2.csv",
    "human_kit/clause_predictions.csv", "human_kit/findings_annotator1.csv",
]


def main() -> int:
    problems = []
    for rel in REQUIRED:
        if not (OUT / rel).exists():
            problems.append(f"missing file: results/task-h-real/{rel}")

    manifest_rows = []
    if (OUT / "manifest.csv").exists():
        with (OUT / "manifest.csv").open(encoding="utf-8") as fh:
            manifest_rows = list(csv.DictReader(fh))
        types = Counter(r["contract_type_guess"] for r in manifest_rows)
        if len(manifest_rows) != 60:
            problems.append(f"manifest has {len(manifest_rows)} rows, expected 60")
        if any(v != 10 for v in types.values()) or len(types) != 6:
            problems.append(f"manifest type counts are not 10x6: {dict(types)}")

    blanks = {}
    for name in ("clauses_annotator1.csv", "clauses_annotator2.csv", "findings_annotator1.csv"):
        path = KIT / name
        if not path.exists():
            continue
        with path.open(encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        if name.startswith("clauses"):
            cols = ["human_label", "notes"]
        else:
            cols = ["finding_reasonable", "mitigation_useful", "notes"]
        filled = sum(1 for r in rows for c in cols if (r.get(c) or "").strip())
        blanks[name] = {"rows": len(rows), "filled_label_cells": filled}
        if filled:
            problems.append(f"{name} has {filled} non-empty human label cells")

    kit_manifest = {}
    if (KIT / "kit_manifest.json").exists():
        kit_manifest = json.loads((KIT / "kit_manifest.json").read_text(encoding="utf-8"))

    report = {
        "ok": not problems,
        "missing_or_problems": problems,
        "manifest_rows": len(manifest_rows),
        "manifest_types": dict(Counter(r["contract_type_guess"] for r in manifest_rows)),
        "manifest_years": dict(Counter(r["filing_year"] for r in manifest_rows)),
        "manifest_formats": dict(Counter(r["format"] for r in manifest_rows)),
        "human_label_blank_check": blanks,
        "kit_clauses_sampled": kit_manifest.get("clauses_sampled"),
        "kit_findings_sampled": kit_manifest.get("findings_sampled"),
    }
    print(json.dumps(report, indent=2))
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
