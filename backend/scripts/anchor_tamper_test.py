"""End-to-end test of the signed external anchor on a disposable demo database.

This runs only against a ``contracts_demo*`` database (never the live one):

1. rebuild the clean demo database if needed (``--skip-rebuild`` to reuse it);
2. export a signed anchor file to ``results/task-f6-anchor/``;
3. verify the file standalone against the database (must pass);
4. tamper case A - remove the last audit entry (tail truncation), as a DB
   administrator would: disable the append-only triggers, delete the row,
   re-enable triggers. Standalone verification must fail;
5. rebuild the demo database, export a fresh anchor;
6. tamper case B - rewrite one audit payload and recompute the full hash chain
   and database anchor consistently (attacker with write access + chain key/
   plain hash). Standalone verification must fail on the anchored hash;
7. rebuild the demo database again so it stays clean.

Writes results/task-f6-anchor/tamper_test.json and README.md.

Run from backend/:
    .venv/Scripts/python.exe scripts/anchor_tamper_test.py
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
ROOT_DIR = BACKEND_DIR.parent
OUT_DIR = ROOT_DIR / "results" / "task-f6-anchor"
sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(BACKEND_DIR / "scripts"))

from verify_anchor_standalone import canonical  # noqa: E402

ANCHOR_KEY = "task-f6-demo-anchor-key-2026"
ZERO_HASH = "0" * 64


def _base_url():
    from sqlalchemy.engine import make_url

    from app.core.config import settings

    return make_url(settings.DATABASE_URL)


def _db_url(db_name: str, driver: str = "postgresql") -> str:
    return _base_url().set(drivername=driver, database=db_name).render_as_string(
        hide_password=False
    )


def _run(cmd, env=None, check=True):
    env = env or os.environ.copy()
    proc = subprocess.run(cmd, cwd=str(BACKEND_DIR), env=env,
                          capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise SystemExit(
            f"command failed ({proc.returncode}): {' '.join(cmd)}\n{proc.stdout}\n{proc.stderr}")
    return proc


def _rebuild(db_name: str):
    env = os.environ.copy()
    env.pop("DATABASE_URL", None)
    env["DB_TENANT_RLS"] = "off"
    env.pop("APP_DATABASE_URL", None)
    _run([sys.executable, "scripts/make_demo_db.py", "--db-name", db_name, "--recreate"], env=env)


def _export(db_name: str, tag: str) -> Path:
    out_file = OUT_DIR / f"{tag}.jsonl"
    if out_file.exists():
        out_file.unlink()
    env = os.environ.copy()
    env["AUDIT_ANCHOR_KEY"] = ANCHOR_KEY
    env["AUDIT_HMAC_KEY"] = ""
    proc = _run([
        sys.executable, "scripts/export_signed_anchor.py",
        "--db-url", _db_url(db_name), "--file", str(out_file),
        "--key", ANCHOR_KEY, "--json",
    ], env=env)
    return out_file


def _verify(path: Path, db_name: str) -> dict:
    proc = _run([
        sys.executable, "scripts/verify_anchor_standalone.py",
        "--file", str(path), "--key", ANCHOR_KEY,
        "--database-url", _db_url(db_name), "--chain-key", "", "--json",
    ], check=False)
    try:
        parsed = json.loads(proc.stdout)
    except Exception:
        parsed = {"raw_stdout": proc.stdout, "raw_stderr": proc.stderr}
    parsed["exit_code"] = proc.returncode
    return parsed


def _connect(db_name: str):
    import psycopg2

    conn = psycopg2.connect(_db_url(db_name))
    conn.autocommit = True
    return conn


def tamper_tail(db_name: str) -> dict:
    conn = _connect(db_name)
    try:
        with conn.cursor() as cur:
            cur.execute("ALTER TABLE audit_log DISABLE TRIGGER USER")
            cur.execute("DELETE FROM audit_log WHERE sequence = "
                        "(SELECT max(sequence) FROM audit_log)")
            cur.execute("ALTER TABLE audit_log ENABLE TRIGGER USER")
            cur.execute("SELECT count(*) FROM audit_log")
            remaining = int(cur.fetchone()[0])
    finally:
        conn.close()
    return {"action": "delete last audit_log row (triggers disabled then re-enabled)",
            "remaining_entries": remaining}


def tamper_rewrite_chain(db_name: str) -> dict:
    """Rewrite entry 2 payload and recompute the whole plain-SHA256 chain + db anchor."""
    conn = _connect(db_name)
    try:
        with conn.cursor() as cur:
            cur.execute("ALTER TABLE audit_log DISABLE TRIGGER USER")
            cur.execute("ALTER TABLE audit_anchors DISABLE TRIGGER USER")
            cur.execute(
                "SELECT sequence, timestamp, actor_id::text, actor_email, action, "
                "resource_type, resource_id, payload, previous_hash, entry_hash "
                "FROM audit_log ORDER BY sequence ASC")
            rows = cur.fetchall()
            previous = ZERO_HASH
            for idx, row in enumerate(rows):
                seq, ts, actor_id, actor_email, action, rtype, rid, payload, _prev, _hash = row
                if seq == 2:
                    payload = {**(payload or {}), "rewritten": True}
                ts_str = ts.astimezone(timezone.utc).isoformat()
                blob = "|".join([
                    str(int(seq)), ts_str, str(actor_id or ""), str(actor_email or ""),
                    str(action), str(rtype or ""), str(rid or ""),
                    canonical(payload if payload is not None else {}), previous,
                ])
                digest = hashlib.sha256(blob.encode("utf-8")).hexdigest()
                cur.execute(
                    "UPDATE audit_log SET payload = %s::jsonb, previous_hash = %s, "
                    "entry_hash = %s WHERE sequence = %s",
                    (json.dumps(payload, default=str), previous, digest, seq),
                )
                previous = digest
            last_seq = rows[-1][0]
            cur.execute(
                "UPDATE audit_anchors SET entry_hash = %s WHERE sequence = %s",
                (previous, last_seq),
            )
            cur.execute("ALTER TABLE audit_log ENABLE TRIGGER USER")
            cur.execute("ALTER TABLE audit_anchors ENABLE TRIGGER USER")
            cur.execute("SELECT entry_hash FROM audit_log ORDER BY sequence DESC LIMIT 1")
            new_head = cur.fetchone()[0]
    finally:
        conn.close()
    return {"action": "rewrite payload of entry 2, recompute every hash and the database anchor",
            "new_head_hash": new_head, "entries": len(rows)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db-name", default="contracts_demo")
    parser.add_argument("--skip-rebuild", action="store_true")
    args = parser.parse_args()
    if not args.db_name.startswith("contracts_demo"):
        raise SystemExit("refusing: this test only runs on disposable contracts_demo* databases")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "database": args.db_name,
        "anchor_key_note": "fixed demo test key; not used for real audit data",
        "anchor_key_fingerprint": hashlib.sha256(ANCHOR_KEY.encode()).hexdigest()[:12],
        "steps": {},
    }

    if not args.skip_rebuild:
        _rebuild(args.db_name)

    anchor = _export(args.db_name, "anchor_clean")
    clean_verify = _verify(anchor, args.db_name)
    report["steps"]["clean_export"] = {
        "anchor_file": str(anchor.relative_to(ROOT_DIR)).replace("\\", "/"),
        "verify": clean_verify,
    }

    tail = tamper_tail(args.db_name)
    tail_verify = _verify(anchor, args.db_name)
    report["steps"]["tamper_tail_truncation"] = {"tamper": tail, "verify": tail_verify}

    _rebuild(args.db_name)
    anchor2 = _export(args.db_name, "anchor_before_rewrite")
    pre_verify = _verify(anchor2, args.db_name)
    rewrite = tamper_rewrite_chain(args.db_name)
    rewrite_verify = _verify(anchor2, args.db_name)
    report["steps"]["tamper_rewrite_chain_and_anchor"] = {
        "anchor_file": str(anchor2.relative_to(ROOT_DIR)).replace("\\", "/"),
        "verify_before_tamper": pre_verify,
        "tamper": rewrite,
        "verify_after_tamper": rewrite_verify,
    }

    _rebuild(args.db_name)
    report["steps"]["cleanup"] = {
        "database_rebuilt": args.db_name,
        "note": "demo database restored to clean seeded state after tamper tests",
    }

    report["summary"] = {
        "clean_export_valid": bool(clean_verify.get("valid")),
        "tail_truncation_detected": not bool(tail_verify.get("valid")),
        "rewrite_detected": not bool(rewrite_verify.get("valid")),
    }
    (OUT_DIR / "tamper_test.json").write_text(json.dumps(report, indent=2, default=str),
                                              encoding="utf-8")
    print(json.dumps(report["summary"], indent=2))
    print("tail problem:", tail_verify.get("problems"))
    print("rewrite problem:", rewrite_verify.get("problems"))
    ok = all(report["summary"].values())
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
