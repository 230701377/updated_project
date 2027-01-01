#!/usr/bin/env bash
# Task H-3: CUAD test clauses vs real study clauses (needs contracts_realstudy from 19).
set -euo pipefail
cd "$(dirname "$0")/../backend"
.venv/Scripts/python.exe scripts/h_real_cuad_compare.py \
  --db-url 'postgresql+psycopg2://contracts:contracts@localhost:5432/contracts_realstudy'
