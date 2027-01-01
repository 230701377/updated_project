#!/usr/bin/env bash
# Task H-6: check that the Task H evidence files exist and that no human label
# was filled by the assistant.
set -euo pipefail
cd "$(dirname "$0")/../backend"
.venv/Scripts/python.exe scripts/h_real_check_outputs.py
