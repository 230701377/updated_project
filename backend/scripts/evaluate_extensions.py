"""Score the opt-in extensions against CUAD gold spans.

Ground truth is fixed here, before any score is computed:

* Liability reader: CUAD ``Cap On Liability`` spans must be read as ``capped``
  and CUAD ``Uncapped Liability`` spans as ``uncapped``. The unit is one gold
  span (the text CUAD marks), not a whole contract.
* Segmentation v2: a mapped CUAD gold span is "contained" if its normalised text
  appears in at least one segment, and "isolated" if it appears in exactly one.
  v1 (the deployed extractor) and v2 (``refine_segments``) are compared on the
  same contracts.
* Dependency-aware retrieval: CUAD annotates clause *categories*, not links
  between clauses, so no usable link-level ground truth exists. This script
  reports that gap and does not invent a score. The smallest useful annotation
  set is written in the report.

Outputs ``results/task-2.3-extensions/report.json`` and ``README.md``.
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from cuad_common import (  # noqa: E402
    CUAD_TO_CLM,
    MIN_CLAUSE_CHARS,
    document_labels,
    load_contracts,
    normalize_text,
    resolve_cuad_dir,
)
from app.services.ai.clauses import extract_clauses  # noqa: E402
from app.services.ai.liability import analyze_liability  # noqa: E402
from app.services.ai.segmentation import refine_segments  # noqa: E402

OUT = BACKEND_ROOT.parent / "results" / "task-2.3-extensions"


def wilson(successes: int, total: int, z: float = 1.96) -> list[float]:
    if total == 0:
        return [0.0, 0.0]
    p = successes / total
    denom = 1.0 + z * z / total
    centre = (p + z * z / (2 * total)) / denom
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denom
    return [round(max(0.0, centre - margin), 4), round(min(1.0, centre + margin), 4)]


def test_contract_ids() -> set[str]:
    path = BACKEND_ROOT / "ml" / "datasets" / "cuad_clauses.jsonl"
    ids = set()
    for line in path.read_text(encoding="utf-8").split("\n"):
        if not line.strip():
            continue
        row = json.loads(line)
        if row["split"] == "test":
            ids.add(row["contract_id"])
    return ids


def _liability_pass(contracts: list[dict], use_clause_context: bool) -> dict:
    capped_total = capped_ok = 0
    uncapped_total = uncapped_ok = 0
    matched_clause = 0
    failures = []
    for contract in contracts:
        bodies = []
        if use_clause_context:
            pages = [(1, contract["text"])]
            bodies = [(c["body"], normalize_text(c["body"]))
                      for c in extract_clauses(pages)]
        for span in contract["spans"]:
            category = span.get("category")
            raw = (span.get("text") or "").strip()
            if len(raw) < 20:
                continue
            texts = [raw]
            if use_clause_context:
                needle = normalize_text(raw)
                texts = [body for body, normalised in bodies if needle in normalised] or [raw]
                matched_clause += texts[0] != raw
            expected = "capped" if category == "Cap On Liability" else "uncapped"
            if category not in {"Cap On Liability", "Uncapped Liability"}:
                continue
            verdicts = [analyze_liability(text).verdict for text in texts]
            correct = expected in verdicts
            if expected == "capped":
                capped_total += 1
                capped_ok += correct
            else:
                uncapped_total += 1
                uncapped_ok += correct
            if not correct:
                failures.append({"category": category, "verdicts": verdicts,
                                 "expected": expected, "text": texts[0][:160]})
    total, ok = capped_total + uncapped_total, capped_ok + uncapped_ok
    return {
        "unit": "one CUAD gold span",
        "gold_spans_matched_to_a_clause": matched_clause if use_clause_context else None,
        "text_evaluated": ("the extracted clause that contains the gold span"
                           if use_clause_context else "the CUAD span text alone"),
        "capped_spans": {"total": capped_total, "verdict_capped": capped_ok},
        "uncapped_spans": {"total": uncapped_total, "verdict_uncapped": uncapped_ok},
        "accuracy": round(ok / total, 4) if total else None,
        "accuracy_wilson_95": wilson(ok, total),
        "failures": failures[:10],
        "failure_count": len(failures),
    }


def liability_scores(contracts: list[dict]) -> dict:
    # Primary protocol: the extracted clause around the span. CUAD span text is
    # an annotation excerpt and often stops before the monetary cap, so scoring
    # the excerpt alone would measure the annotation boundary, not the reader.
    primary = _liability_pass(contracts, use_clause_context=True)
    span_only = _liability_pass(contracts, use_clause_context=False)
    return {"clause_context": primary, "span_text_only": span_only,
            "primary_protocol": "clause_context"}


def segmentation_scores(contracts: list[dict]) -> dict:
    v1_total = v1_found = v1_isolated = 0
    v2_total = v2_found = v2_isolated = 0
    v1_counts, v2_counts = [], []
    per_category: dict[str, dict] = {}
    for contract in contracts:
        pages = [(1, contract["text"])]
        clauses = extract_clauses(pages)
        segments = refine_segments(clauses, pages)
        v1_counts.append(len(clauses))
        v2_counts.append(len(segments))
        bodies_v1 = [normalize_text(c["body"]) for c in clauses]
        bodies_v2 = [normalize_text(c["body"]) for c in segments]
        for span in contract["spans"]:
            category = CUAD_TO_CLM.get(span.get("category"))
            text = (span.get("text") or "").strip()
            if category is None or len(text) < MIN_CLAUSE_CHARS:
                continue
            needle = normalize_text(text)
            v1_total += 1
            v2_total += 1
            hits1 = sum(1 for body in bodies_v1 if needle in body)
            hits2 = sum(1 for body in bodies_v2 if needle in body)
            v1_found += hits1 > 0
            v1_isolated += hits1 == 1
            v2_found += hits2 > 0
            v2_isolated += hits2 == 1
            stats = per_category.setdefault(category, {"total": 0, "v1": 0, "v2": 0})
            stats["total"] += 1
            stats["v1"] += hits1 > 0
            stats["v2"] += hits2 > 0
    return {
        "unit": "one mapped CUAD gold span",
        "contracts": len(contracts),
        "gold_spans": v1_total,
        "v1_deployed_extractor": {
            "contained": v1_found, "recall": round(v1_found / v1_total, 4) if v1_total else None,
            "isolated_in_one_segment": v1_isolated,
            "isolated_share": round(v1_isolated / v1_total, 4) if v1_total else None,
        },
        "v2_refine_segments": {
            "contained": v2_found, "recall": round(v2_found / v2_total, 4) if v2_total else None,
            "isolated_in_one_segment": v2_isolated,
            "isolated_share": round(v2_isolated / v2_total, 4) if v2_total else None,
        },
        "clauses_per_contract": {
            "v1_median": int(statistics.median(v1_counts)) if v1_counts else 0,
            "v2_median": int(statistics.median(v2_counts)) if v2_counts else 0,
        },
        "per_category": per_category,
        "flag": "FEATURE_SEGMENTATION_V2=1 enables v2 in the served path; this script calls refine_segments directly",
    }


def dependency_gap(contracts: list[dict]) -> dict:
    contracts_with_cap_and_uncapped = 0
    for contract in contracts:
        categories = {s.get("category") for s in contract["spans"]}
        if {"Cap On Liability", "Uncapped Liability"} <= categories:
            contracts_with_cap_and_uncapped += 1
    return {
        "status": "no usable ground truth",
        "why": ("CUAD annotates clause categories, not links between clauses. "
                "There is no label that says 'this cap must be read with that "
                "exception', so any precision/recall number would be invented."),
        "proxy_count": {
            "test_contracts_with_both_cap_and_uncapped_spans": contracts_with_cap_and_uncapped,
            "note": "Context only; this is not a dependency-link label.",
        },
        "smallest_useful_annotation_set": {
            "contracts": 25,
            "pairs_per_contract": 2,
            "total_pairs": 50,
            "instructions": ("For each pair, mark the source clause (for example the "
                             "liability cap) and the clause that must be read with it "
                             "(carve-out, indemnity, survival). Record the edge type. "
                             "A lawyer can do this from the existing clause view in "
                             "about one hour."),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cuad-dir", type=Path, default=None)
    args = parser.parse_args()

    cuad_dir = resolve_cuad_dir(args.cuad_dir)
    contracts = {c["id"]: c for c in load_contracts(cuad_dir)}
    ids = sorted(test_contract_ids())
    test_contracts = [contracts[cid] for cid in ids if cid in contracts]
    print(f"test contracts: {len(test_contracts)}")

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "dataset": "CUAD v1, contract-held-out test split (same ids as the clause benchmark)",
        "test_contracts": len(test_contracts),
        "liability_reader": liability_scores(test_contracts),
        "segmentation": segmentation_scores(test_contracts),
        "dependency_retrieval": dependency_gap(test_contracts),
        "default_pipeline_unchanged": (
            "All three extensions stay opt-in (FEATURE_LIABILITY_ANALYZER, "
            "FEATURE_SEGMENTATION_V2, RAG dependency path). This script calls "
            "them directly and does not change a served default."
        ),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

    liab = report["liability_reader"]["clause_context"]
    liab_span = report["liability_reader"]["span_text_only"]
    seg = report["segmentation"]
    lines = [
        "# Task 2.3 - score the opt-in extensions",
        "",
        f"Generated: {report['generated_at']}  ",
        "Command: `.venv/Scripts/python.exe scripts/evaluate_extensions.py`  ",
        "Raw output: `results/task-2.3-extensions/report.json`",
        "",
        "## Liability reader (CUAD gold spans)",
        "",
        f"- Cap On Liability spans read as capped: {liab['capped_spans']['verdict_capped']}"
        f"/{liab['capped_spans']['total']}",
        f"- Uncapped Liability spans read as uncapped: {liab['uncapped_spans']['verdict_uncapped']}"
        f"/{liab['uncapped_spans']['total']}",
        f"- Accuracy on the containing clause: {liab['accuracy']} (Wilson 95% CI {liab['accuracy_wilson_95']})",
        f"- Accuracy on the span text alone: {liab_span['accuracy']} "
        f"(Wilson 95% CI {liab_span['accuracy_wilson_95']})",
        "",
        "## Segmentation v2 (same contracts, same gold spans)",
        "",
        f"- Gold spans: {seg['gold_spans']}",
        f"- v1 contained: {seg['v1_deployed_extractor']['contained']} "
        f"({seg['v1_deployed_extractor']['recall']})",
        f"- v2 contained: {seg['v2_refine_segments']['contained']} "
        f"({seg['v2_refine_segments']['recall']})",
        f"- Median clauses per contract: v1 {seg['clauses_per_contract']['v1_median']}, "
        f"v2 {seg['clauses_per_contract']['v2_median']}",
        "",
        "## Dependency-aware retrieval",
        "",
        f"Status: **{report['dependency_retrieval']['status']}**. "
        f"{report['dependency_retrieval']['why']}",
        "",
        f"Smallest useful annotation set: {report['dependency_retrieval']['smallest_useful_annotation_set']['total_pairs']} "
        "labelled pairs from 25 contracts.",
        "",
        "The default pipeline is unchanged; every extension is opt-in.",
    ]
    (OUT / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({"liability": liab["accuracy"], "segmentation_v1": seg["v1_deployed_extractor"]["recall"],
                      "segmentation_v2": seg["v2_refine_segments"]["recall"]}, indent=2))
    print(f"Saved -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
