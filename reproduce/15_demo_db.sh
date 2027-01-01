#!/usr/bin/env bash
# Task F5: rebuild the clean disposable contracts_demo DB and save demo counts.
set -euo pipefail
cd "$(dirname "$0")/../backend"
env -u DATABASE_URL DB_TENANT_RLS=off -u APP_DATABASE_URL .venv/Scripts/python.exe scripts/make_demo_db.py --recreate
