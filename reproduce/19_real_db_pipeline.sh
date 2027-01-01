#!/usr/bin/env bash
# Task H-2: rebuild the disposable contracts_realstudy DB, run the study API on
# 127.0.0.1:8077 with heuristic analysis, and upload the 60 real contracts.
set -euo pipefail
cd "$(dirname "$0")/../backend"
DB_URL='postgresql+psycopg2://contracts:contracts@localhost:5432/contracts_realstudy'
# Seed with the study chain key so every audit entry (seed + runtime) uses the same HMAC key.
AUDIT_HMAC_KEY='h-realstudy-audit-chain-key-2026' \
.venv/Scripts/python.exe scripts/h_real_setup_db.py --recreate
DATABASE_URL="$DB_URL" \
STORAGE_LOCAL_PATH='../data/real_contracts/app_storage' \
LLM_PROVIDER=heuristic \
AUDIT_HMAC_KEY='h-realstudy-audit-chain-key-2026' \
AUDIT_ANCHOR_KEY='h-realstudy-external-anchor-key-2026' \
.venv/Scripts/python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8077 \
  > ../results/task-h-study_server.log 2>&1 &
SERVER_PID=$!
trap 'kill $SERVER_PID 2>/dev/null || true' EXIT
for i in $(seq 1 60); do
  if curl -s -o /dev/null "http://127.0.0.1:8077/api/v1/auth/login"; then break; fi
  sleep 1
done
.venv/Scripts/python.exe scripts/h_real_pipeline.py \
  --api http://127.0.0.1:8077 --db-url "$DB_URL"
