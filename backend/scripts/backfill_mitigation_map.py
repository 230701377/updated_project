"""Backfill stored risk findings with the current mitigation map.

The read path (``risk_playbook.finding_blocks``) already returns all three
reviewer blocks from the policy files. Stored rows can still carry old or
empty mitigation columns. This script fills those columns from the current
map (core P1-P8 plus the supplementary P9-P17 map):

    policy_id, policy_key, business_impact, mitigation, mitigation_steps,
    alternative_wording, wording_disclaimer

For ``high_risk_language_density`` rows it also writes the trigger word in
``evidence`` and ``description`` (for example "trigger: irrevocable"), so the
mitigation map can pick a policy by trigger
(``high_risk_language_density:<trigger>``). The trigger is read from the full
clause text when available, then from the stored row. No other row text is
changed.

It does not change finding_type, severity, recommendation, review state,
clause evidence or any other column. It is read-only (dry run) by default.

Safety:
  * --db-url is required; there is no implicit database.
  * A database named ``contracts`` (live) needs --allow-live.
  * All updates run in one transaction; --apply commits only if the
    verification pass finds no mismatch.

Usage (from backend/):
    .venv/Scripts/python.exe scripts/backfill_mitigation_map.py \\
        --db-url postgresql+psycopg2://contracts:contracts@localhost:5432/contracts_realstudy_copy \\
        --out ../results/review-fixes/backfill_copy.json
    .venv/Scripts/python.exe scripts/backfill_mitigation_map.py \\
        --db-url ... --apply --out ...json
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

from app.services import risk_playbook  # noqa: E402
from app.services.ai.language_triggers import (  # noqa: E402
    primary_density_trigger,
    trigger_from_evidence,
)

UPDATE_FIELDS = [
    "policy_id",
    "policy_key",
    "business_impact",
    "mitigation",
    "mitigation_steps",
    "alternative_wording",
    "wording_disclaimer",
    # For high_risk_language_density rows the trigger word is also written in
    # the explanation (evidence and description). Other rows keep their text.
    "evidence",
    "description",
]
CLEARED = {
    "business_impact": None,
    "mitigation": None,
    "mitigation_steps": None,
    "alternative_wording": None,
    "wording_disclaimer": None,
}


def _blocks_view(row: dict):
    """Row view with mitigation fields cleared, so the current map is read."""
    data = dict(row)
    data.update(CLEARED)
    return SimpleNamespace(**data)


def _density_trigger(row: dict, clause_body: str | None) -> str | None:
    """Pick the trigger word for a density finding.

    Uses the full clause text when the caller has it (some stored excerpts are
    cut at 400 characters), then the stored trigger in evidence, then the
    stored excerpt text.
    """
    trigger = primary_density_trigger(clause_body) if clause_body else None
    if trigger:
        return trigger
    trigger = trigger_from_evidence(row.get("evidence"))
    if trigger:
        return trigger
    evidence = row.get("clause_evidence")
    text = evidence.get("text") if isinstance(evidence, dict) else None
    return primary_density_trigger(text) or primary_density_trigger(row.get("source_excerpt"))


def _targets(row: dict, id_by_name: dict, clause_body: str | None = None) -> dict:
    evidence = row.get("evidence")
    description = row.get("description")
    trigger = None
    if row.get("finding_type") == risk_playbook.DENSITY_FINDING_TYPE:
        trigger = _density_trigger(row, clause_body)
        if trigger:
            if "trigger:" not in (evidence or "").lower():
                evidence = ((evidence or "").rstrip(". ") + f"; trigger: {trigger}").strip("; ")
            if f"trigger word: {trigger}".lower() not in (description or "").lower():
                description = ((description or "").rstrip() + f" Trigger word: {trigger}.").strip()
    view = dict(row)
    view.update(CLEARED)
    view["evidence"] = evidence
    view["description"] = description
    blocks = risk_playbook.finding_blocks(SimpleNamespace(**view))
    policy = blocks.get("policy") or {}
    policy_key = policy.get("key")
    policy_name = policy.get("name")
    policy_id = id_by_name.get(policy_name) if policy_name else None
    return {
        "policy_id": policy_id,
        "policy_key": policy_key,
        "business_impact": blocks.get("business_impact"),
        "mitigation": blocks.get("mitigation"),
        "mitigation_steps": blocks.get("mitigation_steps") or [],
        "alternative_wording": blocks.get("alternative_wording"),
        "wording_disclaimer": blocks.get("wording_disclaimer")
        or risk_playbook.WORDING_DISCLAIMER,
        "evidence": evidence,
        "description": description,
        "_generic": bool(blocks.get("mitigation_is_generic")),
        "_policy_name": policy_name,
        "_trigger": trigger,
    }


def _stats(rows: list[dict]) -> dict:
    total = len(rows)
    return {
        "findings_total": total,
        "policy_key_set": sum(1 for r in rows if r.get("policy_key")),
        "policy_id_set": sum(1 for r in rows if r.get("policy_id")),
        "business_impact_set": sum(1 for r in rows if r.get("business_impact")),
        "mitigation_set": sum(1 for r in rows if r.get("mitigation")),
        "mitigation_steps_set": sum(1 for r in rows if r.get("mitigation_steps")),
        "alternative_wording_set": sum(1 for r in rows if r.get("alternative_wording")),
        "blocks_complete": sum(
            1
            for r in rows
            if (r.get("business_impact") or "").strip()
            and (r.get("mitigation") or "").strip()
            and (r.get("mitigation_steps") or [])
        ),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db-url", required=True)
    ap.add_argument("--apply", action="store_true",
                    help="write the updates (default is a dry run)")
    ap.add_argument("--allow-live", action="store_true",
                    help="allow the live database name 'contracts'")
    ap.add_argument("--out")
    args = ap.parse_args()

    db_name = make_url(args.db_url).database or ""
    if db_name == "contracts" and not args.allow_live:
        raise SystemExit(
            "refusing live database 'contracts' without --allow-live; test on a copy first"
        )

    engine = create_engine(args.db_url)
    with engine.begin() as conn:
        policy_rows = conn.execute(
            text("SELECT id, name FROM risk_playbook_policies")
        ).all()
        id_by_name = {str(name): str(pid) for pid, name in policy_rows}

        before_rows = [
            dict(r)
            for r in conn.execute(
                text("SELECT * FROM risk_findings ORDER BY id")
            ).mappings()
        ]
        clause_bodies = {
            str(cid): body
            for cid, body in conn.execute(
                text(
                    "SELECT c.id, c.body FROM clauses c "
                    "WHERE c.id IN (SELECT clause_id FROM risk_findings "
                    "WHERE clause_id IS NOT NULL)"
                )
            ).all()
        }
        targets = {
            str(row["id"]): _targets(
                row, id_by_name,
                clause_bodies.get(str(row.get("clause_id"))) if row.get("clause_id") else None,
            )
            for row in before_rows
        }
        before_by_id = {str(row["id"]): row for row in before_rows}

        changes: Counter = Counter()
        changed_ids: list[str] = []
        for fid, row in before_by_id.items():
            target = targets[fid]
            diff = []
            for f in UPDATE_FIELDS:
                old_val, new_val = row.get(f), target.get(f)
                if f == "policy_id":
                    old_val = str(old_val) if old_val else None
                    new_val = str(new_val) if new_val else None
                if old_val != new_val:
                    diff.append(f)
            if diff:
                changed_ids.append(fid)
                changes.update(diff)

        mapped_by_key = Counter(
            t["policy_key"] for t in targets.values() if t["policy_key"]
        )
        generic_types = Counter(
            before_by_id[fid]["finding_type"]
            for fid, t in targets.items()
            if t["_generic"]
        )
        payload = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "database": db_name,
            "mode": "apply" if args.apply else "dry_run",
            "before": _stats(before_rows),
            "rows_to_change": len(changed_ids),
            "rows_changed_by_column": dict(sorted(changes.items())),
            "mapped_by_policy_key": dict(sorted(mapped_by_key.items())),
            "generic_findings": sum(generic_types.values()),
            "generic_by_type": dict(generic_types.most_common()),
            "supplementary_policies_in_db_table": [
                key for key in ("P9", "P10", "P11", "P12", "P13", "P14", "P15", "P16", "P17")
                if any(t["policy_key"] == key and t["policy_id"] for t in targets.values())
            ],
            "density_trigger_counts": dict(Counter(
                t["_trigger"] for fid, t in targets.items()
                if before_by_id[fid].get("finding_type") == risk_playbook.DENSITY_FINDING_TYPE
                and t.get("_trigger")
            ).most_common()),
            "density_rows_without_trigger": sum(
                1 for fid, t in targets.items()
                if before_by_id[fid].get("finding_type") == risk_playbook.DENSITY_FINDING_TYPE
                and not t.get("_trigger")
            ),
        }

        if args.apply and changed_ids:
            for finding_id in changed_ids:
                t = targets[str(finding_id)]
                conn.execute(
                    text(
                        "UPDATE risk_findings SET "
                        "policy_id = CAST(:policy_id AS uuid), "
                        "policy_key = :policy_key, "
                        "business_impact = :business_impact, "
                        "mitigation = :mitigation, "
                        "mitigation_steps = CAST(:mitigation_steps AS jsonb), "
                        "alternative_wording = :alternative_wording, "
                        "wording_disclaimer = :wording_disclaimer, "
                        "evidence = :evidence, "
                        "description = :description "
                        "WHERE id = CAST(:id AS uuid)"
                    ),
                    {
                        "id": str(finding_id),
                        "policy_id": t["policy_id"],
                        "policy_key": t["policy_key"],
                        "business_impact": t["business_impact"],
                        "mitigation": t["mitigation"],
                        "mitigation_steps": json.dumps(t["mitigation_steps"]),
                        "alternative_wording": t["alternative_wording"],
                        "wording_disclaimer": t["wording_disclaimer"],
                        "evidence": t["evidence"],
                        "description": t["description"],
                    },
                )

        if args.apply:
            after_rows = [
                dict(r)
                for r in conn.execute(
                    text("SELECT * FROM risk_findings ORDER BY id")
                ).mappings()
            ]
        else:
            after_rows = []
            for row in before_rows:
                projected = dict(row)
                target = targets[str(row["id"])]
                for col in UPDATE_FIELDS:
                    projected[col] = target.get(col)
                after_rows.append(projected)
        payload["after"] = _stats(after_rows)
        payload["after_scope"] = "stored rows after apply" if args.apply else "projected values (dry run)"

        # Verification: running finding_blocks on the stored row now returns
        # the same values, and no non-mitigation column changed.
        mismatches = []
        for before, after in zip(before_rows, after_rows):
            for col in before:
                if col in UPDATE_FIELDS:
                    continue
                if before[col] != after[col]:
                    mismatches.append(f"{after['id']}: non-target column changed: {col}")
            blocks = risk_playbook.finding_blocks(SimpleNamespace(**after))
            expected = {
                "policy_key": (blocks.get("policy") or {}).get("key"),
                "business_impact": blocks.get("business_impact"),
                "mitigation": blocks.get("mitigation"),
                "mitigation_steps": blocks.get("mitigation_steps") or [],
                "alternative_wording": blocks.get("alternative_wording"),
                "wording_disclaimer": blocks.get("wording_disclaimer"),
            }
            for col, val in expected.items():
                if after.get(col) != val:
                    mismatches.append(f"{after['id']}: stored {col} differs from finding_blocks")
            if not (
                (after.get("business_impact") or "").strip()
                and (after.get("mitigation") or "").strip()
                and (after.get("mitigation_steps") or [])
            ):
                mismatches.append(f"{after['id']}: blocks incomplete")
        payload["verified"] = not mismatches
        payload["mismatch_count"] = len(mismatches)
        payload["mismatches_sample"] = mismatches[:10]
        payload["note"] = (
            "Dry run only; no rows changed." if not args.apply else
            "Updates committed in one transaction. Only the mitigation columns "
            "and the density trigger in evidence/description were written; "
            "verification passed." if not mismatches else
            "Updates were rolled back because verification failed."
        )
        if args.apply and mismatches:
            conn.rollback()

    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    print(json.dumps(payload, indent=2, default=str))
    return 0 if payload["verified"] or not args.apply else 1


if __name__ == "__main__":
    raise SystemExit(main())
