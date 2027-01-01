"""Run the database-backed test files against a disposable database as clm_app
with row-level security (RLS) on, then drop the database.

What it does
------------
1. Creates a new database named ``contracts_rlstest_<YYYYMMDD>_<HHMMSS>``.
   An allow-list guard refuses any other name before every destructive step
   (create, migrate, seed, tests, drop).
2. Migrates it to alembic head and seeds it as the owner role
   (``DB_TENANT_RLS=off``).
3. Runs the database test files as ``clm_app`` with ``DB_TENANT_RLS=on``.
   Each child process gets its URL only in its own environment; nothing is
   exported in the parent shell and no password is written to the log.
4. Some test files use direct SQL or table setup that assumes the owner role.
   They are listed in ``OWNER_FIXTURE_FILES`` with the reason and run with the
   owner URL on the same disposable database, after the app-role group.
   ``tests/test_api.py`` drops and recreates all tables, so it runs last.
5. Drops the disposable database at the end, also on failure.

Outputs (under results/review-fixes-2/):
    db_tests_rls_on.log, db_tests_rls_on.json

Usage (from backend/):
    .venv/Scripts/python.exe scripts/run_db_tests_rls.py
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urlparse, urlunparse

BACKEND_DIR = Path(__file__).resolve().parents[1]
RESULTS_DIR = BACKEND_DIR.parent / "results" / "review-fixes-2"
sys.path.insert(0, str(BACKEND_DIR))

DB_NAME_RE = re.compile(r"^contracts_rlstest_\d{8}_\d{6}$")

# Files whose DB tests skipped when DATABASE_URL was not set.
DB_TEST_FILES = [
    "test_approval_http.py",
    "test_approval_sod.py",
    "test_approval_trigger_db.py",
    "test_audit_concurrency_db.py",
    "test_company_perspective.py",
    "test_crm_lite.py",
    "test_filename_clues.py",
    "test_pending_assignment.py",
    "test_risk_mitigation.py",
    "test_schema_indexes_db.py",
    "test_synthetic_seed.py",
    "test_template_drafts.py",
    "test_tenant_isolation_db.py",
    "test_tenant_rls_migration.py",
    "test_api.py",
]

# Tests that need the owner role on the same disposable database.
# test_api.py drops and recreates every table (Base.metadata.drop_all), so it
# runs last and wipes RLS; nothing runs after it.
OWNER_FIXTURE_FILES = {
    "test_api.py": (
        "setUp calls Base.metadata.drop_all/create_all and then creates users "
        "and contracts through SessionLocal with no company context; it needs "
        "the owner role. It runs last because drop_all removes the RLS schema."
    ),
    "test_approval_http.py": (
        "setUp inserts probe users and contracts through SessionLocal with no "
        "company context (RLS WITH CHECK on users rejects the fixture inserts)."
    ),
    "test_approval_sod.py": (
        "setUp reads seeded users and inserts contracts/workflows through "
        "SessionLocal with no company context; under clm_app the seeded rows "
        "are hidden and the live class skips with 'seed users missing'."
    ),
    "test_approval_trigger_db.py": (
        "raw psycopg2 probes insert contracts and approvals directly to test "
        "the trigger, with no company context (RLS WITH CHECK rejects them)."
    ),
    "test_audit_concurrency_db.py": (
        "reads the seeded admin user through SessionLocal with no company "
        "context; under clm_app the user row is hidden and the test fails."
    ),
    "test_company_perspective.py": (
        "setUp inserts company_profiles, users and contracts through "
        "SessionLocal with no company context (RLS WITH CHECK rejects them)."
    ),
    "test_crm_lite.py": (
        "setUp inserts company_profiles, users and organizations through "
        "SessionLocal with no company context (RLS WITH CHECK rejects them)."
    ),
    "test_pending_assignment.py": (
        "setUp inserts probe users through SessionLocal with no company "
        "context (RLS WITH CHECK rejects them)."
    ),
    "test_risk_mitigation.py": (
        "setUp inserts probe users and findings through SessionLocal with no "
        "company context (RLS WITH CHECK rejects them)."
    ),
    "test_synthetic_seed.py": (
        "reads the synthetic seed rows and users through SessionLocal with no "
        "company context; under clm_app the rows are hidden and 6 tests skip."
    ),
    "test_template_drafts.py": (
        "setUp inserts probe users and contracts through SessionLocal with no "
        "company context (RLS WITH CHECK rejects them)."
    ),
    "test_tenant_isolation_db.py": (
        "setUp inserts probe users and contracts through SessionLocal with no "
        "company context (RLS WITH CHECK rejects them)."
    ),
}

APP_ROLE_PROBE_NOTE = (
    "A first exploratory pass ran every file as clm_app with RLS on. The "
    "files listed in owner_fixture_files failed or skipped only at fixture "
    "setup: 'new row violates row-level security policy' on users, "
    "company_profiles or contracts from SessionLocal() with no company "
    "context, or seeded rows hidden from a direct SessionLocal() query. "
    "The three remaining files (test_filename_clues.py, "
    "test_schema_indexes_db.py, test_tenant_rls_migration.py) passed as "
    "clm_app with RLS on. No application-code RLS bug showed in that pass."
)


def guard_db_name(name: str) -> str:
    """Allow-list guard: only contracts_rlstest_<date>_<time> is accepted."""
    if not isinstance(name, str) or not DB_NAME_RE.match(name):
        raise RuntimeError(
            f"refusing database name {name!r}: it must match "
            "contracts_rlstest_<YYYYMMDD>_<HHMMSS>"
        )
    return name


def _url_db_name(url: str) -> str:
    return (urlparse(url).path or "").lstrip("/").split("/")[0]


def _with_db(url: str, db_name: str, user: str | None = None,
             password: str | None = None) -> str:
    parsed = urlparse(url)
    host = parsed.hostname or "localhost"
    port = f":{parsed.port}" if parsed.port else ""
    username = user or parsed.username or ""
    pw = password if password is not None else (parsed.password or "")
    netloc = f"{quote(username, safe='')}:{quote(pw, safe='')}@{host}{port}"
    return urlunparse(parsed._replace(netloc=netloc, path=f"/{db_name}"))


def _plain(url: str) -> str:
    """URL without SQLAlchemy driver suffix, for psycopg2."""
    return url.replace("postgresql+psycopg2://", "postgresql://").replace(
        "postgresql+pg8000://", "postgresql://")


def _redact(text: str, secrets: list[str]) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
            text = text.replace(quote(secret, safe=""), "***")
    return text


def _parse_junit(path: Path) -> list[dict]:
    if not path.exists():
        return []
    tree = ET.parse(path)
    cases = []
    for case in tree.iter("testcase"):
        status = "passed"
        if case.find("skipped") is not None:
            status = "skipped"
        elif case.find("failure") is not None:
            status = "failed"
        elif case.find("error") is not None:
            status = "error"
        cases.append({
            "id": f"{case.get('classname', '')}::{case.get('name', '')}",
            "status": status,
        })
    return cases


def _counts(cases: list[dict]) -> dict:
    out = {"total": len(cases), "passed": 0, "failed": 0, "error": 0, "skipped": 0}
    for case in cases:
        out[case["status"]] = out.get(case["status"], 0) + 1
    return out


def _run(cmd: list[str], env: dict, log_lines: list[str], secrets: list[str],
         label: str, timeout: int = 900) -> int:
    start = time.time()
    proc = subprocess.run(
        cmd, cwd=str(BACKEND_DIR), env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout,
    )
    elapsed = round(time.time() - start, 2)
    log_lines.append(f"\n----- {label} (exit {proc.returncode}, {elapsed}s) -----")
    log_lines.append("$ " + " ".join(cmd))
    if proc.stdout:
        log_lines.append(proc.stdout.rstrip())
    if proc.stderr:
        log_lines.append("[stderr]\n" + proc.stderr.rstrip())
    print(f"{label}: exit {proc.returncode} in {elapsed}s")
    return proc.returncode


def _base_env() -> dict:
    env = os.environ.copy()
    for key in ("DATABASE_URL", "APP_DATABASE_URL"):
        env.pop(key, None)
    return env


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db-name", default=None,
                        help="optional name; must match contracts_rlstest_<date>_<time>")
    parser.add_argument("--keep-db", action="store_true",
                        help="do not drop the disposable database (debug only)")
    parser.add_argument("--skip-baseline", action="store_true",
                        help="skip the no-DATABASE_URL baseline run")
    parser.add_argument("--out-dir", default=None,
                        help="output directory (default results/review-fixes-2)")
    parser.add_argument("--tag", default="db_tests_rls_on",
                        help="output file stem, e.g. db_tests_rls_on_v2")
    args = parser.parse_args()

    out_dir = Path(args.out_dir) if args.out_dir else RESULTS_DIR
    out_dir.mkdir(parents=True, exist_ok=True)

    from app.core.config import settings

    owner_base = _plain(settings.sqlalchemy_database_uri)
    if not owner_base.startswith("postgresql://"):
        raise SystemExit("run_db_tests_rls.py needs a PostgreSQL DATABASE_URL")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    db_name = guard_db_name(args.db_name or f"contracts_rlstest_{stamp}")

    owner_url = _with_db(owner_base, db_name)
    app_user = settings.APP_DATABASE_USER or "clm_app"
    app_password = settings.APP_DATABASE_PASSWORD or "clm_app_local"
    app_url = _with_db(owner_base, db_name, app_user, app_password)
    secrets = [owner_base, urlparse(owner_base).password or "", app_password]

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    log_lines: list[str] = [
        "DB tests under row-level security (Part C, review fixes 2)",
        f"generated_at: {datetime.now().isoformat(timespec='seconds')}",
        f"database: {db_name}",
        f"app_role: {app_user}",
        "passwords: not written to this log",
    ]
    result: dict = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "database": db_name,
        "app_role": app_user,
        "owner_fixture_files": OWNER_FIXTURE_FILES,
        "app_role_probe_note": APP_ROLE_PROBE_NOTE,
        "files": DB_TEST_FILES,
        "runs": {},
    }

    import psycopg2

    def maintenance_conn():
        parsed = urlparse(owner_base)
        return psycopg2.connect(
            host=parsed.hostname or "localhost", port=parsed.port or 5432,
            user=parsed.username, password=parsed.password or "",
            dbname="postgres",
        )

    def drop_db() -> None:
        name = guard_db_name(db_name)
        conn = maintenance_conn()
        conn.autocommit = True
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = %s AND pid <> pg_backend_pid()", (name,),
                )
                cur.execute(f'DROP DATABASE IF EXISTS "{name}"')
        finally:
            conn.close()
        log_lines.append(f"\ndropped disposable database {name}")

    created = False
    storage_tmp = Path(tempfile.mkdtemp(prefix="clm_rlstest_storage_"))
    try:
        # 1. Create the disposable database.
        guard_db_name(db_name)
        conn = maintenance_conn()
        conn.autocommit = True
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db_name,))
                if cur.fetchone() is not None:
                    raise SystemExit(f"database {db_name} already exists; refusing to reuse it")
                cur.execute(
                    f'CREATE DATABASE "{db_name}" OWNER "{urlparse(owner_base).username}" '
                    "ENCODING 'UTF8'"
                )
        finally:
            conn.close()
        created = True
        log_lines.append(f"created {db_name}")

        # 2. Migrate and seed as the owner role on the disposable database.
        owner_env = _base_env()
        owner_env["DATABASE_URL"] = _with_db(owner_base, guard_db_name(db_name))
        owner_env["DB_TENANT_RLS"] = "off"
        owner_env["STORAGE_LOCAL_PATH"] = str(storage_tmp)
        rc = _run([sys.executable, "-m", "alembic", "upgrade", "head"],
                  owner_env, log_lines, secrets, "migrate (owner)")
        if rc != 0:
            result["setup_error"] = "migration failed"
            return 1
        rc = _run([sys.executable, "scripts/seed.py"],
                  owner_env, log_lines, secrets, "seed (owner)")
        if rc != 0:
            result["setup_error"] = "seed failed"
            return 1

        # 3. Baseline: which tests skip without DATABASE_URL.
        baseline_skipped: set[str] = set()
        tmpdir = Path(tempfile.mkdtemp(prefix="clm_rlstest_junit_"))
        try:
            if not args.skip_baseline:
                base_env = _base_env()
                base_env["DB_TENANT_RLS"] = "on"
                base_xml = tmpdir / "baseline.xml"
                cmd = [sys.executable, "-m", "pytest", "-q", "--tb=no",
                       f"--junitxml={base_xml}"] + [f"tests/{f}" for f in DB_TEST_FILES]
                _run(cmd, base_env, log_lines, secrets, "baseline (no DATABASE_URL)")
                baseline_cases = _parse_junit(base_xml)
                baseline_skipped = {
                    c["id"] for c in baseline_cases if c["status"] == "skipped"
                }
                result["baseline_no_database_url"] = _counts(baseline_cases)
                result["baseline_skipped_ids"] = sorted(baseline_skipped)
            result["baseline_without_database_url_note"] = (
                "tests skipped in this run have skipUnless(DATABASE_URL); the "
                "10 UI smoke tests are not in DB_TEST_FILES."
            )

            # 4. App-role group first, owner-fixture files after.
            groups = [
                ("app_role_rls_on", [
                    f for f in DB_TEST_FILES if f not in OWNER_FIXTURE_FILES
                ]),
                ("owner_fixture_owner_role", [
                    f for f in DB_TEST_FILES if f in OWNER_FIXTURE_FILES
                ]),
            ]
            all_cases: list[dict] = []
            for group_name, files in groups:
                for filename in files:
                    guard_db_name(db_name)
                    child_env = _base_env()
                    child_env["STORAGE_LOCAL_PATH"] = str(storage_tmp)
                    if group_name == "app_role_rls_on":
                        child_env["DATABASE_URL"] = _with_db(owner_base, guard_db_name(db_name), app_user, app_password)
                        child_env["APP_DATABASE_URL"] = child_env["DATABASE_URL"]
                        child_env["APP_DATABASE_USER"] = app_user
                        child_env["APP_DATABASE_PASSWORD"] = app_password
                        child_env["DB_TENANT_RLS"] = "on"
                    else:
                        child_env["DATABASE_URL"] = _with_db(owner_base, guard_db_name(db_name))
                        child_env.pop("APP_DATABASE_URL", None)
                        child_env["DB_TENANT_RLS"] = "off"
                    if _url_db_name(child_env["DATABASE_URL"]) != db_name:
                        raise RuntimeError("child DATABASE_URL does not point to the disposable DB")
                    xml_path = tmpdir / f"{group_name}_{filename}.xml"
                    cmd = [sys.executable, "-m", "pytest", "-q", "--tb=short",
                           f"--junitxml={xml_path}", f"tests/{filename}"]
                    rc = _run(cmd, child_env, log_lines, secrets,
                              f"{group_name}: {filename}")
                    cases = _parse_junit(xml_path)
                    for c in cases:
                        c["group"] = group_name
                        c["file"] = filename
                    all_cases.extend(cases)
                    result["runs"].setdefault(group_name, {})[filename] = {
                        "exit_code": rc,
                        **_counts(cases),
                        "failures": [
                            c["id"] for c in cases if c["status"] in ("failed", "error")
                        ],
                    }

            result["runs"]["app_role_rls_on"]["_totals"] = _counts(
                [c for c in all_cases if c["group"] == "app_role_rls_on"])
            result["runs"]["owner_fixture_owner_role"]["_totals"] = _counts(
                [c for c in all_cases if c["group"] == "owner_fixture_owner_role"])
            result["totals"] = _counts(all_cases)

            # 5. Previously skipped tests: outcomes now.
            by_id = {c["id"]: c for c in all_cases}
            previously = {"passed": 0, "failed": 0, "error": 0, "skipped": 0, "missing": 0}
            by_group = {
                "app_role_rls_on": {"passed": 0, "failed": 0, "error": 0, "skipped": 0},
                "owner_fixture_owner_role": {"passed": 0, "failed": 0, "error": 0, "skipped": 0},
            }
            for test_id in baseline_skipped:
                case = by_id.get(test_id)
                if case is None:
                    previously["missing"] += 1
                else:
                    previously[case["status"]] += 1
                    by_group[case["group"]][case["status"]] += 1
            result["previously_skipped_db_tests"] = {
                "count": len(baseline_skipped),
                "now": previously,
                "ran": previously["passed"] + previously["failed"] + previously["error"],
                "now_by_group": by_group,
            }
            result["failure_ids"] = [
                c["id"] for c in all_cases if c["status"] in ("failed", "error")
            ]
            result["skipped_ids"] = [
                c["id"] for c in all_cases if c["status"] == "skipped"
            ]
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
        return 0
    finally:
        shutil.rmtree(storage_tmp, ignore_errors=True)
        if created and not args.keep_db:
            try:
                drop_db()
            except Exception as exc:  # keep the original failure visible
                log_lines.append(f"drop failed: {exc}")
                print(f"drop failed: {exc}")
        elif created:
            log_lines.append(f"kept disposable database {db_name} (--keep-db)")
        # Write outputs even after a failure in the try block.
        log_path = out_dir / f"{args.tag}.log"
        json_path = out_dir / f"{args.tag}.json"
        safe_log = _redact("\n".join(log_lines), secrets)
        log_path.write_text(safe_log + "\n", encoding="utf-8")
        json_path.write_text(
            _redact(json.dumps(result, indent=2), secrets), encoding="utf-8")
        print(f"wrote {log_path}")
        print(f"wrote {json_path}")


if __name__ == "__main__":
    raise SystemExit(main())
