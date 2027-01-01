"""Review fixes 4, Part 4: sample and re-check unclear real liability clauses.

Recomputes the 313 liability-related clauses from the 60 real EDGAR contracts
(read-only), selects 40 unclear clauses with a fixed seed, and keeps 30 for
pattern work and 10 as a hold-out.  With ``--after`` it re-reads the same 40
clauses and reports how many are now read.

Usage (from backend/):
    .venv/Scripts/python.exe scripts/review4_liability_patterns.py
    .venv/Scripts/python.exe scripts/review4_liability_patterns.py --after
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "scripts"))

from app.services.ai.clauses import classify_clauses_detailed_batch, extract_clauses  # noqa: E402
from app.services.ai.liability import analyze_liability, is_liability_clause  # noqa: E402
from app.services.parser import parse_document  # noqa: E402

MANIFEST = ROOT / "results" / "task-h-real" / "manifest.csv"
OUT_DIR = ROOT / "results" / "review-fixes-4"
POPULATION = OUT_DIR / "liability_unclear_population.json"
RESULT = OUT_DIR / "liability_real_patterns.json"
BASELINE = OUT_DIR / "liability_sample_baseline.json"
SEED = 20261222
HEADING = __import__("re").compile(r"liabilit|limitation of|cap on|damages|indemnif", __import__("re").I)


def build_population() -> dict:
    rows = list(csv.DictReader(MANIFEST.open(encoding="utf-8")))
    clauses = []
    for row in rows:
        path = ROOT / row["local_path"]
        if not path.exists():
            continue
        _text, _pages, page_text, _mime = parse_document(path.name, path.read_bytes())
        if not page_text:
            continue
        extracted = extract_clauses(page_text)
        details = classify_clauses_detailed_batch(extracted)
        for clause, detail in zip(extracted, details):
            body = clause.get("body") or ""
            heading = clause.get("heading") or ""
            if not (detail["category"] == "limitation_of_liability"
                    or is_liability_clause(body) or HEADING.search(heading)):
                continue
            clauses.append({
                "contract_id": row.get("contract_id") or row.get("accession_number"),
                "file": path.name,
                "heading": heading,
                "page": clause.get("page_number") or 1,
                "body": body,
                "served_category": detail["category"],
            })
    return {"generated_at": datetime.now(timezone.utc).isoformat(), "clauses": clauses}


def facts_row(body: str) -> dict:
    facts = analyze_liability(body)
    return {
        "verdict": facts.verdict,
        "cap_basis": facts.cap_basis,
        "carve_outs": [c["category"] for c in facts.carve_outs],
        "evidence": [e["quote"] for e in facts.evidence[:3]],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--after", action="store_true")
    ap.add_argument("--recompute", action="store_true")
    args = ap.parse_args()
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    if POPULATION.exists() and not args.recompute:
        population = json.loads(POPULATION.read_text(encoding="utf-8"))
    else:
        population = build_population()
        POPULATION.write_text(json.dumps(population, indent=2), encoding="utf-8")

    clauses = population["clauses"]
    unclear = [c for c in clauses if analyze_liability(c["body"]).verdict == "unclear"]
    if BASELINE.exists():
        baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
        sample = baseline["sample"]
        before = {str(r["selection_index"]): r["facts_before"] for r in sample}
        unclear_before = baseline["unclear_before"]
    else:
        rng = random.Random(SEED)
        sample = rng.sample(unclear, 40)
        for i, row in enumerate(sample):
            row["split"] = "dev" if i < 30 else "holdout"
            row["selection_index"] = i
        before = {str(r["selection_index"]): facts_row(r["body"]) for r in sample}
        unclear_before = len(unclear)

    after = {str(r["selection_index"]): facts_row(r["body"]) for r in sample}
    dev = [r for r in sample if r["split"] == "dev"]
    hold = [r for r in sample if r["split"] == "holdout"]
    summary = {
        "population_clauses": len(clauses),
        "unclear_before": unclear_before,
        "unclear_after_all": len(unclear),
        "sample": 40,
        "sample_seed": SEED,
        "dev": len(dev),
        "holdout": len(hold),
        "dev_read_before": sum(before[str(r["selection_index"])]["verdict"] != "unclear" for r in dev),
        "dev_read_after": sum(after[str(r["selection_index"])]["verdict"] != "unclear" for r in dev),
        "holdout_read_before": sum(before[str(r["selection_index"])]["verdict"] != "unclear" for r in hold),
        "holdout_read_after": sum(after[str(r["selection_index"])]["verdict"] != "unclear" for r in hold),
        "verdicts_before": {},
        "verdicts_after": {},
        "dev_changed": [
            r["selection_index"] for r in dev
            if before[str(r["selection_index"])]["verdict"] != after[str(r["selection_index"])]["verdict"]
        ],
    }
    for key in ("facts_before", "facts_after"):
        pass
    for bucket in ("before", "after"):
        counts = {}
        source = before if bucket == "before" else after
        for row in sample:
            verdict = source[str(row["selection_index"])]["verdict"]
            counts[verdict] = counts.get(verdict, 0) + 1
        summary[f"verdicts_{bucket}"] = counts

    output_sample = []
    for row in sample:
        i = str(row["selection_index"])
        output_sample.append({
            "selection_index": row["selection_index"],
            "split": row["split"],
            "contract_id": row["contract_id"],
            "file": row["file"],
            "heading": row["heading"],
            "page": row["page"],
            "body": row["body"],
            "facts_before": before[i],
            "facts_after": after[i],
        })
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": "after" if args.after else "before",
        "task": "Liability reader on 40 unclear real clauses (30 dev, 10 hold-out)",
        "disclaimer": ("Real contracts have no gold liability direction. All values are "
                       "counts of reader verdicts, not accuracy."),
        "summary": summary,
        "sample": output_sample,
    }
    RESULT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    print("wrote", RESULT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
