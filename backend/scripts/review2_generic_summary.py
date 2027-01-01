"""Summarise generic findings before and after the trigger split (Part B).

Reads the saved Part B result files and checks the stored rows read-only with
risk_playbook.finding_blocks. Writes results/review-fixes-2/
generic_findings_before_after.json.

No accuracy is claimed: the mappings are draft mitigation text for legal
review.
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

import psycopg2  # noqa: E402
import psycopg2.extras  # noqa: E402

from app.services import risk_playbook  # noqa: E402

RESULTS = BACKEND_DIR.parent / "results" / "review-fixes-2"

DBS = {
    "contracts_realstudy_bfcopy": "postgresql://contracts:contracts@localhost:5432/contracts_realstudy_bfcopy",
    "contracts_realstudy": "postgresql://contracts:contracts@localhost:5432/contracts_realstudy",
    "contracts": "postgresql://contracts:contracts@localhost:5432/contracts",
}


def stored_check(dsn: str) -> dict:
    conn = psycopg2.connect(dsn)
    conn.set_session(readonly=True, autocommit=True)
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT * FROM risk_findings ORDER BY id")
            rows = [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()
    generic = Counter()
    mapped = Counter()
    for row in rows:
        blocks = risk_playbook.finding_blocks(SimpleNamespace(**row))
        if blocks["mitigation_is_generic"]:
            generic[row["finding_type"]] += 1
        else:
            mapped[(blocks.get("policy") or {}).get("key") or "?"] += 1
    return {
        "findings_total": len(rows),
        "generic_total": sum(generic.values()),
        "generic_by_type": dict(generic.most_common()),
        "mapped_total": sum(mapped.values()),
        "mapped_by_policy_key": dict(sorted(mapped.items())),
    }


def load(name: str) -> dict:
    return json.loads((RESULTS / name).read_text(encoding="utf-8"))


def pick(d: dict) -> dict:
    keys = (
        "database", "mode", "rows_to_change", "rows_changed_by_column",
        "generic_findings", "generic_by_type", "density_trigger_counts",
        "density_rows_without_trigger", "mapped_by_policy_key",
        "supplementary_policies_in_db_table", "verified", "mismatch_count",
        "before", "after",
    )
    return {k: d.get(k) for k in keys}


def main() -> int:
    before = load("generic_triggers_before.json")
    out = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "note": (
            "Draft mitigation mappings for legal review only. No accuracy is "
            "claimed. A generic finding is one where finding_blocks returns "
            "mitigation_is_generic=True."
        ),
        "before": {},
        "backfill_runs": {},
        "after_stored_check": {},
        "remaining_generic_reasons": {
            "conflict:payment_terms": (
                "left generic by decision: the three live rows compare two Net "
                "day numbers from the same signing block; no clear trigger word"
            ),
            "high_risk_language_density:without_current_trigger": (
                "6 live rows (legacy findings from an older analyzer version) "
                "contain no high-risk or medium lexicon term from the current "
                "code, so no trigger word can be named"
            ),
            "high_risk_language_density:notwithstanding": (
                "3 live rows have only the medium term 'notwithstanding' (and "
                "'from time to time'); no policy genuinely fits an amendment/"
                "entire-agreement clause, so they stay generic"
            ),
        },
    }
    for name in ("contracts", "contracts_realstudy"):
        d = before["databases"][name]
        out["before"][name] = {
            "findings_total": d["findings_total"],
            "generic_total": d["generic_total"],
            "generic_by_type": d["generic_by_type"],
            "high_risk_language_density_count": d["high_risk_language_density"]["count"],
            "density_trigger_counts": d["high_risk_language_density"]["trigger_counts"],
        }
    for name in (
        "backfill_copy_dryrun.json", "backfill_copy_apply.json",
        "backfill_realstudy_dryrun.json", "backfill_realstudy_apply.json",
        "backfill_live_dryrun.json", "backfill_live_apply.json",
        "backfill_live_dryrun_after.json",
    ):
        out["backfill_runs"][name.replace(".json", "")] = pick(load(name))
    for name, dsn in DBS.items():
        out["after_stored_check"][name] = stored_check(dsn)
    # Compact headline table.
    out["headline"] = {
        "live_generic_before": out["before"]["contracts"]["generic_total"],
        "live_generic_after": out["after_stored_check"]["contracts"]["generic_total"],
        "study_generic_before": out["before"]["contracts_realstudy"]["generic_total"],
        "study_generic_after": out["after_stored_check"]["contracts_realstudy"]["generic_total"],
        "copy_generic_after": out["after_stored_check"]["contracts_realstudy_bfcopy"]["generic_total"],
        "live_rows_changed": out["backfill_runs"]["backfill_live_apply"]["rows_to_change"],
        "study_rows_changed": out["backfill_runs"]["backfill_realstudy_apply"]["rows_to_change"],
        "copy_rows_changed": out["backfill_runs"]["backfill_copy_apply"]["rows_to_change"],
    }
    (RESULTS / "generic_findings_before_after.json").write_text(
        json.dumps(out, indent=2, default=str), encoding="utf-8")
    print(json.dumps(out["headline"], indent=2))
    for db, c in out["after_stored_check"].items():
        print(db, "generic", c["generic_total"], c["generic_by_type"],
              "mapped", c["mapped_total"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
