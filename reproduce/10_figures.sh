#!/usr/bin/env bash
# Rebuild the paper figures and numbers pack from saved reports.
set -euo pipefail
cd "$(dirname "$0")/../backend"
.venv/Scripts/python.exe scripts/generate_paper_figures.py
