#!/usr/bin/env bash
# Task F3: capture the real UI screens and run the smoke tests.
# Needs the local backend (127.0.0.1:8000) and frontend (127.0.0.1:3000) running.
set -euo pipefail
cd "$(dirname "$0")/../backend"
env -u DATABASE_URL .venv/Scripts/python.exe scripts/capture_ui_task_f3.py
env -u DATABASE_URL UI_SMOKE=1 .venv/Scripts/python.exe -m pytest -q --disable-warnings tests/test_ui_smoke.py
