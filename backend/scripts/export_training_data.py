"""Export human-reviewed clause labels from the database into the training set.

The seed dataset in ml/datasets/risk_clauses.jsonl is hand-written. Real
accuracy comes from labels produced by your reviewers, so this script turns
accepted AI findings into training rows.

A row is exported when a reviewer explicitly accepted an AI finding:

    AIReviewFinding.human_review_status == "accepted"
        -> text  = Clause.body (the reviewed clause)
           label = AIReviewFinding.finding_type
           severity = AIReviewFinding.severity

Rows are deduplicated against the dataset by normalized text, so the script is
safe to run repeatedly (it is idempotent per accepted finding).

Usage (from backend/, with DATABASE_URL configured):
    python scripts/export_training_data.py --dry-run
    python scripts/export_training_data.py
    python scripts/train_risk_model.py      # then retrain
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

DEFAULT_DATASET = BACKEND_ROOT / "ml" / "datasets" / "risk_clauses.jsonl"
ACCEPTED = {"accepted", "approved", "confirmed"}


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip().lower()


def _load_existing(path: Path):
    rows = []
    if not path.exists():
        return rows
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--min-length", type=int, default=40)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    try:
        from app.db.session import SessionLocal
        from app.models.models import AIReviewFinding, Clause
    except Exception as exc:  # pragma: no cover - environment dependent
        print(f"Cannot import the application models: {exc}")
        return 2

    dataset = _load_existing(args.out)
    known = {_normalize(row.get("text", "")) for row in dataset}

    db = SessionLocal()
    try:
        findings = (
            db.query(AIReviewFinding)
            .filter(AIReviewFinding.human_review_status.isnot(None))
            .all()
        )
    except Exception as exc:
        print(f"Database query failed: {exc}")
        print("Check DATABASE_URL / that the database is running, then retry.")
        return 2
    finally:
        db.close()

    accepted = [
        f
        for f in findings
        if str(getattr(f, "human_review_status", "")).strip().lower() in ACCEPTED
    ]

    new_rows = []
    for finding in accepted:
        clause_id = getattr(finding, "source_clause_id", None)
        label = getattr(finding, "finding_type", None)
        if not clause_id or not label:
            continue

        db = SessionLocal()
        try:
            clause = db.query(Clause).filter(Clause.id == clause_id).first()
            body = getattr(clause, "body", "") if clause else ""
        finally:
            db.close()

        body = html.unescape(body or "").strip()
        if len(body) < args.min_length:
            continue
        key = _normalize(body)
        if key in known:
            continue
        known.add(key)
        new_rows.append(
            {
                "text": body,
                "label": label,
                "severity": getattr(finding, "severity", None) or "medium",
                "source": "human_review",
            }
        )

    print(f"Accepted findings: {len(accepted)}")
    print(f"New rows to append: {len(new_rows)}")
    if not new_rows:
        print("Dataset already up to date.")
        return 0

    if args.dry_run:
        for row in new_rows[:10]:
            print(f"  {row['label']:<26} {row['text'][:70]}...")
        print("Dry run: nothing written.")
        return 0

    with args.out.open("a", encoding="utf-8") as fh:
        for row in new_rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    print(f"Appended {len(new_rows)} rows to {args.out}")
    print("Next: python scripts/train_risk_model.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
