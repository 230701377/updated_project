"""Task H-4: build the blind human-label kits for the real contracts.

Reads the clauses and risk findings of the study contracts in the disposable
``contracts_realstudy`` database and writes a kit under
``results/task-h-real/human_kit/``:

* 200 clauses, sampled to be balanced across the 11 mapped CUAD labels plus
  ``other``, with a fixed share of low-confidence (uncertain) clauses;
* a blank second-annotator copy of the same 200 clauses;
* 40 risk findings with the clause text and the mitigation text, to judge
  "reasonable / not reasonable / unclear" and "mitigation useful / not useful";
* one-line label definitions, a guide with a time estimate, and a separate
  predictions file for the scorer (NOT shown to annotators - the task is blind).

No human labels are filled in. All label columns are empty.

Usage (from backend/):
    .venv/Scripts/python.exe scripts/h_real_build_kit.py \
        --db-url postgresql+psycopg2://contracts:contracts@localhost:5432/contracts_realstudy
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
ROOT_DIR = BACKEND_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))

OUT_DIR = ROOT_DIR / "results" / "task-h-real"
KIT_DIR = OUT_DIR / "human_kit"
SEED = 20261218

MAPPED_LABELS = [
    "assignment", "audit_rights", "exclusivity", "governing_law", "insurance",
    "intellectual_property", "limitation_of_liability", "non_compete",
    "non_solicitation", "termination", "warranty",
]
LABEL_CHOICES = MAPPED_LABELS + ["other", "unclear"]

LABEL_DEFINITIONS = {
    "assignment": "Rules on whether a party may transfer the contract or its rights and duties to another party (anti-assignment, permitted assignees).",
    "audit_rights": "Rights of one party to inspect, audit or receive records about the other party's books, systems or compliance.",
    "exclusivity": "A promise not to deal with other parties, or an appointment as exclusive supplier, distributor or licensee (not a patent/trademark licence grant).",
    "governing_law": "The law that governs the contract (for example 'laws of the State of New York').",
    "insurance": "An obligation to carry insurance (type, limits, insurer, additional insured).",
    "intellectual_property": "Ownership, assignment or licence of intellectual property, software, trademarks or work product (licence grant, IP ownership, joint IP).",
    "limitation_of_liability": "A cap on liability, exclusion of damages, or a statement that liability is uncapped (limitation of liability).",
    "non_compete": "A restriction on a party competing with the other party in a market or territory.",
    "non_solicitation": "A restriction on soliciting or hiring the other party's employees, or on soliciting its customers.",
    "termination": "When and how a party may end the contract (for breach, for convenience, for cause, notice of termination).",
    "warranty": "A promise or representation that goods, services or software meet a standard, and the duration or disclaimer of that promise.",
    "other": "Any clause that fits none of the 11 labels above (payment terms, notices, definitions, confidentiality, indemnification, boilerplate, and so on).",
    "unclear": "You cannot decide from the clause text alone (too short, truncated, unreadable, or two labels fit equally). Use this rarely.",
}

FINDING_COLUMNS = [
    "finding_id", "contract_code", "clause_text", "finding_title", "finding_severity",
    "finding_description", "finding_evidence", "mitigation", "mitigation_steps",
    "finding_reasonable", "mitigation_useful", "notes",
]
FINDING_CHOICES = {
    "finding_reasonable": "reasonable / not reasonable / unclear",
    "mitigation_useful": "useful / not useful / unclear",
}

TIMES_ESTIMATE = {
    "clauses_per_hour_at_45s": 80,
    "clause_task_estimate": "200 clauses x about 45 seconds = about 2.5 hours (range 1.5 to 3.5 hours)",
    "finding_task_estimate": "40 findings x about 1 minute = about 40 minutes (range 30 to 60 minutes)",
    "second_annotator": "same as the first clause annotator (all 200 clauses), so the two annotators can be compared",
}


def pct(values, q):
    if not values:
        return None
    s = sorted(values)
    if len(s) == 1:
        return round(float(s[0]), 4)
    k = (len(s) - 1) * q
    lo = int(k)
    hi = min(lo + 1, len(s) - 1)
    return round(float(s[lo] + (s[hi] - s[lo]) * (k - lo)), 4)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db-url", required=True)
    ap.add_argument("--kit-dir", default=str(KIT_DIR))
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--clauses", type=int, default=200)
    ap.add_argument("--findings", type=int, default=40)
    ap.add_argument("--per-label", type=int, default=15)
    ap.add_argument("--other-count", type=int, default=35)
    args = ap.parse_args()
    if "contracts_realstudy" not in args.db_url:
        raise SystemExit("refusing: --db-url must point to the disposable contracts_realstudy database")
    kit = Path(args.kit_dir)
    kit.mkdir(parents=True, exist_ok=True)
    rng = random.Random(args.seed)

    from sqlalchemy import create_engine, text

    from app.services.ai.clauses import classify_clause_hybrid, classify_clause_prototype
    from app.services.ai.ml_clause_classifier import MLClauseClassifier

    engine = create_engine(args.db_url)
    with engine.connect() as conn:
        clause_rows = conn.execute(
            text(
                "SELECT cl.id, ct.title, cl.body, cl.category, cl.confidence, "
                "cl.classification_source, cl.needs_review, cl.page_number "
                "FROM clauses cl JOIN contracts ct ON ct.id = cl.contract_id "
                "WHERE ct.title LIKE 'Real study %' ORDER BY cl.id"
            )
        ).fetchall()
        finding_rows = conn.execute(
            text(
                "SELECT rf.id, ct.title, cl.body AS clause_body, rf.title, rf.severity, "
                "rf.description, rf.evidence, rf.mitigation, rf.mitigation_steps, "
                "rf.source_excerpt, rf.detector_version, rf.review_status "
                "FROM risk_findings rf JOIN contracts ct ON ct.id = rf.contract_id "
                "LEFT JOIN clauses cl ON cl.id = rf.clause_id "
                "WHERE ct.title LIKE 'Real study %' ORDER BY rf.id"
            )
        ).fetchall()
    if not clause_rows:
        raise SystemExit("no clauses found for 'Real study %' contracts in contracts_realstudy")

    titles = sorted({r[1] for r in clause_rows})
    code_of = {t: f"C{i + 1:02d}" for i, t in enumerate(titles)}

    # ---- classifier predictions (kept in a separate file, not shown to annotators)
    served = MLClauseClassifier(model_choice="served")
    svm = MLClauseClassifier(model_choice="svm_calibrated")
    if not served.is_available or not svm.is_available:
        raise SystemExit("clause model artifact missing (served or svm_calibrated)")
    bodies = [r[2] or "" for r in clause_rows]
    served_pred = served.predict_batch(bodies)
    svm_pred = svm.predict_batch(bodies)

    def to12(label: str) -> str:
        return label if label in MAPPED_LABELS else "other"

    preds = []
    for i, r in enumerate(clause_rows):
        hyb = classify_clause_hybrid(r[2] or "")
        pro = classify_clause_prototype(r[2] or "")
        sp = served_pred[i] or ("other", 0.0)
        vp = svm_pred[i] or ("other", 0.0)
        preds.append(
            {
                "db_clause_id": str(r[0]),
                "served_label": sp[0],
                "served_label_12": to12(sp[0]),
                "served_prob": round(float(sp[1]), 4),
                "svm_label": vp[0],
                "svm_label_12": to12(vp[0]),
                "svm_prob": round(float(vp[1]), 4),
                "hybrid_label": to12(hyb[0]),
                "hybrid_flag": bool(hyb[2]),
                "prototype_label": to12(pro[0]),
                "pipeline_category": r[3] or "",
                "pipeline_confidence": round(float(r[4] or 0.0), 4),
                "pipeline_source": r[5] or "",
                "needs_review": bool(r[6]),
            }
        )

    # ---- clause sampling: balanced over 11 labels + other, with uncertain ones
    strata = defaultdict(list)
    for i, p in enumerate(preds):
        strata[p["served_label_12"]].append(i)

    quota = {lab: args.per_label for lab in MAPPED_LABELS}
    quota["other"] = args.other_count
    chosen = []
    strata_note = {}
    deficits = 0
    used = set()
    for lab in MAPPED_LABELS + ["other"]:
        pool = strata.get(lab, [])
        # uncertain first: lowest served probability (and needs_review flag)
        pool_sorted = sorted(pool, key=lambda i: (not preds[i]["needs_review"], preds[i]["served_prob"], i))
        take = min(quota[lab], len(pool_sorted))
        uncertain_target = min(take, max(int(round(take * 0.4)), 0))
        low = pool_sorted[:uncertain_target]
        rest = [i for i in pool_sorted if i not in set(low)]
        rng.shuffle(rest)
        picked = low + rest[: take - len(low)]
        if len(picked) < quota[lab]:
            deficits += quota[lab] - len(picked)
        chosen.extend((lab, i) for i in picked)
        used.update(picked)
        strata_note[lab] = {
            "available": len(pool),
            "target": quota[lab],
            "selected": len(picked),
            "selected_low_confidence": sum(1 for i in picked if preds[i]["served_prob"] < 0.45 or preds[i]["needs_review"]),
        }
    # fill a deficit from the remaining pool (seeded shuffle), if any
    if len(chosen) < args.clauses:
        remaining = [i for i in range(len(clause_rows)) if i not in used]
        rng.shuffle(remaining)
        for i in remaining[: args.clauses - len(chosen)]:
            chosen.append((preds[i]["served_label_12"], i))
            used.add(i)
            strata_note[preds[i]["served_label_12"]]["selected"] += 1
    chosen = chosen[: args.clauses]
    rng.shuffle(chosen)

    # stable clause ids
    clause_rows_out = []
    predictions_out = []
    for k, (lab, i) in enumerate(chosen, start=1):
        cid = f"CL-{k:03d}"
        r = clause_rows[i]
        clause_rows_out.append(
            {
                "clause_id": cid,
                "contract_code": code_of[r[1]],
                "clause_text": r[2] or "",
                "human_label": "",
                "notes": "",
            }
        )
        p = dict(preds[i])
        p["clause_id"] = cid
        p["contract_code"] = code_of[r[1]]
        p["sample_stratum"] = lab
        p["page_number"] = r[7]
        predictions_out.append(p)

    def write_csv(path: Path, fieldnames, rows):
        with path.open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=fieldnames)
            w.writeheader()
            for row in rows:
                w.writerow({k: row.get(k, "") for k in fieldnames})

    clause_fields = ["clause_id", "contract_code", "clause_text", "human_label", "notes"]
    write_csv(kit / "clauses_annotator1.csv", clause_fields, clause_rows_out)
    write_csv(kit / "clauses_annotator2.csv", clause_fields, clause_rows_out)
    pred_fields = [
        "clause_id", "contract_code", "sample_stratum", "db_clause_id",
        "served_label", "served_label_12", "served_prob",
        "svm_label", "svm_label_12", "svm_prob",
        "hybrid_label", "hybrid_flag", "prototype_label",
        "pipeline_category", "pipeline_confidence", "pipeline_source", "needs_review",
        "page_number",
    ]
    write_csv(kit / "clause_predictions.csv", pred_fields, predictions_out)

    # ---- findings sampling
    with_mit = [r for r in finding_rows if (r[7] or "").strip()]
    pool = with_mit if len(with_mit) >= args.findings else list(finding_rows)
    pool = list(pool)
    rng.shuffle(pool)
    selected_findings = pool[: args.findings]
    findings_out = []
    for k, r in enumerate(selected_findings, start=1):
        clause_body = (r[2] or "").strip() or (r[9] or "").strip()
        findings_out.append(
            {
                "finding_id": f"FD-{k:02d}",
                "contract_code": code_of.get(r[1], "C??"),
                "clause_text": clause_body[:1500],
                "finding_title": r[3] or "",
                "finding_severity": r[4] or "",
                "finding_description": (r[5] or "")[:1200],
                "finding_evidence": (r[6] or r[9] or "")[:800],
                "mitigation": (r[7] or "")[:1200],
                "mitigation_steps": (r[8] or "")[:1200],
                "finding_reasonable": "",
                "mitigation_useful": "",
                "notes": "",
            }
        )
    write_csv(kit / "findings_annotator1.csv", FINDING_COLUMNS, findings_out)

    # ---- label definitions
    lines = ["# Clause label definitions", "",
             "Use one label from this list for each clause in `clauses_annotator1.csv`",
             "(second annotator: `clauses_annotator2.csv`). Write the label exactly as shown.",
             "Read only the clause text. Do not look at `clause_predictions.csv`.", ""]
    for lab in LABEL_CHOICES:
        lines.append(f"- **{lab}**: {LABEL_DEFINITIONS[lab]}")
    (kit / "label_definitions.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    # ---- README guide
    n_uncertain = sum(1 for p in predictions_out if p["needs_review"] or p["served_prob"] < 0.45)
    readme = f"""# Blind human-label kit - real SEC contracts (Task H-4)

This kit asks people to label 200 clauses and 40 risk findings from the 60
real SEC EDGAR contracts in the study database. No labels are filled in.
Nobody has labelled these clauses or findings yet. The system labels are
hidden in a separate file so the task is blind.

## Files

- `clauses_annotator1.csv` - 200 clauses for annotator A. Fill `human_label`
  with one label from `label_definitions.md` (or `unclear`). Free text in `notes`.
- `clauses_annotator2.csv` - the same 200 clauses for annotator B. Annotator B
  must work without seeing annotator A's labels.
- `label_definitions.md` - the 12 labels plus `other` and `unclear`, one line each.
- `findings_annotator1.csv` - 40 risk findings. Fill `finding_reasonable`
  (reasonable / not reasonable / unclear) and `mitigation_useful`
  (useful / not useful / unclear).
- `clause_predictions.csv` - classifier outputs for scoring. DO NOT show this
  file to annotators.
- `kit_manifest.json` - how the sample was drawn (counts, strata, seed).

## Time estimate

- Clauses: 200 clauses x about 45 seconds = about 2.5 hours (range 1.5-3.5 h).
- Findings: 40 findings x about 1 minute = about 40 minutes (range 30-60 min).
- Second annotator: the same time as the first (all 200 clauses).

## Rules

1. Read only the clause text (and, for findings, the finding and mitigation text).
2. Pick one label for each row. Use `other` when no listed label fits, and
   `unclear` only when the text is too short, cut off or truly ambiguous.
3. Do not change the row order or the IDs. Save the file as CSV with UTF-8.
4. If you stop early, that is fine: leave the rest empty. The scorer uses only
   filled rows and reports how many were filled.

## Scoring

After the sheets come back, run from `backend/`:

    .venv/Scripts/python.exe scripts/h_real_score_kit.py \\
        --kit-dir ../results/task-h-real/human_kit

The scorer reports accuracy, macro-F1, per-label recall and Cohen's kappa for
each classifier against the human labels, inter-annotator agreement when both
copies are filled, and counts with Wilson 95% intervals for the 40 findings.
The findings sheet is a **spot check, not a precision measurement** (40
convenience-sampled findings, no probability sampling).

## Sample (measured at build time)

- Clauses: {len(clause_rows_out)} from {len(titles)} contracts.
- Low-confidence or needs-review clauses in the sample: {n_uncertain} ({n_uncertain / max(1, len(clause_rows_out)):.1%}).
- Findings: {len(findings_out)} (of {len(finding_rows)} findings in the study database; {len(with_mit)} carry a mitigation block).
- Seed: {args.seed}. Strata by served label: see `kit_manifest.json`.
"""
    (kit / "README.md").write_text(readme, encoding="utf-8")

    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "database": "contracts_realstudy",
        "seed": args.seed,
        "contracts_in_study": len(titles),
        "contract_codes": {code_of[t]: t for t in titles},
        "clauses_available": len(clause_rows),
        "clauses_requested": args.clauses,
        "clauses_sampled": len(clause_rows_out),
        "clauses_low_confidence_or_needs_review": n_uncertain,
        "clause_strata": strata_note,
        "clause_deficits_filled_from_wider_pool": deficits,
        "clause_choices": LABEL_CHOICES,
        "label_definitions": LABEL_DEFINITIONS,
        "findings_available": len(finding_rows),
        "findings_with_mitigation_available": len(with_mit),
        "findings_sampled": len(findings_out),
        "findings_sampled_with_mitigation": sum(1 for f in findings_out if f["mitigation"].strip()),
        "finding_columns_to_fill": FINDING_CHOICES,
        "times_estimate": TIMES_ESTIMATE,
        "labels_filled_by_builder": 0,
        "predictions_file": "clause_predictions.csv (not for annotators)",
        "notes": "sampling is by the served model label (stratified); it is not a random sample of all clauses",
    }
    (kit / "kit_manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: manifest[k] for k in (
        "clauses_available", "clauses_sampled", "clauses_low_confidence_or_needs_review",
        "clause_deficits_filled_from_wider_pool", "findings_available",
        "findings_with_mitigation_available", "findings_sampled",
        "findings_sampled_with_mitigation")}, indent=2))
    print("kit written to", kit)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
