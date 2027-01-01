#!/usr/bin/env bash
# Task F6: signed anchor tamper test on disposable contracts_demo, then refresh the tamper matrix.
set -euo pipefail
cd "$(dirname "$0")/../backend"
env -u DATABASE_URL DB_TENANT_RLS=off -u APP_DATABASE_URL .venv/Scripts/python.exe scripts/anchor_tamper_test.py
.venv/Scripts/python.exe scripts/audit_tamper_matrix.py
