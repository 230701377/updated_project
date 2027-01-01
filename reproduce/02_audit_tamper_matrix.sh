#!/usr/bin/env bash
# Rebuild results/audit_tamper_matrix.json (Task R2, tamper matrix).
set -euo pipefail
cd "$(dirname "$0")/../backend"
.venv/Scripts/python.exe scripts/audit_tamper_matrix.py
