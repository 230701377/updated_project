"""Task I-3: liability direction and the 15/93 check (no accuracy claims).

Part A: the CUAD test families Uncapped Liability (15 spans) and Cap On
Liability (93 spans), n >= 60 characters. Reports for each group:
  * direction verdict and severity from the deterministic reader
    (analyze_liability), for no company role and for supplier / purchaser;
  * "flagged" under the detector path with FEATURE_LIABILITY_ANALYZER on
    (a finding of type unlimited_liability, uncapped_damages,
    liability_uncapped_structured or liability_cap_conflict on the clause);
  * the same with the analyzer off (current default behaviour).
Part B: a seeded sample of 120 more CUAD test spans (seed 20261219, all mapped
categories, n >= 60 characters) with the same counts by true CUAD category.
No accuracy is reported: CUAD has no risk labels.

Output: results/task-i-segmentation/../task-i-reconcile/liability_eval.json
(arg --out chooses the path).

Usage (from backend/):
    .venv/Scripts/python.exe scripts/task_i_liability_eval.py \
        --out ../results/task-i-reconcile/liability_eval.json
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))
sys.path.insert(0, str(BACKEND_ROOT / "scripts"))

from app.services.ai.liability import (  # noqa: E402
    analyze_liability,
    liability_direction,
)
from app.services.ai.risk import detect_risks  # noqa: E402
from cuad_common import (  # noqa: E402
    CUAD_TO_CLM,
    DATASETS_DIR,
    load_contracts,
    resolve_cuad_dir,
)

LIABILITY_FLAG_TYPES = {
    "unlimited_liability", "uncapped_damages",
    "liability_uncapped_structured", "liability_cap_conflict",
    "liability_carve_outs",
}


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.open(encoding="utf-8") if line.strip()]


def flagged(clause_body: str, analyzer: bool) -> list[str]:
    if analyzer:
        os.environ["FEATURE_LIABILITY_ANALYZER"] = "1"
    else:
        os.environ.pop("FEATURE_LIABILITY_ANALYZER", None)
    findings = detect_risks([{
        "body": clause_body, "page_number": 1, "heading": "Liability",
        "category": "limitation_of_liability",
    }])
    return sorted({f.finding_type for f in findings if f.finding_type in LIABILITY_FLAG_TYPES})


def count_group(spans: list[str]) -> dict:
    directions = Counter()
    severities = Counter()
    flagged_on = Counter()
    flagged_off = Counter()
    role_sev = {"supplier": Counter(), "purchaser": Counter()}
    for text in spans:
        facts = analyze_liability(text)
        directions[facts.verdict] += 1
        severities[facts.severity] += 1
        for role in ("supplier", "purchaser"):
            role_sev[role][liability_direction(text, role)["severity_by_role"]] += 1
        on_types = flagged(text, True)
        off_types = flagged(text, False)
        flagged_on["flagged" if on_types else "not_flagged"] += 1
        flagged_off["flagged" if off_types else "not_flagged"] += 1
    os.environ.pop("FEATURE_LIABILITY_ANALYZER", None)
    return {
        "clauses": len(spans),
        "directions": dict(directions),
        "severity_no_role": dict(severities),
        "severity_by_role": {role: dict(counter) for role, counter in role_sev.items()},
        "flagged_analyzer_on": dict(flagged_on),
        "flagged_analyzer_off": dict(flagged_off),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(BACKEND_ROOT.parent / "results" / "task-i-reconcile" / "liability_eval.json"))
    ap.add_argument("--seed", type=int, default=20261219)
    ap.add_argument("--sample", type=int, default=120)
    args = ap.parse_args()

    split = {r["id"]: r["split"] for r in read_jsonl(DATASETS_DIR / "cuad_contracts.jsonl")}
    contracts = [c for c in load_contracts(resolve_cuad_dir(None)) if split.get(c["id"]) == "test"]
    groups = {"uncapped_liability": "Uncapped Liability", "cap_on_liability": "Cap On Liability"}
    part_a = {}
    for key, category in groups.items():
        spans = [
            s["text"].strip()
            for c in contracts for s in c["spans"]
            if s["category"] == category and len(s["text"].strip()) >= 60
        ]
        part_a[key] = {"cuad_category": category, **count_group(spans)}

    all_spans = []
    for c in contracts:
        for s in c["spans"]:
            mapped = CUAD_TO_CLM.get(s["category"])
            if mapped is None or len(s["text"].strip()) < 60:
                continue
            all_spans.append((s["category"], s["id"] if "id" in s else c["id"], s["text"].strip()))
    rng = random.Random(args.seed)
    sample = rng.sample(all_spans, min(args.sample, len(all_spans)))
    by_category: dict[str, list[str]] = {}
    for category, _, text in sample:
        by_category.setdefault(category, []).append(text)
    part_b = {
        "seed": args.seed,
        "sample_size": len(sample),
        "by_cuad_category": {cat: count_group(texts) for cat, texts in sorted(by_category.items())},
    }
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "task": "Task I-3 liability direction and flag counts (not accuracy)",
        "disclaimer": (
            "CUAD labels clause presence, not risk. Counts below are direction readings and "
            "flag counts by true CUAD group; no precision, recall or accuracy is claimed."
        ),
        "flag_definition": {
            "analyzer_on": (
                "detect_risks returns at least one finding of type unlimited_liability, "
                "uncapped_damages, liability_uncapped_structured, liability_cap_conflict "
                "or liability_carve_outs with FEATURE_LIABILITY_ANALYZER=1"
            ),
            "analyzer_off": "the same with FEATURE_LIABILITY_ANALYZER unset (default)",
            "direction": (
                "analyze_liability: uncapped, conflicting, capped_with_carve_outs, capped "
                "(amount or formula found), unclear"
            ),
        },
        "part_a_cuad_families": part_a,
        "part_b_seeded_sample": part_b,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps({"part_a": part_a, "sample_size": part_b["sample_size"]}, indent=1))
    print("wrote", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
