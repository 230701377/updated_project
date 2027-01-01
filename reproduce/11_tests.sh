#!/usr/bin/env bash
# Run the full test suite. Export DATABASE_URL to include the live DB tests.
set -euo pipefail
cd "$(dirname "$0")/../backend"
.venv/Scripts/python.exe -m pytest -q
