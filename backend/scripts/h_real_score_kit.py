"""Task H-4: score returned blind human-label sheets (real contracts).

Reads the sheets under ``results/task-h-real/human_kit/`` after annotators fill
them. Never fills or invents labels: if no row is labelled, it prints
"no labels filled" and writes nothing but a status file.

Clauses
-------
Reference labels are annotator 1 (rows labelled ``unclear`` are reported and
left out of accuracy). For each classifier in ``clause_predictions.csv``
(served, svm_calibrated, hybrid, prototype), mapped to the 12-label space
(11 mapped CUAD labels + other), reports: accuracy, macro-F1, per-label
recall, and Cohen's kappa against the human labels. If annotator 2 filled
labels, reports inter-annotator raw agreement and kappa on rows both labelled.

Findings
--------
Counts and percentages with Wilson 95% intervals for ``finding_reasonable``
(reasonable / not reasonable) and ``mitigation_useful`` (useful / not useful);
``unclear`` is counted separately. This is a SPOT CHECK, NOT A PRECISION
MEASUREMENT: the 40 findings are a convenience sample and there is one rater.

Usage (from backend/):
    .venv/Scripts/python.exe scripts/h_real_score_kit.py \
        --kit-dir ../results/task-h-real/human_kit
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
ROOT_DIR = BACKEND_DIR.parent
DEFAULT_KIT = ROOT_DIR / "results" / "task-h-real" / "human_kit"

MAPPED_LABELS = [
    "assignment", "audit_rights", "exclusivity", "governing_law", "insurance",
    "intellectual_property", "limitation_of_liability", "non_compete",
    "non_solicitation", "termination", "warranty",
]
LABELS_12 = MAPPED_LABELS + ["other"]
CLASSIFIERS = [
    ("served", "served_label_12"),
    ("svm_calibrated", "svm_label_12"),
    ("hybrid", "hybrid_label"),
    ("prototype", "prototype_label"),
]


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def wilson(successes: int, total: int, z: float = 1.96) -> list[float] | None:
    if total == 0:
        return None
    p = successes / total
    denom = 1.0 + z * z / total
    centre = (p + z * z / (2 * total)) / denom
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denom
    return [round(max(0.0, centre - margin), 4), round(min(1.0, centre + margin), 4)]


def kappa(a: list[str], b: list[str]) -> float | None:
    n = len(a)
    if n == 0:
        return None
    po = sum(1 for x, y in zip(a, b) if x == y) / n
    ca, cb = Counter(a), Counter(b)
    pe = sum((ca[k] / n) * (cb[k] / n) for k in set(ca) | set(cb))
    if pe >= 1.0:
        return 1.0
    return round((po - pe) / (1 - pe), 4)


def norm_label(value: str) -> str:
    return (value or "").strip().lower().replace("-", "_").replace(" ", "_")


def score_clauses(rows1, rows2, predictions):
    filled = []
    unclear = 0
    invalid = []
    for row in rows1:
        lab = norm_label(row.get("human_label", ""))
        if not lab:
            continue
        if lab == "unclear":
            unclear += 1
            continue
        if lab not in LABELS_12:
            invalid.append({"clause_id": row.get("clause_id"), "value": row.get("human_label")})
            continue
        filled.append((row["clause_id"], lab))
    if not filled:
        return None, unclear, invalid

    pred_by_id = {r["clause_id"]: r for r in predictions}
    y_true = [lab for _, lab in filled]
    out = {
        "labelled_rows": len(filled),
        "unclear_rows": unclear,
        "invalid_labels": invalid,
        "label_counts_human": dict(Counter(y_true).most_common()),
        "classifiers": {},
    }
    for name, col in CLASSIFIERS:
        y_pred = [pred_by_id.get(cid, {}).get(col, "") for cid, _ in filled]
        y_pred = [p if p in LABELS_12 else "other" for p in y_pred]
        correct = sum(1 for g, p in zip(y_true, y_pred) if g == p)
        per_label = {}
        for lab in LABELS_12:
            idx = [i for i, g in enumerate(y_true) if g == lab]
            if not idx:
                per_label[lab] = {"support": 0, "recall": None}
                continue
            hit = sum(1 for i in idx if y_pred[i] == lab)
            per_label[lab] = {"support": len(idx), "recall": round(hit / len(idx), 4)}
        out["classifiers"][name] = {
            "accuracy": round(correct / len(y_true), 4),
            "accuracy_ci95": wilson(correct, len(y_true)),
            "cohen_kappa": kappa(y_true, y_pred),
            "per_label_recall": per_label,
            "predicted_label_counts": dict(Counter(y_pred).most_common()),
        }
    try:
        from sklearn.metrics import f1_score

        for name in out["classifiers"]:
            col = dict(CLASSIFIERS)[name]
            y_pred = [pred_by_id.get(cid, {}).get(col, "") for cid, _ in filled]
            y_pred = [p if p in LABELS_12 else "other" for p in y_pred]
            out["classifiers"][name]["macro_f1"] = round(float(
                f1_score(y_true, y_pred, labels=LABELS_12, average="macro", zero_division=0)), 4)
    except Exception as exc:  # pragma: no cover
        out["macro_f1_error"] = str(exc)

    # inter-annotator agreement
    if rows2:
        b_by_id = {}
        for row in rows2:
            lab = norm_label(row.get("human_label", ""))
            if lab and lab != "unclear" and lab in LABELS_12:
                b_by_id[row["clause_id"]] = lab
        common = [(cid, lab) for cid, lab in filled if cid in b_by_id]
        if common:
            a_labs = [lab for _, lab in common]
            b_labs = [b_by_id[cid] for cid, _ in common]
            agree = sum(1 for x, y in zip(a_labs, b_labs) if x == y)
            out["inter_annotator"] = {
                "overlap_rows": len(common),
                "raw_agreement": round(agree / len(common), 4),
                "cohen_kappa": kappa(a_labs, b_labs),
            }
    return out, unclear, invalid


def score_findings(rows):
    if not rows:
        return None
    reason_c = Counter()
    mit_c = Counter()
    for row in rows:
        r = norm_label(row.get("finding_reasonable", ""))
        m = norm_label(row.get("mitigation_useful", ""))
        if r:
            reason_c[r] += 1
        if m:
            mit_c[m] += 1
    if not reason_c and not mit_c:
        return None

    def block(counter):
        reasonable = counter.get("reasonable", 0) + counter.get("useful", 0)
        negative_keys = ("not_reasonable", "not_useful")
        negative = sum(counter.get(k, 0) for k in negative_keys)
        unclear = counter.get("unclear", 0)
        labelled = reasonable + negative
        total = sum(counter.values())
        return {
            "counts": dict(counter),
            "filled": total,
            "clear_judgements": labelled,
            "positive": reasonable,
            "positive_share_of_clear": round(reasonable / labelled, 4) if labelled else None,
            "positive_share_ci95": wilson(reasonable, labelled),
            "negative": negative,
            "negative_share_of_clear": round(negative / labelled, 4) if labelled else None,
            "negative_share_ci95": wilson(negative, labelled),
            "unclear": unclear,
        }

    return {
        "rows_in_sheet": len(rows),
        "rows_with_any_judgement": sum(
            1 for r in rows if norm_label(r.get("finding_reasonable", "")) or norm_label(r.get("mitigation_useful", ""))),
        "finding_reasonable": block(reason_c),
        "mitigation_useful": block(mit_c),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kit-dir", default=str(DEFAULT_KIT))
    ap.add_argument("--annotator1", default="clauses_annotator1.csv")
    ap.add_argument("--annotator2", default="clauses_annotator2.csv")
    ap.add_argument("--findings", default="findings_annotator1.csv")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    kit = Path(args.kit_dir)
    out_path = Path(args.out) if args.out else kit / "scores.json"

    rows1 = read_csv(kit / args.annotator1)
    rows2 = read_csv(kit / args.annotator2)
    findings_rows = read_csv(kit / args.findings)
    predictions = read_csv(kit / "clause_predictions.csv")

    clause_scores, unclear, invalid = score_clauses(rows1, rows2, predictions)
    finding_scores = score_findings(findings_rows)

    if clause_scores is None and finding_scores is None:
        print("no labels filled: the clause sheet has no human_label values and the findings sheet is empty.")
        print("nothing was scored. No result file was written.")
        return 0

    result = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "kit_dir": str(kit),
        "clauses": clause_scores,
        "clauses_unclear_rows": unclear,
        "clauses_invalid_labels": invalid,
        "findings": finding_scores,
        "findings_disclaimer": "SPOT CHECK, NOT A PRECISION MEASUREMENT: 40 convenience-sampled findings, "
                               "one rater; percentages carry Wilson 95% intervals.",
    }
    out_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    print("wrote", out_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
