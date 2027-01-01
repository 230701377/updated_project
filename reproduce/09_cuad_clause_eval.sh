#!/usr/bin/env bash
# Rebuild the served clause evaluation (CUAD 1,000 test clauses). Needs ../CUAD_v1.
set -euo pipefail
cd "$(dirname "$0")/../backend"
.venv/Scripts/python.exe scripts/evaluate_cuad_clauses.py
