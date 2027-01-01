#!/usr/bin/env bash
# Rebuild the 120-row blind risk labelling sheet (Task R4).
set -euo pipefail
cd "$(dirname "$0")/../backend"
.venv/Scripts/python.exe scripts/export_risk_labeling_v2.py
