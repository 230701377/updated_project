"""Audit write overhead and verification time.

Two measurements on a disposable PostgreSQL database:

1. Write cost: 1,000 audit inserts with no chaining (a plain INSERT) versus
   1,000 chained appends through ``chain.append`` (advisory lock, read of the
   previous hash, HMAC-SHA256, insert, commit). Reported as total seconds,
   mean and median milliseconds per write.
2. Verification cost: ``verify_rows`` (application verifier) and the standalone
   verifier on 1,000, 10,000 and 100,000 synthetic entries, median of 3 runs.

The probe database must be disposable (name starts with ``contracts_abl`` or
``contracts_audit``). Audit rows are append-only, so the script leaves them.

Run from backend/ with DATABASE_URL pointing at the disposable database:

    .venv/Scripts/python.exe scripts/audit_overhead.py
"""
from __future__ import annotations

import json
import statistics
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))
sys.path.insert(0, str(BACKEND_ROOT / "scripts"))

from sqlalchemy import text  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.services.audit.chain import _hash_entry, append, verify_rows  # noqa: E402
import verify_audit_standalone as standalone  # noqa: E402

OUT = BACKEND_ROOT.parent / "results" / "audit_overhead.json"
README = BACKEND_ROOT.parent / "results" / "task-r2-audit" / "OVERHEAD.md"

DSN = settings.DATABASE_URL.replace("+psycopg2", "").replace("postgresql+psycopg2", "postgresql")
DB_NAME = DSN.rsplit("/", 1)[-1].split("?")[0]
WRITES = 1000
SIZES = (1000, 10000, 100000)
BENCH_KEY = "overhead-bench-key-2026"


def bench_writes():
    db = SessionLocal()
    try:
        # Start from the current end of the table; never delete audit rows.
        max_seq = int(db.execute(text("SELECT COALESCE(MAX(sequence), 0) FROM audit_log")).scalar() or 0)
        db.commit()

        baseline_ms = []
        for i in range(1, WRITES + 1):
            sequence = max_seq + i
            started = time.perf_counter()
            db.execute(
                text(
                    "INSERT INTO audit_log (sequence, timestamp, actor_email, action, "
                    "resource_type, resource_id, payload, previous_hash, entry_hash) "
                    "VALUES (:seq, now(), :email, 'bench.baseline', 'bench', :rid, "
                    "'{}'::jsonb, :prev, :hash)"
                ),
                {
                    "seq": sequence,
                    "email": "bench@example.invalid",
                    "rid": str(sequence),
                    "prev": "0" * 64,
                    "hash": f"{sequence:064x}",
                },
            )
            db.commit()
            baseline_ms.append((time.perf_counter() - started) * 1000)
        baseline_total = sum(baseline_ms) / 1000.0

        import uuid as _uuid
        bench_user_id = str(_uuid.uuid4())
        db.execute(text(
            "INSERT INTO users (id, email, full_name, hashed_password, role, is_active, "
            "created_at, updated_at) VALUES (:id, 'bench-overhead@example.invalid', "
            "'Overhead bench', 'x', 'admin', true, now(), now()) ON CONFLICT (email) DO NOTHING"
        ), {"id": bench_user_id})
        db.commit()
        existing = db.execute(text(
            "SELECT id FROM users WHERE email='bench-overhead@example.invalid'"
        )).scalar()
        actor = SimpleNamespace(id=str(existing), email="bench@example.invalid")
        chained_ms = []
        for i in range(1, WRITES + 1):
            started = time.perf_counter()
            append(db, actor=actor, action="bench.chain", resource_type="bench",
                   resource_id=str(i), payload={"i": i}, commit=True)
            chained_ms.append((time.perf_counter() - started) * 1000)
        chained_total = sum(chained_ms) / 1000.0

        return {
            "writes": WRITES,
            "without_chaining": {
                "total_seconds": round(baseline_total, 3),
                "mean_ms": round(statistics.mean(baseline_ms), 3),
                "median_ms": round(statistics.median(baseline_ms), 3),
                "p95_ms": round(sorted(baseline_ms)[int(0.95 * (len(baseline_ms) - 1))], 3),
            },
            "with_chaining": {
                "total_seconds": round(chained_total, 3),
                "mean_ms": round(statistics.mean(chained_ms), 3),
                "median_ms": round(statistics.median(chained_ms), 3),
                "p95_ms": round(sorted(chained_ms)[int(0.95 * (len(chained_ms) - 1))], 3),
            },
            "overhead_ms_per_write_median": round(
                statistics.median(chained_ms) - statistics.median(baseline_ms), 3),
            "overhead_ratio_median": round(
                statistics.median(chained_ms) / statistics.median(baseline_ms), 2),
            "note": "One process, one database on the same host. Each write commits. "
                    "Chained writes include an advisory lock, a read of the previous "
                    "hash, HMAC-SHA256 and the insert.",
        }
    finally:
        db.close()


def make_rows(count: int):
    previous = "0" * 64
    stamp = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    rows = []
    for sequence in range(1, count + 1):
        digest = _hash_entry(sequence, stamp, "user-1", "user@example.invalid",
                             "bench.verify", "contract", str(sequence),
                             {"n": sequence}, previous)
        rows.append(SimpleNamespace(
            sequence=sequence, timestamp=stamp, actor_id="user-1",
            actor_email="user@example.invalid", action="bench.verify",
            resource_type="contract", resource_id=str(sequence),
            payload={"n": sequence}, previous_hash=previous, entry_hash=digest,
        ))
        previous = digest
    return rows


def bench_verification():
    original_key = settings.AUDIT_HMAC_KEY
    settings.AUDIT_HMAC_KEY = BENCH_KEY
    out = {}
    try:
        for size in SIZES:
            rows = make_rows(size)
            dicts = [{
                "sequence": r.sequence, "timestamp": r.timestamp, "actor_id": r.actor_id,
                "actor_email": r.actor_email, "action": r.action,
                "resource_type": r.resource_type, "resource_id": r.resource_id,
                "payload": r.payload, "previous_hash": r.previous_hash,
                "entry_hash": r.entry_hash,
            } for r in rows]
            anchor = {"sequence": size, "entry_hash": rows[-1].entry_hash}
            internal_times, standalone_times = [], []
            for _ in range(3):
                started = time.perf_counter()
                internal = verify_rows(rows)
                internal_times.append(time.perf_counter() - started)
                started = time.perf_counter()
                external = standalone.verify_entries(dicts, BENCH_KEY, anchor=anchor,
                                                     expected_count=size)
                standalone_times.append(time.perf_counter() - started)
            out[str(size)] = {
                "internal_verify_median_s": round(statistics.median(internal_times), 4),
                "internal_valid": bool(internal["valid"]),
                "standalone_verify_median_s": round(statistics.median(standalone_times), 4),
                "standalone_valid": bool(external["valid"]),
            }
    finally:
        settings.AUDIT_HMAC_KEY = original_key
    return out


def main() -> int:
    if not (DB_NAME.startswith("contracts_abl") or DB_NAME.startswith("contracts_audit")):
        print(f"Refusing to run on database '{DB_NAME}'. Use a disposable database.")
        return 2
    writes = bench_writes()
    verification = bench_verification()
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "database": DSN.rsplit("@", 1)[-1],
        "write_benchmark": writes,
        "verification_benchmark": verification,
        "note": "Verification is in-memory on synthetic rows with a fixed test key. "
                "Sizes differ, so per-entry cost is comparable across sizes.",
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, indent=2), encoding="utf-8")

    lines = [
        "# Audit overhead and verification time",
        "",
        f"Generated: {report['generated_at']}  ",
        "Command: `.venv/Scripts/python.exe scripts/audit_overhead.py`  ",
        "Raw output: `results/audit_overhead.json`",
        "",
        "## Write cost (1,000 writes, one host)",
        "",
        "| Path | Total s | Mean ms | Median ms | p95 ms |",
        "|---|---|---|---|---|",
        f"| Plain INSERT (no chaining) | {writes['without_chaining']['total_seconds']} | "
        f"{writes['without_chaining']['mean_ms']} | {writes['without_chaining']['median_ms']} | "
        f"{writes['without_chaining']['p95_ms']} |",
        f"| Chained append (`chain.append`) | {writes['with_chaining']['total_seconds']} | "
        f"{writes['with_chaining']['mean_ms']} | {writes['with_chaining']['median_ms']} | "
        f"{writes['with_chaining']['p95_ms']} |",
        "",
        f"Median overhead: {writes['overhead_ms_per_write_median']} ms per write "
        f"({writes['overhead_ratio_median']}x the plain insert).",
        "",
        "## Verification time (median of 3 runs)",
        "",
        "| Entries | Internal verifier (s) | Standalone verifier (s) |",
        "|---|---|---|",
    ]
    for size in SIZES:
        v = verification[str(size)]
        lines.append(f"| {size:,} | {v['internal_verify_median_s']} | "
                     f"{v['standalone_verify_median_s']} |")
    lines += ["", writes["note"], ""]
    README.parent.mkdir(parents=True, exist_ok=True)
    README.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    print(f"wrote {OUT}")
    print(f"wrote {README}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
