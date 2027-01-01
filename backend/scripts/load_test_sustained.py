"""Sustained mixed-workload load test against the running API.

For each concurrency level it drives a closed-loop mix for a fixed duration and
records client-side latency percentiles, error rate, and the CPU/RSS of the API
process and the PostgreSQL server processes. It prints the machine and software
specs so a reader can judge the numbers.

The workload is read-heavy, like a demo or a review day:

    5%  GET  /health
    40% GET  /contracts?limit=20
    30% GET  /contracts/{id}
    15% GET  /contracts/{id}/tracking
    10% POST /qa/ask            (scoped to one contract)

Every request is timed from the client; network is loopback only.

Usage (API on 127.0.0.1:8000, from backend/):
    .venv/Scripts/python.exe scripts/load_test_sustained.py \
        --levels 1,5,20 --duration 600 --think 0.05 \
        --output ../results/task-3.1-load/load.json
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import random
import statistics
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
import psutil

API = "http://127.0.0.1:8000"
WORKERS = 1
HEADERS: dict = {}
CONTRACT_IDS: list[str] = []
QA_CONTRACT_ID: str | None = None

# name, method, weight
MIX = [
    ("health", "GET", 5),
    ("contracts_list", "GET", 40),
    ("contract_detail", "GET", 30),
    ("tracking", "GET", 15),
    ("qa", "POST", 10),
]


def pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round((p / 100) * (len(ordered) - 1))))
    return round(ordered[idx], 2)


def summarise(values: list[float]) -> dict:
    if not values:
        return {"n": 0}
    return {
        "n": len(values),
        "mean_ms": round(statistics.mean(values), 2),
        "p50_ms": pct(values, 50),
        "p95_ms": pct(values, 95),
        "p99_ms": pct(values, 99),
        "max_ms": round(max(values), 2),
    }


def choose() -> str:
    total = sum(w for _, _, w in MIX)
    pick = random.uniform(0, total)
    upto = 0.0
    for name, _, weight in MIX:
        upto += weight
        if pick <= upto:
            return name
    return MIX[-1][0]


async def one_request(client: httpx.AsyncClient, name: str) -> tuple[str, int, float]:
    start = time.perf_counter()
    try:
        if name == "health":
            r = await client.get(f"{API}/health")
        elif name == "contracts_list":
            r = await client.get(f"{API}/api/v1/contracts", params={"limit": 20},
                                 headers=HEADERS)
        elif name == "contract_detail":
            r = await client.get(f"{API}/api/v1/contracts/{random.choice(CONTRACT_IDS)}",
                                 headers=HEADERS)
        elif name == "tracking":
            r = await client.get(
                f"{API}/api/v1/tracking/contracts/{random.choice(CONTRACT_IDS)}",
                headers=HEADERS)
        else:
            r = await client.post(f"{API}/api/v1/qa/ask", headers=HEADERS,
                                  json={"question": "What is the limitation of liability?",
                                        "contract_ids": [QA_CONTRACT_ID], "top_k": 5})
        return name, r.status_code, (time.perf_counter() - start) * 1000
    except Exception as exc:  # transport failure counts as an error
        return name, 0, (time.perf_counter() - start) * 1000


async def worker(client: httpx.AsyncClient, stop_at: float, think: float,
                 latencies: dict[str, list[float]], statuses: dict[str, int],
                 errors: list[str]) -> None:
    while time.perf_counter() < stop_at:
        name = choose()
        got_name, status, ms = await one_request(client, name)
        latencies[got_name].append(ms)
        statuses[str(status)] = statuses.get(str(status), 0) + 1
        if status == 0 or status >= 400:
            errors.append(f"{got_name}:{status}")
        if think:
            await asyncio.sleep(think)


def find_api_pid() -> int | None:
    for conn in psutil.net_connections(kind="inet"):
        if conn.laddr and conn.laddr.port == 8000 and conn.status == "LISTEN":
            return conn.pid
    return None


DB_SAMPLE = r'''
tot(){ awk "/^cpu /{print \$2+\$3+\$4+\$5+\$6+\$7+\$8}" /proc/stat; }
pg(){ awk "\$2 ~ /^\(postgres\)/ {s+=\$14+\$15} END{print s+0}" /proc/[0-9]*/stat 2>/dev/null; }
t1=$(tot); g1=$(pg); sleep 2; t2=$(tot); g2=$(pg)
awk -v t1=$t1 -v t2=$t2 -v g1=$g1 -v g2=$g2 "BEGIN{printf \"pct=%.1f\n\", 100*(g2-g1)/(t2-t1)}"
awk "/^Name:/{n=\$2} /^VmRSS:/{if(n==\"postgres\") s+=\$2} END{printf \"rss_mb=%.1f\n\", s/1024}" /proc/[0-9]*/status 2>/dev/null
'''


def sample_database() -> tuple[float, float]:
    """Read the PostgreSQL processes inside Docker Desktop's WSL2 VM.

    PostgreSQL listens on the Windows port through Docker Desktop, so there is
    no ``postgres.exe`` on the host. This reads the process counters inside the
    VM over 2 seconds and returns (cpu_percent_of_machine, rss_mb).
    """
    try:
        out = subprocess.run(
            ["wsl.exe", "-d", "docker-desktop", "-e", "sh", "-c", DB_SAMPLE],
            capture_output=True, text=True, timeout=20,
        ).stdout
    except Exception:
        return 0.0, 0.0
    cpu = rss = 0.0
    for line in out.splitlines():
        if line.startswith("pct="):
            # Clock jitter between the two reads can make the delta negative;
            # a negative CPU share is never real, so clamp it to zero.
            cpu = max(0.0, float(line.split("=", 1)[1]))
        elif line.startswith("rss_mb="):
            rss = float(line.split("=", 1)[1])
    return cpu, rss


class Sampler(threading.Thread):
    def __init__(self, api_pids: list[int], interval: float = 2.0):
        super().__init__(daemon=True)
        self.api_pids = api_pids
        self.interval = interval
        self.stop = threading.Event()
        self.samples: list[dict] = []

    def run(self) -> None:
        apis = []
        for pid in self.api_pids:
            try:
                proc = psutil.Process(pid)
                proc.cpu_percent(None)
                apis.append(proc)
            except psutil.Error:
                continue
        while not self.stop.is_set():
            api_cpu = 0.0
            rss = 0.0
            for api in apis:
                try:
                    api_cpu += api.cpu_percent(None)
                    rss += api.memory_info().rss / (1024 * 1024)
                except psutil.Error:
                    continue
            pg_cpu, pg_rss = sample_database()
            self.samples.append({
                "t": round(time.time(), 2),
                "api_cpu_pct": round(api_cpu, 1),
                "api_rss_mb": round(rss, 1),
                "postgres_cpu_pct": round(pg_cpu, 1),
                "postgres_rss_mb": round(pg_rss, 1),
            })
            self.stop.wait(self.interval)


def specs() -> dict:
    return {
        "cpu": platform.processor() or "unknown",
        "logical_cpus": psutil.cpu_count(logical=True),
        "physical_cpus": psutil.cpu_count(logical=False),
        "total_ram_gb": round(psutil.virtual_memory().total / 1024 ** 3, 1),
        "os": f"{platform.system()} {platform.release()} ({platform.version()})",
        "python": sys.version.split()[0],
        "postgres": ("16.15 in Docker Desktop's WSL2 VM (pgvector/pgvector:pg16), "
                     "port 5432 forwarded to 127.0.0.1; CPU/RSS read from the "
                     "postgres processes inside that VM"),
        "api": f"uvicorn, {WORKERS} worker(s), 127.0.0.1:8000",
        "client": "httpx AsyncClient, loopback network",
        "cpu_percent_note": ("API CPU is percent of one logical CPU per process and "
                             "can exceed 100. Database CPU is percent of the whole WSL "
                             "VM summed over all postgres processes (all CPUs)."),
    }


async def run_level(level: int, duration: float, think: float,
                    api_pids: list[int]) -> dict:
    latencies: dict[str, list[float]] = {name: [] for name, _, _ in MIX}
    statuses: dict[str, int] = {}
    errors: list[str] = []
    sampler = Sampler(api_pids)
    limits = httpx.Limits(max_connections=level + 5, max_keepalive_connections=level + 5)
    timeout = httpx.Timeout(120.0)
    sampler.start()
    started = datetime.now(timezone.utc).isoformat()
    t0 = time.perf_counter()
    stop_at = t0 + duration
    async with httpx.AsyncClient(limits=limits, timeout=timeout) as client:
        await asyncio.gather(*(worker(client, stop_at, think, latencies, statuses, errors)
                               for _ in range(level)))
    elapsed = time.perf_counter() - t0
    sampler.stop.set()
    sampler.join(timeout=5)

    all_values = [v for values in latencies.values() for v in values]
    requests = len(all_values)
    failed = sum(c for s, c in statuses.items() if s == "0" or int(s) >= 400)
    per_endpoint = {name: summarise(values) for name, values in latencies.items()}
    samples = sampler.samples
    return {
        "concurrency": level,
        "duration_s": round(elapsed, 1),
        "started_at": started,
        "requests": requests,
        "throughput_rps": round(requests / elapsed, 2),
        "error_rate": round(failed / requests, 4) if requests else 0.0,
        "errors": errors[:30],
        "status_counts": statuses,
        "latency_ms": summarise(all_values),
        "latency_by_endpoint_ms": per_endpoint,
        "api_cpu_pct_mean": round(statistics.mean([s["api_cpu_pct"] for s in samples]), 1)
        if samples else 0.0,
        "api_cpu_pct_max": max((s["api_cpu_pct"] for s in samples), default=0.0),
        "api_rss_mb_max": max((s["api_rss_mb"] for s in samples), default=0.0),
        "postgres_cpu_pct_mean": round(statistics.mean([s["postgres_cpu_pct"] for s in samples]), 1)
        if samples else 0.0,
        "postgres_cpu_pct_max": max((s["postgres_cpu_pct"] for s in samples), default=0.0),
        "postgres_rss_mb_max": max((s["postgres_rss_mb"] for s in samples), default=0.0),
        "samples": samples,
    }


async def main_async(args) -> int:
    global HEADERS, CONTRACT_IDS, QA_CONTRACT_ID, WORKERS
    WORKERS = args.workers
    async with httpx.AsyncClient(timeout=60) as client:
        login = await client.post(f"{API}/api/v1/auth/login",
                                  json={"email": "admin@acme.io", "password": "admin1234!"})
        login.raise_for_status()
        token = login.json()["access_token"]
        HEADERS = {"Authorization": f"Bearer {token}"}
        listing = await client.get(f"{API}/api/v1/contracts", params={"limit": 30},
                                   headers=HEADERS)
        listing.raise_for_status()
        rows = listing.json()
        CONTRACT_IDS = [row["id"] for row in rows]
        if not CONTRACT_IDS:
            raise SystemExit("No contracts in the database; seed it first.")
        QA_CONTRACT_ID = CONTRACT_IDS[0]

    api_pids = [int(x) for x in str(args.api_pids).split(",") if x.strip()]
    api_pid = api_pids[0]

    report = {
        "task": "Sustained mixed-workload load test",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "specs": specs(),
        "workload": {name: weight for name, _, weight in MIX},
        "think_time_s": args.think,
        "contracts_in_db": len(CONTRACT_IDS),
        "api_pid": api_pid,
        "api_pids": api_pids,
        "levels": [],
    }
    for level in args.levels:
        print(f"level {level}: {args.duration:.0f}s", flush=True)
        result = await run_level(level, args.duration, args.think, api_pids)
        print(f"  {result['requests']} requests, {result['throughput_rps']} rps, "
              f"p95 {result['latency_ms'].get('p95_ms')} ms, "
              f"error {result['error_rate']}", flush=True)
        report["levels"].append(result)

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"wrote {output}")
    return 0


def main() -> int:
    global API
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--levels", default="1,5,20")
    parser.add_argument("--duration", type=float, default=600.0)
    parser.add_argument("--think", type=float, default=0.05)
    parser.add_argument("--output", default="../results/task-3.1-load/load.json")
    parser.add_argument("--api-pids", default=None,
                        help="comma-separated API process ids; default: the listener on port 8000")
    parser.add_argument("--api-base", default=API)
    parser.add_argument("--workers", type=int, default=1)
    args = parser.parse_args()
    API = args.api_base
    args.levels = [int(x) for x in args.levels.split(",") if x.strip()]
    if not args.api_pids:
        pid = find_api_pid()
        if pid is None:
            raise SystemExit("Could not find the process listening on 127.0.0.1:8000")
        args.api_pids = str(pid)
    random.seed(1234)
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
