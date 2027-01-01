#!/usr/bin/env bash
# Task F2: train and evaluate the 29-label calibrated LinearSVC candidate.
set -euo pipefail
cd "$(dirname "$0")/../backend"
env -u DATABASE_URL .venv/Scripts/python.exe scripts/task_f2_svm_29label.py
