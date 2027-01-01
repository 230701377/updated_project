"""Task I-2/3/4: snapshot the 60 real study contracts from a study database.

Reads contracts with title LIKE 'Real study %' from the disposable
``contracts_realstudy`` database and writes one JSON with per-contract and
aggregate values used by Tasks 2, 3 and 4:

  * clauses per contract, served-model share of 'other', needs_review share;
  * needs_review breakdown by cause and the "why" text;
  * reviewer priority order: clauses read before the first high/critical
    finding, in document order and in priority order (count only);
  * findings by severity and source, mitigation coverage: blocks present,
    generic blocks;
  * timing, if an operational_contracts.json is passed (from the API run).

No accuracy is claimed (there are no human labels on the real contracts).

Usage (from backend/):
    .venv/Scripts/python.exe scripts/task_i_real_snapshot.py \
        --db-url postgresql+psycopg2://contracts:contracts@localhost:5432/contracts_realstudy \
        --out ../results/task-i-segmentation/real_heading_snapshot.json
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import create_engine, text

from app.services.ai.ml_clause_classifier import MLClauseClassifier
from app.services.ai.metrics import (
    clause_risk_relevance,
    needs_review_breakdown,
    priority_order,
    review_reason,
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db-url", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--label", default="")
    ap.add_argument("--operational", default=None, help="operational_contracts.json from the API run")
    args = ap.parse_args()
    if "contracts_realstudy" not in args.db_url:
        raise SystemExit("refusing: --db-url must point to the disposable contracts_realstudy database")
    engine = create_engine(args.db_url)
    served = MLClauseClassifier(model_choice="served")

    with engine.connect() as conn:
        contracts = conn.execute(text(
            "SELECT id, title, processing_status, risk_score, risk_level FROM contracts "
            "WHERE title LIKE 'Real study %' ORDER BY title, id"
        )).fetchall()
        per_contract = []
        total_clauses = total_review = total_other = 0
        cause_total: Counter = Counter()
        sev_total: Counter = Counter()
        type_total: Counter = Counter()
        source_total: Counter = Counter()
        findings_total = findings_mit = findings_generic = 0
        findings_blocks = 0
        review_heading_doc = review_priority_doc = 0
        clauses_per_contract = []
        pages_total = 0
        for c in contracts:
            cid, title, status, risk_score, risk_level = c
            vrow = conn.execute(text(
                "SELECT id, page_count FROM contract_versions WHERE contract_id = :c "
                "ORDER BY version_number DESC LIMIT 1"
            ), {"c": cid}).first()
            if not vrow:
                continue
            vid, page_count = vrow
            pages_total += page_count or 0
            clause_rows = conn.execute(text(
                "SELECT id, clause_number, heading, body, category, confidence, "
                "classification_source, needs_review, page_number, start_offset, end_offset "
                "FROM clauses WHERE version_id = :v"
            ), {"v": vid}).fetchall()
            cols = ["id", "clause_number", "heading", "body", "category", "confidence",
                    "classification_source", "needs_review", "page_number", "start_offset",
                    "end_offset"]
            clauses = [dict(zip(cols, r)) for r in clause_rows]
            clauses.sort(key=lambda r: (
                r["page_number"] or 0, r["start_offset"] or 0, str(r["clause_number"] or ""), str(r["id"])))
            bodies = [cl["body"] for cl in clauses]
            preds = served.predict_batch(bodies) if bodies else []
            labels = [p[0] if p else None for p in preds]
            share_other = (
                round(sum(1 for x in labels if x == "other") / len(labels), 4) if labels else None
            )
            frows = conn.execute(text(
                "SELECT id, clause_id, finding_type, severity, finding_source, policy_key, "
                "source_page, source_excerpt, business_impact, mitigation, mitigation_steps, "
                "clause_evidence FROM risk_findings WHERE version_id = :v"
            ), {"v": vid}).fetchall()
            fcols = ["id", "clause_id", "finding_type", "severity", "finding_source", "policy_key",
                     "source_page", "source_excerpt", "business_impact", "mitigation",
                     "mitigation_steps", "clause_evidence"]
            findings = [dict(zip(fcols, r)) for r in frows]
            findings_by_clause: dict[str, set] = {}
            for f in findings:
                cid_key = str(f["clause_id"]) if f["clause_id"] else None
                if not cid_key:
                    snippet = (f["source_excerpt"] or "")[:60]
                    if snippet:
                        for cl in clauses:
                            if snippet in cl["body"]:
                                cid_key = str(cl["id"])
                                break
                if cid_key:
                    findings_by_clause.setdefault(cid_key, set())
                    if f["policy_key"]:
                        findings_by_clause[cid_key].add(f["policy_key"])
            # attach review reason and compute priority fields
            for cl in clauses:
                cl["review_reason"] = review_reason(cl)
                keys = findings_by_clause.get(str(cl["id"]), set())
                cl["review_priority"] = clause_risk_relevance(cl, keys)
            flagged = [cl for cl in clauses if cl["needs_review"]]
            high_sev = {"critical", "high"}
            # clauses a reviewer must read before the first high-risk finding:
            # count flagged clauses in reading order up to and including the
            # first flagged clause that has a high/critical finding.
            def clauses_before_high(order: list[dict]) -> int | None:
                read = 0
                for cl in order:
                    if not cl["needs_review"]:
                        continue
                    read += 1
                    if any(
                        str(f["clause_id"]) == str(cl["id"]) and f["severity"] in high_sev
                        for f in findings
                    ):
                        return read
                return None

            doc_order = clauses
            prio_order = priority_order(clauses, findings_by_clause)
            doc_count = clauses_before_high(doc_order)
            # Priority order: flagged clauses only are the reviewer queue
            prio_flag = [cl for cl in prio_order if cl["needs_review"]]
            prio_count = clauses_before_high(prio_flag)
            if doc_count:
                review_heading_doc += doc_count
            if prio_count:
                review_priority_doc += prio_count

            bd = needs_review_breakdown(clauses)
            cause_total.update(bd["by_cause"])
            n_find_mit = sum(1 for f in findings if (f["mitigation"] or "").strip())
            n_find_gen = sum(1 for f in findings if not f["policy_key"])
            n_find_blocks = sum(
                1 for f in findings
                if (f["business_impact"] or "").strip() and (f["mitigation"] or "").strip()
                and f["mitigation_steps"]
            )
            findings_total += len(findings)
            findings_mit += n_find_mit
            findings_generic += n_find_gen
            findings_blocks += n_find_blocks
            for f in findings:
                sev_total[f["severity"]] += 1
                type_total[f["finding_type"]] += 1
                source_total[f["finding_source"]] += 1
            total_clauses += len(clauses)
            total_review += len(flagged)
            total_other += sum(1 for x in labels if x == "other")
            clauses_per_contract.append(len(clauses))
            per_contract.append({
                "contract_id": str(cid), "title": title, "status": status,
                "risk_score": float(risk_score) if risk_score is not None else None,
                "risk_level": risk_level, "pages": page_count,
                "clauses": len(clauses), "clauses_by_source": dict(Counter(cl["classification_source"] for cl in clauses)),
                "clauses_by_category": dict(Counter(cl["category"] for cl in clauses)),
                "served_model_share_other": share_other,
                "needs_review": len(flagged),
                "needs_review_share": round(len(flagged) / len(clauses), 4) if clauses else None,
                "review_breakdown": bd,
                "findings": len(findings),
                "findings_by_severity": dict(Counter(f["severity"] for f in findings)),
                "mitigation_blocks_present": n_find_blocks,
                "clauses_read_before_first_high_risk_document_order": doc_count,
                "clauses_read_before_first_high_risk_priority_order": prio_count,
                "review_queue": [
                    {
                        "clause_id": str(cl["id"]), "clause_number": cl["clause_number"],
                        "heading": cl["heading"], "category": cl["category"],
                        "confidence": cl["confidence"], "review_priority": cl["review_priority"],
                        "review_reason": cl["review_reason"],
                    }
                    for cl in prio_order if cl["needs_review"]
                ][:30],
            })

    timing = None
    if args.operational:
        op = json.loads(Path(args.operational).read_text(encoding="utf-8"))
        totals = [r.get("total_seconds") for r in op if r.get("total_seconds") is not None]
        timing = {
            "contracts_run": len(op),
            "total_seconds_median": round(statistics.median(totals), 3) if totals else None,
            "total_seconds_p90": round(sorted(totals)[int(0.9 * (len(totals) - 1))], 3) if totals else None,
            "total_seconds_max": max(totals) if totals else None,
            "processing_status_counts": dict(Counter(r.get("processing_status") for r in op)),
        }

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "label": args.label,
        "database": "contracts_realstudy",
        "contracts": len(per_contract),
        "timing": timing,
        "aggregate": {
            "pages_total": pages_total,
            "clauses_total": total_clauses,
            "clauses_per_contract": {
                "median": statistics.median(clauses_per_contract) if clauses_per_contract else 0,
                "min": min(clauses_per_contract) if clauses_per_contract else 0,
                "max": max(clauses_per_contract) if clauses_per_contract else 0,
                "mean": round(sum(clauses_per_contract) / len(clauses_per_contract), 2) if clauses_per_contract else 0,
            },
            "served_model_share_other": round(total_other / total_clauses, 4) if total_clauses else None,
            "needs_review": total_review,
            "needs_review_share": round(total_review / total_clauses, 4) if total_clauses else None,
            "needs_review_by_cause": dict(cause_total.most_common()),
            "findings_total": findings_total,
            "findings_by_severity": dict(sev_total.most_common()),
            "findings_by_source": dict(source_total.most_common()),
            "findings_by_type_top10": dict(type_total.most_common(10)),
            "findings_with_mitigation": findings_mit,
            "findings_with_mitigation_share": round(findings_mit / findings_total, 4) if findings_total else None,
            "findings_with_all_three_blocks": findings_blocks,
            "findings_generic_no_policy": findings_generic,
            "findings_mapped_to_policy": findings_total - findings_generic,
            "clauses_read_before_first_high_risk": {
                "document_order_sum": review_heading_doc,
                "priority_order_sum": review_priority_doc,
                "note": "sum over contracts that have at least one flagged clause before a high/critical finding; count only, no accuracy claim",
            },
        },
        "per_contract": per_contract,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps(payload["aggregate"], indent=2))
    print("wrote", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
