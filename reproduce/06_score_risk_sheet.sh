#!/usr/bin/env bash
# Score returned risk sheets (Task R4). Change the paths if labels are elsewhere.
set -euo pipefail
cd "$(dirname "$0")/../backend"
.venv/Scripts/python.exe scripts/score_risk_sheet.py --self-test
# Real run, after two reviewers return the sheets:
# .venv/Scripts/python.exe scripts/score_risk_sheet.py \
#   --reviewer1 ../results/task-r4-risk/risk_labeling_120_reviewer1.csv \
#   --reviewer2 ../results/task-r4-risk/risk_labeling_120_reviewer2.csv \
#   --model ../results/task-r4-risk/model_output_hidden.csv \
#   --out ../results/task-r4-risk/score.json
