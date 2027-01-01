"""Read-only analysis of generic findings (Part B, review fixes 2).

For each stored generic finding it lists which NLP lexicon terms occur in the
clause text, so the split of ``high_risk_language_density`` can be based on
what is actually present in the live and study databases.

Read-only: the connection is set to READ ONLY and only SELECT is used.

Output: results/review-fixes-2/generic_triggers_before.json
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

import psycopg2  # noqa: E402
import psycopg2.extras  # noqa: E402

from app.services.ai.risk import (  # noqa: E402
    AMBIGUITY_LEXICON,
    HIGH_RISK_LEXICON,
    MEDIUM_RISK_LEXICON,
)

OUT = BACKEND_DIR.parent / "results" / "review-fixes-2" / "generic_triggers_before.json"
DATABASES = {
    "contracts": "postgresql://contracts:contracts@localhost:5432/contracts",
    "contracts_realstudy": "postgresql://contracts:contracts@localhost:5432/contracts_realstudy",
}


def terms_in(body: str) -> dict:
    text = (body or "").lower()

    def hits(lexicon) -> list[str]:
        if isinstance(lexicon, dict):
            return [term for term in lexicon if term in text]
        return [term for term in lexicon if term in text]

    return {
        "high": hits(HIGH_RISK_LEXICON),
        "medium": hits(MEDIUM_RISK_LEXICON),
        "ambiguity": hits(AMBIGUITY_LEXICON),
    }


def analyse(db_name: str, dsn: str) -> dict:
    conn = psycopg2.connect(dsn)
    conn.set_session(readonly=True, autocommit=True)
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                SELECT rf.id, rf.finding_type, rf.severity, rf.title, rf.description,
                       rf.evidence, rf.source_excerpt, rf.clause_evidence,
                       rf.policy_key, rf.policy_id, rf.business_impact, rf.mitigation,
                       rf.review_status, rf.contract_id, rf.clause_id,
                       c.body AS clause_body, c.category AS clause_category,
                       c.heading AS clause_heading
                FROM risk_findings rf
                LEFT JOIN clauses c ON c.id = rf.clause_id
                ORDER BY rf.finding_type, rf.created_at, rf.id
                """
            )
            rows = [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()

    # A finding is generic when it has no policy row: policy_id is NULL and the
    # stored mitigation is the generic fallback (or policy_key is NULL).
    generic_rows = [
        r for r in rows
        if r["policy_id"] is None and (
            not r["policy_key"] or r["finding_type"] == "high_risk_language_density"
        )
    ]
    high_density = [r for r in rows if r["finding_type"] == "high_risk_language_density"]
    conflict = [r for r in rows if r["finding_type"] == "conflict:payment_terms"]

    def describe(r: dict) -> dict:
        body = r.get("clause_body") or (r.get("clause_evidence") or {}).get("text") \
            or r.get("source_excerpt") or ""
        found = terms_in(body)
        return {
            "id": str(r["id"]),
            "finding_type": r["finding_type"],
            "severity": r["severity"],
            "policy_key": r["policy_key"],
            "policy_id": str(r["policy_id"]) if r["policy_id"] else None,
            "title": r["title"],
            "description": r["description"],
            "evidence": r["evidence"],
            "category": r.get("clause_category"),
            "heading": r.get("clause_heading"),
            "body_length": len(body or ""),
            "body_head": (body or "")[:280],
            "terms": found,
            "has_clause_row": r.get("clause_body") is not None,
        }

    high_desc = [describe(r) for r in high_density]
    conflict_desc = [describe(r) for r in conflict]

    def trigger_counts(items: list[dict]) -> dict:
        out = {
            "high": Counter(),
            "medium": Counter(),
            "ambiguity": Counter(),
            "combinations": Counter(),
            "no_high_term": 0,
        }
        for item in items:
            t = item["terms"]
            out["high"].update(t["high"])
            out["medium"].update(t["medium"])
            out["ambiguity"].update(t["ambiguity"])
            out["combinations"].update(["+".join(t["high"]) or "(none)"])
            if not t["high"]:
                out["no_high_term"] += 1
        return {
            k: (dict(v.most_common()) if isinstance(v, Counter) else v)
            for k, v in out.items()
        }

    return {
        "database": db_name,
        "findings_total": len(rows),
        "generic_total": len(generic_rows),
        "generic_by_type": dict(Counter(r["finding_type"] for r in generic_rows).most_common()),
        "generic_with_policy_key_but_no_policy_id": dict(Counter(
            r["finding_type"] for r in generic_rows if r["policy_key"]
        ).most_common()),
        "high_risk_language_density": {
            "count": len(high_desc),
            "severity": dict(Counter(r["severity"] for r in high_desc)),
            "generic_count": sum(1 for r in high_desc if r["policy_id"] is None),
            "trigger_counts": trigger_counts(high_desc),
            "examples": high_desc[:8],
            "all": high_desc,
        },
        "conflict_payment_terms": {
            "count": len(conflict_desc),
            "severity": dict(Counter(r["severity"] for r in conflict_desc)),
            "generic_count": sum(1 for r in conflict_desc if r["policy_id"] is None),
            "items": conflict_desc,
        },
    }


def main() -> int:
    output = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "lexicons": {
            "high": sorted(HIGH_RISK_LEXICON),
            "medium": sorted(MEDIUM_RISK_LEXICON),
            "ambiguity": sorted(AMBIGUITY_LEXICON),
        },
        "databases": {},
    }
    for name, dsn in DATABASES.items():
        output["databases"][name] = analyse(name, dsn)
        d = output["databases"][name]
        print(f"== {name}: findings {d['findings_total']}, generic {d['generic_total']}, "
              f"by type {d['generic_by_type']}")
        h = d["high_risk_language_density"]
        print(f"   high_risk_language_density: n={h['count']} generic={h['generic_count']} "
              f"severity={h['severity']}")
        print(f"   high term counts: {h['trigger_counts']['high']}")
        print(f"   medium term counts: {h['trigger_counts']['medium']}")
        print(f"   ambiguity counts: {h['trigger_counts']['ambiguity']}")
        print(f"   combinations: {h['trigger_counts']['combinations']}")
        print(f"   no high term: {h['trigger_counts']['no_high_term']}")
        c = d["conflict_payment_terms"]
        print(f"   conflict:payment_terms n={c['count']} generic={c['generic_count']}")
        for item in c["items"]:
            print("    -", item["id"], "|", (item["evidence"] or "")[:80], "|",
                  (item["description"] or "")[:140])
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(output, indent=2, default=str), encoding="utf-8")
    print("wrote", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
