#!/usr/bin/env bash
# Task F7: check the human-study kits and scoring/analysis scripts with dummy data only.
set -euo pipefail
cd "$(dirname "$0")/../backend"
.venv/Scripts/python.exe scripts/score_risk_sheet.py --self-test
.venv/Scripts/python.exe scripts/analyze_decision_study.py --self-test
