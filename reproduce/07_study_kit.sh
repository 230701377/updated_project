#!/usr/bin/env bash
# Rebuild the synthetic walkthrough kit (Task R5) and check the analysis script.
set -euo pipefail
cd "$(dirname "$0")/../backend"
.venv/Scripts/python.exe scripts/build_study_kit.py
.venv/Scripts/python.exe scripts/analyze_decision_study.py \
  --records ../results/task-r5-study/participant_record.csv \
  --scenarios ../results/task-r5-study/scenarios.json
