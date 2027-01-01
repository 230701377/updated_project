#!/usr/bin/env bash
# Task F4: run the company-isolation attack matrix on the disposable contracts_tenancy DB.
set -euo pipefail
cd "$(dirname "$0")/../backend"
env -u DATABASE_URL .venv/Scripts/python.exe scripts/tenant_rls_attack.py
