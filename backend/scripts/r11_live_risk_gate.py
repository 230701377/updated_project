"""Apply migration 0030 (version binding + risk gate) to a copy of the live
database, run the approval tests on that copy, then apply the same change to
the live database.

Safety:
* A pg_dump backup of the live database is written first.
* Changes are first applied to a disposable copy named ``contracts_r11_copy``.
* Approval tests run only against the disposable copy.
* The live step is guarded: it requires the live database to be at
  ``0029_exp_ver_bind``.
* Existing current approval steps are bound to each contract's current
  version (backfill). Without a binding the new trigger refuses approvals.
* Row counts of contracts / clauses / audit_log must not change.

Usage (from backend/):
    .venv/Scripts/python.exe scripts/r11_live_risk_gate.py
    .venv/Scripts/python.exe scripts/r11_live_risk_gate.py --copy-only
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlparse, urlunparse

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
sys.path.insert(0, str(BACKEND))
OUT_DIR = ROOT / "results" / "task-r11-live-risk-gate"
CONTAINER = "contract_management_system_2z-main-postgres-1"
COPY_NAME = "contracts_r11_copy"
LIVE_NAME = "contracts"
PRE_REV = "0029_exp_ver_bind"
POST_REV = "0030_exp_risk_gate"
PENDING_SQL = "a.superseded_at IS NULL AND a.decision IN ('pending', 'not_started')"

TESTS = [
    "tests/test_workflow_sequence.py",
    "tests/test_approval_sod.py",
    "tests/test_approval_trigger_db.py",
    "tests/test_approval_http.py",
    "tests/test_risk_gate_flow.py",
]

BACKFILL_SQL = """
INSERT INTO approval_version_bindings
    (id, approval_id, contract_id, version_id, version_number, version_sha256, bound_at)
SELECT gen_random_uuid(), a.id, a.contract_id, v.id, v.version_number, v.sha256_hash, now()
  FROM approvals a
  JOIN LATERAL (
      SELECT cv.id, cv.version_number, cv.sha256_hash
        FROM contract_versions cv
       WHERE cv.contract_id = a.contract_id
       ORDER BY cv.version_number DESC
       LIMIT 1
  ) v ON true
 WHERE a.superseded_at IS NULL
ON CONFLICT (approval_id) DO NOTHING
"""


def _plain(url: str) -> str:
    return url.replace("postgresql+psycopg2://", "postgresql://").replace(
        "postgresql+pg8000://", "postgresql://")


def _with_db(url: str, db: str) -> str:
    parsed = urlparse(url)
    host = parsed.hostname or "localhost"
    port = f":{parsed.port}" if parsed.port else ""
    user = quote(parsed.username or "", safe="")
    pw = quote(parsed.password or "", safe="")
    return urlunparse(parsed._replace(
        netloc=f"{user}:{pw}@{host}{port}", path=f"/{db}"))


def _run(cmd, env=None, timeout=600, input_bytes=None):
    proc = subprocess.run(cmd, cwd=str(BACKEND), env=env, input=input_bytes,
                          capture_output=True, timeout=timeout)
    return proc.returncode, proc.stdout, proc.stderr


def _owner_url() -> str:
    from app.core.config import settings
    return _plain(settings.sqlalchemy_database_uri)


def _admin_conn():
    import psycopg2
    base = urlparse(_owner_url())
    return psycopg2.connect(host=base.hostname or "localhost",
                            port=base.port or 5432, user=base.username,
                            password=base.password or "", dbname="postgres")


def _engine(db: str):
    from sqlalchemy import create_engine
    return create_engine(_with_db(_owner_url(), db), future=True)


def _state(db: str) -> dict:
    from sqlalchemy import text
    eng = _engine(db)
    try:
        with eng.connect() as c:
            def one(sql):
                return c.execute(text(sql)).scalar()
            return {
                "database": db,
                "revision": one("select version_num from alembic_version"),
                "contracts": one("select count(*) from contracts"),
                "clauses": one("select count(*) from clauses"),
                "audit_entries": one("select count(*) from audit_log"),
                "approval_rows_current": one(
                    "select count(*) from approvals a where a.superseded_at is null"),
                "bindings": one("select count(*) from approval_version_bindings"),
                "pending_contracts": one(
                    f"select count(distinct a.contract_id) from approvals a where {PENDING_SQL}"),
                "pending_contracts_without_version": one(
                    f"select count(distinct a.contract_id) from approvals a "
                    f"where {PENDING_SQL} and not exists ("
                    "select 1 from contract_versions v where v.contract_id = a.contract_id)"),
                "override_table": one("select to_regclass('public.risk_gate_overrides')"),
                "gate_trigger": one(
                    "select tgname from pg_trigger where tgname = "
                    "'trg_enforce_approval_version_gate'"),
            }
    finally:
        eng.dispose()


def _backup_live() -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d")
    target = ROOT / f"backups_contracts_pre_r11_{stamp}.dump"
    if target.exists():
        target = ROOT / f"backups_contracts_pre_r11_{stamp}_b.dump"
    cmd = ["docker", "exec", "-i", CONTAINER, "pg_dump",
           "-U", "contracts", "-Fc", LIVE_NAME]
    rc, out, err = _run(cmd, timeout=600)
    if rc != 0 or not out:
        raise SystemExit(f"pg_dump failed: {err.decode(errors='replace')[:500]}")
    target.write_bytes(out)
    if target.stat().st_size == 0:
        raise SystemExit("pg_dump produced an empty backup")
    print(f"backup: {target} ({target.stat().st_size} bytes)", flush=True)
    return target


def _recreate_copy(dump: bytes) -> None:
    import psycopg2
    conn = _admin_conn()
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()", (COPY_NAME,))
        cur.execute(f'DROP DATABASE IF EXISTS "{COPY_NAME}"')
        cur.execute(
            f'CREATE DATABASE "{COPY_NAME}" OWNER "contracts" '
            "ENCODING 'UTF8' TEMPLATE template0")
    conn.close()
    cmd = ["docker", "exec", "-i", CONTAINER, "pg_restore",
           "-U", "contracts", "-d", COPY_NAME]
    rc, out, err = _run(cmd, input_bytes=dump, timeout=600)
    if rc != 0:
        raise SystemExit(f"pg_restore failed: {err.decode(errors='replace')[:800]}")
    print(f"copy restored: {COPY_NAME}", flush=True)


def _drop_copy() -> None:
    import psycopg2
    conn = _admin_conn()
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()", (COPY_NAME,))
        cur.execute(f'DROP DATABASE IF EXISTS "{COPY_NAME}"')
    conn.close()


def _env_for(db: str, storage: Path) -> dict:
    env = os.environ.copy()
    env["DATABASE_URL"] = _with_db(_owner_url(), db)
    env.pop("APP_DATABASE_URL", None)
    env["DB_TENANT_RLS"] = "off"
    env["STORAGE_LOCAL_PATH"] = str(storage)
    return env


def _alembic(db: str, args: list[str], storage: Path):
    rc, out, err = _run([sys.executable, "-m", "alembic"] + args,
                        env=_env_for(db, storage))
    return rc, out.decode(errors="replace"), err.decode(errors="replace")


def _migrate(db: str, storage: Path) -> list[dict]:
    steps = []
    before = _state(db)
    if before["revision"] != PRE_REV:
        raise SystemExit(f"{db}: expected {PRE_REV}, got {before['revision']}")
    rc, out, err = _alembic(db, ["upgrade", "head"], storage)
    steps.append({"step": "alembic_upgrade_head", "exit": rc,
                  "out": out.strip()[-400:], "err": err.strip()[-400:]})
    if rc != 0:
        raise SystemExit(f"{db}: alembic upgrade head failed: " + err[-800:])
    after = _state(db)
    for key in ("revision", "override_table", "gate_trigger"):
        steps.append({"step": f"after_{key}", "value": after[key]})
    if after["revision"] != POST_REV:
        raise SystemExit(f"{db}: expected revision {POST_REV}, got {after['revision']}")
    if after["override_table"] != "risk_gate_overrides":
        raise SystemExit(f"{db}: risk_gate_overrides table missing")
    if after["gate_trigger"] != "trg_enforce_approval_version_gate":
        raise SystemExit(f"{db}: gate trigger missing")
    for key in ("contracts", "clauses", "audit_entries"):
        if after[key] != before[key]:
            raise SystemExit(f"{db}: {key} count changed {before[key]} -> {after[key]}")
    return steps


def _backfill(db: str) -> dict:
    from sqlalchemy import text
    eng = _engine(db)
    try:
        with eng.connect() as c:
            pending_before = c.execute(text(
                f"select count(distinct a.contract_id) from approvals a where {PENDING_SQL}"
            )).scalar()
            result = c.execute(text(BACKFILL_SQL))
            c.commit()
            bindings = c.execute(text(
                "select count(*) from approval_version_bindings")).scalar()
            current = c.execute(text(
                "select count(*) from approvals a where a.superseded_at is null")).scalar()
            return {"inserted": result.rowcount, "bindings_total": bindings,
                    "approval_rows_current": current,
                    "pending_contracts": pending_before}
    finally:
        eng.dispose()


def _run_approval_tests(db: str, storage: Path) -> dict:
    env = _env_for(db, storage)
    xml = storage / "approval_tests.xml"
    cmd = [sys.executable, "-m", "pytest", "-q", "--tb=short",
           f"--junitxml={xml}"] + TESTS
    started = time.perf_counter()
    rc, out, err = _run(cmd, env=env, timeout=900)
    seconds = round(time.perf_counter() - started, 2)
    text_out = out.decode(errors="replace") + "\n" + err.decode(errors="replace")
    tail = "\n".join(text_out.strip().splitlines()[-15:])
    counts = {"total": 0, "passed": 0, "failed": 0, "error": 0, "skipped": 0}
    if xml.exists():
        for case in ET.parse(xml).iter("testcase"):
            counts["total"] += 1
            if case.find("skipped") is not None:
                counts["skipped"] += 1
            elif case.find("failure") is not None:
                counts["failed"] += 1
            elif case.find("error") is not None:
                counts["error"] += 1
            else:
                counts["passed"] += 1
    return {"exit_code": rc, "seconds": seconds, "counts": counts,
            "tail": tail, "database": db}


def _verify_chain(db: str, storage: Path) -> dict:
    code = (
        "import json; from app.db.session import SessionLocal; "
        "from app.services.audit.chain import verify_chain, verify_anchor; "
        "db=SessionLocal(); print(json.dumps({'chain': verify_chain(db), "
        "'anchor': verify_anchor(db)}, default=str)); db.close()"
    )
    rc, out, err = _run([sys.executable, "-c", code], env=_env_for(db, storage))
    if rc != 0:
        return {"error": err.decode(errors="replace")[-500:]}
    try:
        return json.loads(out.decode(errors="replace").strip().splitlines()[-1])
    except Exception:
        return {"raw": out.decode(errors="replace")[-500:]}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--copy-only", action="store_true")
    parser.add_argument("--keep-copy", action="store_true")
    args = parser.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    payload = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "live_database": LIVE_NAME, "copy_database": COPY_NAME,
               "live_state_before": _state(LIVE_NAME)}
    if payload["live_state_before"]["revision"] != PRE_REV:
        raise SystemExit(
            f"live database is not at {PRE_REV}; refusing to continue "
            f"(found {payload['live_state_before']['revision']})")
    if payload["live_state_before"]["pending_contracts_without_version"]:
        raise SystemExit(
            "live has pending approvals on contracts without a version; these "
            "cannot be bound. Resolve them before enabling the gate.")

    backup = _backup_live()
    payload["backup"] = {"path": str(backup), "bytes": backup.stat().st_size}
    dump = backup.read_bytes()

    _recreate_copy(dump)
    payload["copy_state_before"] = _state(COPY_NAME)
    payload["copy_migration"] = _migrate(COPY_NAME, OUT_DIR)
    payload["copy_backfill"] = _backfill(COPY_NAME)
    payload["copy_state_after"] = _state(COPY_NAME)

    tests = _run_approval_tests(COPY_NAME, OUT_DIR)
    payload["approval_tests_on_copy"] = tests
    print("copy approval tests:", tests["counts"], "exit", tests["exit_code"],
          f"in {tests['seconds']}s", flush=True)
    if tests["exit_code"] != 0:
        payload["stopped_after"] = "approval tests failed on copy; live not changed"
        (OUT_DIR / "rollout.json").write_text(json.dumps(payload, indent=2, default=str))
        print(tests["tail"])
        if not args.keep_copy:
            _drop_copy()
        return 1

    payload["copy_chain"] = _verify_chain(COPY_NAME, OUT_DIR)
    if args.copy_only:
        payload["stopped_after"] = "copy-only run; live not changed"
        if not args.keep_copy:
            _drop_copy()
        (OUT_DIR / "rollout.json").write_text(json.dumps(payload, indent=2, default=str))
        print(json.dumps({"copy_state_after": payload["copy_state_after"],
                          "copy_chain": payload["copy_chain"]}, indent=2, default=str))
        return 0

    payload["live_migration"] = _migrate(LIVE_NAME, OUT_DIR)
    payload["live_backfill"] = _backfill(LIVE_NAME)
    payload["live_state_after"] = _state(LIVE_NAME)
    payload["live_chain"] = _verify_chain(LIVE_NAME, OUT_DIR)
    before, after = payload["live_state_before"], payload["live_state_after"]
    for key in ("contracts", "clauses", "audit_entries"):
        if after[key] != before[key]:
            raise SystemExit(f"live {key} count changed {before[key]} -> {after[key]}")

    if not args.keep_copy:
        _drop_copy()
        payload["copy_dropped"] = True
    payload["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    (OUT_DIR / "rollout.json").write_text(json.dumps(payload, indent=2, default=str))
    print(json.dumps({
        "live_before": before,
        "live_after": after,
        "approval_tests_on_copy": tests["counts"],
        "live_chain": payload["live_chain"],
    }, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
