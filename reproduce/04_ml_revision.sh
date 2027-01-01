#!/usr/bin/env bash
# Rebuild results/ml_revision.json (Task R3: table, thresholds, out-of-set, calibrated SVM).
set -euo pipefail
cd "$(dirname "$0")/../backend"
.venv/Scripts/python.exe scripts/ml_revision_evidence.py
