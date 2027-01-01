"""Concurrent-load test for approval decisions and contract Q&A.

Reviewer 3 asked for throughput under parallel requests. This script drives the
running API (127.0.0.1:8000) with concurrent decisions on the same step and
concurrent RAG questions, then verifies the workflow and audit chain stayed
consistent.

Usage:  .venv/Scripts/python.exe scripts/load_test_approval.py [--workers 12]
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

API = "http://127.0.0.1:8000/api/v1"
REPORT = Path("ml/reports/load_test.json")

BODY = """MASTER SERVICES AGREEMENT

This Master Services Agreement is entered between Atlas Systems Inc. and Bright Path LLC.

1. Services. Supplier shall provide the services described in each statement of work.
2. Payment. Customer shall pay undisputed invoices within thirty days of receipt.
3. Termination. Either party may terminate for material breach after thirty days notice.
4. Confidentiality. Each party shall protect the other party's confidential information.
5. Limitation of Liability. Liability shall not exceed fees paid in the prior twelve months.
6. Governing Law. This Agreement is governed by the laws of the State of Delaware.
"""


def pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round((p / 100) * (len(ordered) - 1))))
    return round(ordered[idx], 2)


def summarise(values: list[float]) -> dict:
    return {
        "n": len(values),
        "mean_ms": round(statistics.mean(values), 2) if values else 0.0,
        "p50_ms": pct(values, 50),
        "p95_ms": pct(values, 95),
        "p99_ms": pct(values, 99),
        "max_ms": round(max(values), 2) if values else 0.0,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--questions", type=int, default=24)
    args = parser.parse_args()

    tok = requests.post(f"{API}/auth/login",
                        json={"email": "admin@acme.io", "password": "admin1234!"},
                        timeout=30).json()["access_token"]
    headers = {"Authorization": f"Bearer {tok}"}

    path = os.path.join(tempfile.gettempdir(), "load_test_contract.txt")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(BODY)
    with open(path, "rb") as fh:
        up = requests.post(f"{API}/contracts/upload", headers=headers,
                           files={"file": ("load_test.txt", fh, "text/plain")},
                           data={"title": f"LOAD TEST {int(time.time())}"}, timeout=180)
    up.raise_for_status()
    cid = up.json()["id"]

    for _ in range(60):
        detail = requests.get(f"{API}/contracts/{cid}", headers=headers, timeout=30).json()
        if detail.get("processing_status") in ("COMPLETED", "PARTIALLY_COMPLETED", "FAILED"):
            break
        time.sleep(1)

    sub = requests.post(f"{API}/contracts/{cid}/submit-for-review", headers=headers, timeout=60)
    sub.raise_for_status()

    # --- concurrent decisions on the SAME active step -----------------------
    timeline = requests.get(f"{API}/approvals/contract/{cid}", headers=headers,
                            timeout=30).json()
    pending = next((s for s in timeline if s.get("decision") == "pending"), None)
    if pending is None:
        print("No pending step after submit; aborting.")
        return 1

    def approve_once(_):
        start = time.perf_counter()
        try:
            r = requests.post(f"{API}/approvals/{pending['id']}/approve", headers=headers,
                              json={"decision": "approved", "comments": "load test"},
                              timeout=60)
            status = r.status_code
        except Exception as exc:  # pragma: no cover - transport failure
            status = f"error:{type(exc).__name__}"
        return status, (time.perf_counter() - start) * 1000

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        outcomes = list(pool.map(approve_once, range(args.workers)))

    statuses = [o[0] for o in outcomes]
    latencies = [o[1] for o in outcomes]
    successes = statuses.count(200)

    # Finish the remaining steps sequentially so the contract reaches approved.
    for _ in range(6):
        tl = requests.get(f"{API}/approvals/contract/{cid}", headers=headers, timeout=30).json()
        nxt = next((s for s in tl if s.get("decision") == "pending"), None)
        if nxt is None:
            break
        requests.post(f"{API}/approvals/{nxt['id']}/approve", headers=headers,
                      json={"decision": "approved", "comments": "load test"},
                      timeout=60)

    final = requests.get(f"{API}/contracts/{cid}", headers=headers, timeout=30).json()

    # --- concurrent Q&A -----------------------------------------------------
    questions = [
        "What is the limitation of liability?",
        "When can a party terminate the agreement?",
        "Which law governs this agreement?",
        "What are the payment terms?",
    ]

    def ask_once(i: int):
        start = time.perf_counter()
        r = requests.post(f"{API}/qa/ask", headers=headers,
                          json={"question": questions[i % len(questions)],
                                "contract_ids": [cid], "top_k": 5}, timeout=120)
        return r.status_code, (time.perf_counter() - start) * 1000

    with ThreadPoolExecutor(max_workers=min(args.workers, 8)) as pool:
        qa = list(pool.map(ask_once, range(args.questions)))

    chain = requests.get(f"{API}/audit/verify", headers=headers, timeout=30).json()

    report = {
        "task": "Concurrent approval decisions and RAG questions against the running API.",
        "contract_id": cid,
        "approval_concurrency": {
            "workers": args.workers,
            "statuses": {str(s): statuses.count(s) for s in set(statuses)},
            "single_success": successes == 1,
            "latency_ms": summarise(latencies),
        },
        "final_status": final.get("status"),
        "qa_concurrency": {
            "requests": args.questions,
            "statuses": {str(s): [q[0] for q in qa].count(s) for s in set(q[0] for q in qa)},
            "latency_ms": summarise([q[1] for q in qa]),
        },
        "audit": {"valid": chain.get("valid"), "entries": chain.get("total_entries")},
        "notes": ("Concurrent decisions on one step must produce exactly one success; "
                  "the rest are rejected by the row lock and state check."),
    }
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    print(f"Saved -> {REPORT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
