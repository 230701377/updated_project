"""Append the current audit head to a separate append-only anchor file.

Run it from cron/Task Scheduler once a day, or let Celery beat run
``app.workers.tasks.audit_anchor_daily``. The file gets one signed JSON line per
run and is never rewritten. Ship it to off-site storage.

    .venv/Scripts/python.exe scripts/anchor_audit_head.py \
        --file storage/audit_anchor.jsonl

    .venv/Scripts/python.exe scripts/anchor_audit_head.py --verify \
        --file storage/audit_anchor.jsonl
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import settings
from app.db.session import SessionLocal
from app.services.audit.external_anchor import (
    append_anchor_record,
    verify_anchor_file,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", default=settings.AUDIT_ANCHOR_FILE)
    parser.add_argument("--verify", action="store_true",
                        help="check the file and compare it with the live chain")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        if args.verify:
            result = verify_anchor_file(args.file, db=db)
        else:
            record = append_anchor_record(db, args.file)
            result = {"appended": True, "record": record, "file": args.file}
    finally:
        db.close()
    print(json.dumps(result, indent=2, default=str))
    return 0 if not args.verify or result.get("valid") else 1


if __name__ == "__main__":
    raise SystemExit(main())
