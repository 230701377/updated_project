#!/usr/bin/env bash
# Re-run the frozen LEGAL-BERT and DistilBERT probes (~45 min on CPU).
set -euo pipefail
cd "$(dirname "$0")/../backend"
NEURAL_BASELINE_ALLOW_DOWNLOAD=1 .venv/Scripts/python.exe \
  scripts/run_transformer_baseline.py --models legal-bert distilbert \
  --train-limit 2000 --max-length 192
