"""Task H: create the disposable study database ``contracts_realstudy``.

Refuses any database name that does not start with ``contracts_realstudy``.
Drops and recreates only that database with ``--recreate``, migrates it to
alembic head and runs the standard seed (users, workflows, templates).

Usage (from backend/):
    .venv/Scripts/python.exe scripts/h_real_setup_db.py --recreate
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

DB_NAME = "contracts_realstudy"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db-name", default=DB_NAME)
    parser.add_argument("--recreate", action="store_true")
    args = parser.parse_args()

    if not args.db_name.startswith("contracts_realstudy") or args.db_name == "contracts":
        raise SystemExit(f"refusing database name {args.db_name!r}")

    from sqlalchemy.engine import make_url

    from app.core.config import settings

    base = make_url(settings.DATABASE_URL)
    url = base.set(drivername="postgresql+psycopg2", database=args.db_name)
    url_str = url.render_as_string(hide_password=False)

    import psycopg2

    conn = psycopg2.connect(
        host=base.host or "localhost", port=base.port or 5432,
        user=base.username, password=base.password or "", dbname="postgres",
    )
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (args.db_name,))
            exists = cur.fetchone() is not None
            if exists and not args.recreate:
                print(f"{args.db_name} already exists; migrating and seeding it")
            else:
                if exists:
                    cur.execute(
                        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                        "WHERE datname = %s AND pid <> pg_backend_pid()", (args.db_name,),
                    )
                    cur.execute(f'DROP DATABASE IF EXISTS "{args.db_name}"')
                cur.execute(
                    f'CREATE DATABASE "{args.db_name}" OWNER "{base.username}" ENCODING \'UTF8\''
                )
                print(f"created {args.db_name}")
    finally:
        conn.close()

    env = os.environ.copy()
    env["DATABASE_URL"] = url_str
    # Migrations and seeding use the owner role; the app now defaults RLS on.
    env["DB_TENANT_RLS"] = "off"
    env.pop("APP_DATABASE_URL", None)
    py = sys.executable
    subprocess.run([py, "-m", "alembic", "upgrade", "head"], cwd=str(BACKEND_DIR), env=env, check=True)
    subprocess.run([py, "scripts/seed.py"], cwd=str(BACKEND_DIR), env=env, check=True)
    print("ready:", args.db_name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
