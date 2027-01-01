"""Task I-3b: liability reader on full extracted clauses (fair test).

The earlier check (task_i_liability_eval.py) fed the reader short CUAD span
fragments. In the product the reader sees whole clauses from the extractor.
This script repeats the check on:

  Part A - CUAD test spans (Uncapped Liability n=15, Cap On Liability n=93,
           n >= 60 characters): the full extracted clause that contains each
           span is passed to the reader. A span with no containing clause falls
           back to the span text and the fallback count is reported.
  Part B - the 60 real SEC EDGAR contracts: every extracted clause that is
           liability-related (served category limitation_of_liability, or body
           mentions liability/damages, or heading mentions liability/cap/
           limitation/damages/indemnity) is passed to the reader.

Reported per group: direction verdicts, direction against the CUAD label
(grouped: capped or capped_with_carve_outs counts as capped; uncapped counts as
uncapped), severity without role and by role, and findings from detect_risks
with FEATURE_LIABILITY_ANALYZER off and on. CUAD labels clause presence, not
risk, so no precision or recall is claimed; the direction counts are reported
as agreement with the CUAD family label.

Read-only: no database connection, no file or row is modified.

Usage (from backend/):
    .venv/Scripts/python.exe scripts/task_i_liability_full_clause.py \
        --manifest ../results/task-h-real/manifest.csv \
        --out ../results/task-i-reconcile/07_liability_full_clause.json
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_ROOT.parent
sys.path.insert(0, str(BACKEND_ROOT))
sys.path.insert(0, str(BACKEND_ROOT / "scripts"))

from app.services.ai.clauses import classify_clauses_detailed_batch, extract_clauses  # noqa: E402
from app.services.ai.liability import analyze_liability, is_liability_clause, liability_direction  # noqa: E402
from app.services.ai.risk import detect_risks  # noqa: E402
from app.services.parser import parse_document  # noqa: E402
from cuad_common import CUAD_TO_CLM, DATASETS_DIR, load_contracts, normalize_text, resolve_cuad_dir  # noqa: E402

LIABILITY_FLAG_TYPES = {
    "unlimited_liability", "uncapped_damages",
    "liability_uncapped_structured", "liability_cap_conflict",
    "liability_carve_outs",
}
HEADING_LIABILITY = re.compile(r"liabilit|limitation of|cap on|damages|indemnif", re.I)
# Transparent subset of the real-contract liability clauses that carry explicit
# cap or exclusion wording, so the reader's coverage can be read separately
# from clauses that merely mention liability.
CAP_LANGUAGE_CUE = re.compile(
    r"shall not exceed|will not exceed|aggregate liability|maximum[^.]{0,20}liability|"
    r"in no event[^.]{0,220}(?:exceed|liable)|limited to|capped|not be (?:held )?liable|"
    r"no liability|exclude[sd]?[^.]{0,60}damages|waive[sd]?[^.]{0,40}(?:limitation|liability cap)",
    re.I,
)


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.open(encoding="utf-8") if line.strip()]


def wilson(successes: int, total: int, z: float = 1.96) -> list[float]:
    if total == 0:
        return [0.0, 0.0]
    p = successes / total
    denom = 1.0 + z * z / total
    centre = (p + z * z / (2 * total)) / denom
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denom
    return [round(max(0.0, centre - margin), 4), round(min(1.0, centre + margin), 4)]


def findings_for(text: str, page: int, heading: str, analyzer: bool) -> list[str]:
    if analyzer:
        os.environ["FEATURE_LIABILITY_ANALYZER"] = "1"
    else:
        os.environ.pop("FEATURE_LIABILITY_ANALYZER", None)
    findings = detect_risks([{
        "body": text,
        "page_number": page,
        "heading": heading,
        "category": "limitation_of_liability",
    }])
    return sorted({f.finding_type for f in findings})


def evaluate_group(texts: list[str], expected: str | None) -> dict:
    directions: Counter = Counter()
    directions_exact: Counter = Counter()
    severities: Counter = Counter()
    role_sev = {"supplier": Counter(), "purchaser": Counter()}
    findings_off: Counter = Counter()
    findings_on: Counter = Counter()
    types_off: Counter = Counter()
    types_on: Counter = Counter()
    grouped_correct = 0
    exact_correct = 0
    for text in texts:
        facts = analyze_liability(text)
        directions[facts.verdict] += 1
        severities[facts.severity] += 1
        for role in ("supplier", "purchaser"):
            role_sev[role][liability_direction(text, role)["severity_by_role"]] += 1
        off_types = findings_for(text, 1, "Liability", analyzer=False)
        on_types = findings_for(text, 1, "Liability", analyzer=True)
        liability_off = [t for t in off_types if t in LIABILITY_FLAG_TYPES]
        liability_on = [t for t in on_types if t in LIABILITY_FLAG_TYPES]
        findings_off["flagged" if liability_off else "not_flagged"] += 1
        findings_on["flagged" if liability_on else "not_flagged"] += 1
        types_off.update(off_types)
        types_on.update(on_types)
        if expected == "capped":
            if facts.verdict in {"capped", "capped_with_carve_outs"}:
                grouped_correct += 1
            if facts.verdict == "capped":
                exact_correct += 1
        elif expected == "uncapped":
            if facts.verdict == "uncapped":
                grouped_correct += 1
                exact_correct += 1
    os.environ.pop("FEATURE_LIABILITY_ANALYZER", None)
    total = len(texts)
    return {
        "clauses": total,
        "directions": dict(directions),
        "severity_no_role": dict(severities),
        "severity_by_role": {role: dict(counter) for role, counter in role_sev.items()},
        "flagged_analyzer_off": dict(findings_off),
        "flagged_analyzer_on": dict(findings_on),
        "finding_types_off": dict(types_off),
        "finding_types_on": dict(types_on),
        "expected_direction": expected,
        "direction_correct_grouped": grouped_correct,
        "direction_correct_grouped_share": round(grouped_correct / total, 4) if total else None,
        "direction_correct_grouped_wilson_95": wilson(grouped_correct, total),
        "direction_correct_exact_capped_only": exact_correct,
        "direction_correct_exact_capped_only_share": round(exact_correct / total, 4) if total else None,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    previous_segmenter = os.environ.get("SEGMENTER")
    os.environ.pop("SEGMENTER", None)  # heading is the served default

    try:
        # ---------------- Part A: CUAD spans on the full containing clause ----
        split = {r["id"]: r["split"] for r in read_jsonl(DATASETS_DIR / "cuad_contracts.jsonl")}
        contracts = {c["id"]: c for c in load_contracts(resolve_cuad_dir(None))}
        test_ids = sorted(cid for cid, s in split.items() if s == "test")
        clauses_by_contract: dict[str, list[tuple[str, str]]] = {}
        for cid in test_ids:
            body = contracts[cid]["text"]
            extracted = extract_clauses([(1, body)])
            clauses_by_contract[cid] = [
                (c["body"], normalize_text(c["body"])) for c in extracted
            ]

        span_texts: dict[str, list[dict]] = {"uncapped_liability": [], "cap_on_liability": []}
        for cid in test_ids:
            contract = contracts[cid]
            for span in contract["spans"]:
                category = span.get("category")
                text = (span.get("text") or "").strip()
                if len(text) < 60:
                    continue
                if category not in {"Uncapped Liability", "Cap On Liability"}:
                    continue
                needle = normalize_text(text)
                containing = next(
                    (body for body, norm in clauses_by_contract[cid] if needle in norm), None
                )
                key = "uncapped_liability" if category == "Uncapped Liability" else "cap_on_liability"
                span_texts[key].append({
                    "contract_id": cid,
                    "span_text": text,
                    "clause_text": containing if containing is not None else text,
                    "matched_to_extracted_clause": containing is not None,
                })

        part_a = {}
        for key, expected in (("uncapped_liability", "uncapped"), ("cap_on_liability", "capped")):
            items = span_texts[key]
            group = evaluate_group([i["clause_text"] for i in items], expected)
            group["cuad_family"] = "Uncapped Liability" if key == "uncapped_liability" else "Cap On Liability"
            if key == "uncapped_liability":
                carve_out_aware = (
                    group["directions"].get("uncapped", 0)
                    + group["directions"].get("capped_with_carve_outs", 0)
                )
                group["direction_correct_carve_out_aware"] = carve_out_aware
                group["direction_correct_carve_out_aware_share"] = (
                    round(carve_out_aware / group["clauses"], 4) if group["clauses"] else None
                )
                group["direction_correct_carve_out_aware_wilson_95"] = wilson(
                    carve_out_aware, group["clauses"]
                )
            group["spans_total"] = len(items)
            group["spans_matched_to_extracted_clause"] = sum(1 for i in items if i["matched_to_extracted_clause"])
            group["spans_fallback_to_span_text"] = sum(1 for i in items if not i["matched_to_extracted_clause"])
            group["matched_clause_length_chars_median"] = sorted(
                len(i["clause_text"]) for i in items
            )[len(items) // 2] if items else 0
            part_a[key] = group

        # ---------------- Part B: liability clauses in 60 real contracts -------
        rows = list(csv.DictReader(Path(args.manifest).open(encoding="utf-8")))
        real_clauses: list[dict] = []
        contracts_scanned = 0
        clauses_scanned = 0
        per_contract = []
        for row in rows:
            path = PROJECT_ROOT / row["local_path"]
            if not path.exists():
                continue
            _text, _pages, page_text, _mime = parse_document(path.name, path.read_bytes())
            if not page_text:
                continue
            contracts_scanned += 1
            clauses = extract_clauses(page_text)
            clauses_scanned += len(clauses)
            details = classify_clauses_detailed_batch(clauses)
            picked = 0
            for clause, detail in zip(clauses, details):
                body = clause.get("body") or ""
                heading = clause.get("heading") or ""
                by_category = detail["category"] == "limitation_of_liability"
                by_body = is_liability_clause(body)
                by_heading = bool(HEADING_LIABILITY.search(heading))
                if not (by_category or by_body or by_heading):
                    continue
                picked += 1
                real_clauses.append({
                    "body": body,
                    "heading": heading,
                    "page": clause.get("page_number") or 1,
                    "served_category": detail["category"],
                    "by_category": by_category,
                    "by_body": by_body,
                    "by_heading": by_heading,
                })
            per_contract.append({"contract_id": row.get("contract_id") or row.get("accession_number"),
                                 "file": path.name, "clauses": len(clauses),
                                 "liability_clauses": picked})

        part_b = evaluate_group([c["body"] for c in real_clauses], None)
        cue_bodies = [c["body"] for c in real_clauses if CAP_LANGUAGE_CUE.search(c["body"])]
        part_b["cap_language_subset"] = {
            "clauses": len(cue_bodies),
            **({k: v for k, v in evaluate_group(cue_bodies, None).items()
                if k in {"directions", "flagged_analyzer_off", "flagged_analyzer_on",
                         "finding_types_on"}}),
        }
        part_b["contracts_scanned"] = contracts_scanned
        part_b["clauses_scanned"] = clauses_scanned
        part_b["liability_clauses"] = len(real_clauses)
        part_b["selection"] = {
            "served_category_limitation_of_liability": sum(1 for c in real_clauses if c["by_category"]),
            "body_mentions_liability_or_damages": sum(1 for c in real_clauses if c["by_body"]),
            "heading_matches": sum(1 for c in real_clauses if c["by_heading"]),
        }
        cat_only = [c["body"] for c in real_clauses if c["by_category"]]
        part_b["category_subset"] = {
            "clauses": len(cat_only),
            **({k: v for k, v in evaluate_group(cat_only, None).items()
                if k in {"directions", "flagged_analyzer_off", "flagged_analyzer_on",
                         "finding_types_off", "finding_types_on"}}),
        }
        part_b["per_contract"] = per_contract

        payload = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "task": "Task I-3b liability reader on full extracted clauses",
            "disclaimer": (
                "CUAD labels clause presence, not risk. Direction counts are agreement with the "
                "CUAD family label (capped or capped_with_carve_outs vs uncapped), not precision "
                "or recall. On real contracts no gold direction exists."
            ),
            "definitions": {
                "part_a": (
                    "CUAD test spans of Uncapped Liability and Cap On Liability (n >= 60 chars) "
                    "evaluated on the full extracted heading-segmenter clause that contains the "
                    "normalised span; the span text is used only when no clause contains it."
                ),
                "part_b": (
                    "60 real SEC EDGAR contracts parsed from results/task-h-real/manifest.csv; "
                    "heading extractor (served default); a clause is liability-related when the "
                    "served classifier label is limitation_of_liability, or the body mentions "
                    "liability/damages, or the heading mentions liability/limitation/cap/damages/indemnity."
                ),
                "flagged": (
                    "detect_risks returns at least one finding of type unlimited_liability, "
                    "uncapped_damages, liability_uncapped_structured, liability_cap_conflict "
                    "or liability_carve_outs, with FEATURE_LIABILITY_ANALYZER unset (off) or "
                    "set to 1 (on)."
                ),
            },
            "part_a_cuad_full_clause": part_a,
            "part_b_real_contracts": part_b,
            "comparison_to_span_fragments": (
                "On span fragments alone (results/task-i-reconcile/liability_eval.json) the reader "
                "gave capped 3 of 15 uncapped-group spans and 9 of 93 cap-group spans, and returned "
                "no finding with the analyzer on or off. The full-clause numbers above show whether "
                "that was a fragment artefact."
            ),
            "reader_update_2026_12_20": (
                "Reader updated to read common cap wording (shall not exceed, aggregate "
                "liability, in no event exceed, limited to, amount greater than), exclusion-only "
                "damages clauses, word amounts and named or specific carve-outs (except for, "
                "excluding, shall not limit). With the flag on it now adds a structured "
                "finding for uncapped/conflicting clauses and a liability_carve_outs finding "
                "for caps with carve-outs. Direction agreement is reported two ways: strict "
                "(capped or capped_with_carve_outs = capped; uncapped = uncapped) and "
                "carve-out aware for the Uncapped Liability family (uncapped or "
                "capped_with_carve_outs, because a carve-out lifts the cap for those claims)."
            ),
        }
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(json.dumps({
            "part_a": {
                k: {
                    "clauses": v["clauses"],
                    "matched": v["spans_matched_to_extracted_clause"],
                    "directions": v["directions"],
                    "correct_grouped": v["direction_correct_grouped_share"],
                    "flagged_off": v["flagged_analyzer_off"],
                    "flagged_on": v["flagged_analyzer_on"],
                    "finding_types_off": v["finding_types_off"],
                    "finding_types_on": v["finding_types_on"],
                }
                for k, v in part_a.items()
            },
            "part_b": {
                "contracts": part_b["contracts_scanned"],
                "clauses_scanned": part_b["clauses_scanned"],
                "liability_clauses": part_b["liability_clauses"],
                "selection": part_b["selection"],
                "directions": part_b["directions"],
                "flagged_off": part_b["flagged_analyzer_off"],
                "flagged_on": part_b["flagged_analyzer_on"],
                "finding_types_off": part_b["finding_types_off"],
                "finding_types_on": part_b["finding_types_on"],
                "severity_by_role": part_b["severity_by_role"],
            },
        }, indent=1))
        print("wrote", out)
        return 0
    finally:
        os.environ.pop("FEATURE_LIABILITY_ANALYZER", None)
        if previous_segmenter is not None:
            os.environ["SEGMENTER"] = previous_segmenter


if __name__ == "__main__":
    raise SystemExit(main())
