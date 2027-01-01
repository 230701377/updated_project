#!/usr/bin/env bash
# Task H-1: collect 60 real SEC EDGAR EX-10 contracts into results/task-h-real/manifest.csv.
# Needs SCRATCH/sec_user_agent.txt (scratch/sec_user_agent.txt) or SEC_USER_AGENT.
# Cached downloads in data/real_contracts/raw and cache/ are reused; a fresh run
# makes polite EDGAR requests (<= ~4.5 per second).
set -euo pipefail
cd "$(dirname "$0")/../backend"
.venv/Scripts/python.exe -u scripts/h_real_collect.py
