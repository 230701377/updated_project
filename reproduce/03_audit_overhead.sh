#!/usr/bin/env bash
# Rebuild results/audit_overhead.json (Task R2, write and verify cost).
set -euo pipefail
cd "$(dirname "$0")/../backend"
export DATABASE_URL='postgresql+psycopg2://contracts:contracts@localhost:5432/contracts_ablation'
.venv/Scripts/python.exe scripts/audit_overhead.py
