"""Test package. Turn off the in-process rate limiter for the test run.

Many tests call the API through TestClient from one client address, so the
per-minute limit would stop unrelated tests. The rate-limit test turns the
limiter back on for itself. Real processes keep the config default (on).
"""
import os

os.environ.setdefault("RATE_LIMIT_ENABLED", "false")
