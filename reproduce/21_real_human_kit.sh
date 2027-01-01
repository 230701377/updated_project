#!/usr/bin/env bash
# Task H-4: build the blind human-label kits (labels stay blank) and run the
# scorer, which prints "no labels filled" until people return filled sheets.
set -euo pipefail
cd "$(dirname "$0")/../backend"
.venv/Scripts/python.exe scripts/h_real_build_kit.py \
  --db-url 'postgresql+psycopg2://contracts:contracts@localhost:5432/contracts_realstudy'
.venv/Scripts/python.exe scripts/h_real_score_kit.py \
  --kit-dir ../results/task-h-real/human_kit || true
