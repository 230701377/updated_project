#!/usr/bin/env bash
# Rebuild results/enforcement_ablation.json (Task R1).
set -euo pipefail
cd "$(dirname "$0")/../backend"
export DATABASE_URL='postgresql+psycopg2://contracts:contracts@localhost:5432/contracts_ablation'
.venv/Scripts/python.exe -m alembic upgrade head
.venv/Scripts/python.exe scripts/enforcement_ablation.py
