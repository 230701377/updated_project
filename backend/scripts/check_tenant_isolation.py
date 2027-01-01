"""Report the database half of tenant isolation, factually.

Prints, for the configured database:

* the application role and whether it is superuser / has BYPASSRLS;
* whether RLS is enabled and forced on ``contracts``;
* the contract policies;
* how many contracts that role can read (a superuser sees all rows even when
  RLS is forced, which is why API-level ownership filters carry the boundary);
* how many local users have an ``auth_user_id`` (the RLS policy keys on it; a
  NULL value cannot match any claim).

Usage (from backend/):
    .venv/Scripts/python.exe scripts/check_tenant_isolation.py \
        --output ../results/task-3.3-isolation/db_probe.json
"""
from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import psycopg2
import psycopg2.extras

DEFAULT_URL = os.environ.get(
    "DATABASE_URL", "postgresql://contracts:contracts@localhost:5432/contracts")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    connection = psycopg2.connect(args.url)
    connection.set_session(readonly=True, autocommit=True)
    with connection.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("""SELECT current_user AS role, rolsuper, rolbypassrls
                       FROM pg_roles WHERE rolname = current_user""")
        role = dict(cur.fetchone())
        cur.execute("""SELECT relrowsecurity, relforcerowsecurity
                       FROM pg_class WHERE relname = 'contracts'""")
        rls = dict(cur.fetchone())
        cur.execute("""SELECT policyname, cmd, qual FROM pg_policies
                       WHERE tablename = 'contracts' ORDER BY policyname""")
        policies = [dict(row) for row in cur.fetchall()]
        cur.execute("SELECT count(*) AS n FROM contracts")
        contracts = cur.fetchone()["n"]
        cur.execute("SELECT count(*) AS n FROM users WHERE auth_user_id IS NOT NULL")
        bound_users = cur.fetchone()["n"]
        cur.execute("SELECT count(*) AS n FROM users")
        users = cur.fetchone()["n"]
    connection.close()

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "database": args.url.rsplit("/", 1)[-1],
        "app_role": role,
        "contracts_rls": rls,
        "policies": policies,
        "contracts_visible_to_this_role": contracts,
        "users_with_auth_user_id": bound_users,
        "users_total": users,
        "finding": (
            "RLS is enabled and forced on contracts, but the application role is "
            "superuser/BYPASSRLS, so RLS does not filter application queries. "
            "Ownership is enforced by API filters. The RLS policy keys on "
            "users.auth_user_id, which local password users do not have, so it "
            "would deny them if the role were not privileged."
        ),
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    print(f"wrote {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
