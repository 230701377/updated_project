"""Review fixes 4, Part 2: sustained load with RLS on and 1/2/4 workers.

Creates one disposable ``contracts_load_<timestamp>`` database, migrates and
seeds it as owner, then runs the same mixed workload as
``load_test_sustained.py`` in four configurations:

  a) 1 worker, RLS off
  b) 1 worker, RLS on (clm_app)
  c) 2 workers, RLS on
  d) 4 workers, RLS on

Each configuration uses the same duration (default 180 s) at 1, 5 and 20
clients. Servers are stopped after each run and the database is dropped at the
end. No live row is touched.

Usage (from backend/):
    .venv/Scripts/python.exe scripts/review4_load_rls.py [--duration 180]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlparse, urlunparse

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
sys.path.insert(0, str(BACKEND))
OUT_DIR = ROOT / "results" / "review-fixes-4"
DB_RE = re.compile(r"^contracts_load_\d{8}_\d{6}$")


def plain(url: str) -> str:
    return url.replace("postgresql+psycopg2://", "postgresql://")


def with_db(url: str, db: str, user: str | None = None, password: str | None = None) -> str:
    p = urlparse(url)
    host = p.hostname or "localhost"
    port = f":{p.port}" if p.port else ""
    username = user or p.username or ""
    pw = password if password is not None else (p.password or "")
    netloc = f"{quote(username, safe='')}:{quote(pw, safe='')}@{host}{port}"
    return urlunparse(p._replace(netloc=netloc, path=f"/{db}"))


def guard(name: str) -> str:
    if not DB_RE.match(name):
        raise SystemExit(f"refusing database name {name!r}")
    return name


def admin(db: str = "postgres"):
    import psycopg2
    return psycopg2.connect(plain(with_db(BASE, db)))


def create_db(name: str) -> None:
    import psycopg2
    from psycopg2 import sql
    conn = admin(); conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname=%s", (name,))
            if cur.fetchone():
                raise SystemExit(f"database {name} exists")
            guard(name)
            cur.execute(sql.SQL("CREATE DATABASE {} OWNER {}").format(
                sql.Identifier(name), sql.Identifier(urlparse(BASE).username)))
    finally:
        conn.close()


def drop_db(name: str) -> None:
    from psycopg2 import sql
    conn = admin(); conn.autocommit = True
    try:
        with conn.cursor() as cur:
            guard(name)
            cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                        "WHERE datname=%s AND pid<>pg_backend_pid()", (name,))
            guard(name)
            cur.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(name)))
    finally:
        conn.close()


def child_env(url: str, rls: bool, app_url: str | None = None) -> dict:
    env = os.environ.copy()
    env.pop("DATABASE_URL", None)
    env.pop("APP_DATABASE_URL", None)
    env["DATABASE_URL"] = url
    env["DB_TENANT_RLS"] = "on" if rls else "off"
    if app_url:
        env["APP_DATABASE_URL"] = app_url
    return env


def run(cmd: list[str], env: dict, timeout: int = 1200) -> None:
    proc = subprocess.run(cmd, cwd=str(BACKEND), env=env, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(f"{cmd[-1]} failed: {(proc.stderr or proc.stdout)[-1500:]}")


def wait_up(timeout: float = 90.0) -> None:
    import httpx
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if httpx.get("http://127.0.0.1:8000/health", timeout=2).status_code == 200:
                return
        except Exception:
            pass
        time.sleep(1)
    raise RuntimeError("API did not become healthy")


def wait_down(timeout: float = 30.0) -> None:
    import httpx
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            httpx.get("http://127.0.0.1:8000/health", timeout=1)
        except Exception:
            return
        time.sleep(0.5)


def start_server(workers: int, rls: bool, app_url: str | None) -> subprocess.Popen:
    import psutil
    env = child_env(OWNER_URL, rls, app_url)
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
         "--port", "8000", "--workers", str(workers)],
        cwd=str(BACKEND), env=env,
    )
    wait_up()
    return proc


def tree_pids(parent: subprocess.Popen) -> list[int]:
    import psutil
    try:
        root = psutil.Process(parent.pid)
        return [parent.pid] + [p.pid for p in root.children(recursive=True)]
    except psutil.Error:
        return [parent.pid]


def stop_server(parent: subprocess.Popen) -> bool:
    import psutil
    try:
        root = psutil.Process(parent.pid)
        procs = root.children(recursive=True) + [root]
        for p in procs:
            try:
                p.terminate()
            except psutil.Error:
                pass
        _, alive = psutil.wait_procs(procs, timeout=15)
        for p in alive:
            try:
                p.kill()
            except psutil.Error:
                pass
        parent.wait(timeout=15)
    except Exception:
        pass
    wait_down()
    time.sleep(2)
    return find_listener() is None


def find_listener() -> int | None:
    import psutil
    for conn in psutil.net_connections(kind="inet"):
        if conn.laddr and conn.laddr.port == 8000 and conn.status == "LISTEN":
            return conn.pid
    return None


def summarize(config: dict, run_data: dict) -> dict:
    return {**config, **{k: run_data[k] for k in (
        "duration_s", "requests", "throughput_rps", "error_rate", "errors",
        "status_counts", "latency_ms", "latency_by_endpoint_ms",
        "api_cpu_pct_mean", "api_cpu_pct_max", "api_rss_mb_max",
        "postgres_cpu_pct_mean", "postgres_cpu_pct_max")}}


def main() -> int:
    global BASE, OWNER_URL
    ap = argparse.ArgumentParser()
    ap.add_argument("--duration", type=float, default=180.0)
    ap.add_argument("--levels", default="1,5,20")
    ap.add_argument("--db-name", default=None)
    ap.add_argument("--keep-db", action="store_true")
    ap.add_argument("--skip-seed", action="store_true")
    args = ap.parse_args()

    from app.core.config import settings
    BASE = plain(settings.sqlalchemy_database_uri)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    name = guard(args.db_name or f"contracts_load_{stamp}")
    OWNER_URL = with_db(BASE, name)
    user = settings.APP_DATABASE_USER or "clm_app"
    password = settings.APP_DATABASE_PASSWORD or "clm_app_local"
    APP_URL = with_db(BASE, name, user, password)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    created = False
    configs = [
        {"id": "a", "workers": 1, "rls": False},
        {"id": "b", "workers": 1, "rls": True},
        {"id": "c", "workers": 2, "rls": True},
        {"id": "d", "workers": 4, "rls": True},
    ]
    results, server_pids = [], []
    current = {"proc": None}
    try:
        create_db(name); created = True
        run([sys.executable, "-m", "alembic", "upgrade", "head"],
            child_env(OWNER_URL, False), timeout=900)
        if not args.skip_seed:
            run([sys.executable, "scripts/seed.py"], child_env(OWNER_URL, False))
            run([sys.executable, "scripts/seed_synthetic_demo.py"], child_env(OWNER_URL, False))
        import psycopg2
        conn = admin(name)
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contracts"); contracts = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM users"); users = cur.fetchone()[0]
        conn.close()
        for cfg in configs:
            print(f"config {cfg['id']}: {cfg['workers']} worker(s), RLS {'on' if cfg['rls'] else 'off'}", flush=True)
            proc = start_server(cfg["workers"], cfg["rls"], APP_URL if cfg["rls"] else None)
            current["proc"] = proc
            pids = tree_pids(proc)
            server_pids.append({"config": cfg["id"], "pids": pids})
            out = OUT_DIR / f"load_run_{cfg['id']}.json"
            run([sys.executable, "scripts/load_test_sustained.py",
                 "--levels", args.levels, "--duration", str(args.duration),
                 "--api-pids", ",".join(str(p) for p in pids),
                 "--workers", str(cfg["workers"]), "--output", str(out)],
                os.environ.copy(), timeout=int(args.duration * 3 * 3 + 600))
            stopped = stop_server(proc)
            current["proc"] = None
            if not stopped:
                raise RuntimeError(f"port 8000 still open after config {cfg['id']}")
            data = json.loads(out.read_text(encoding="utf-8"))
            for level in data["levels"]:
                results.append(summarize({**cfg, "concurrency": level["concurrency"]}, level))
        payload = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "database": name,
            "duration_s_per_level": args.duration,
            "seed": {"contracts": contracts, "users": users,
                     "standard_seed": True, "synthetic_seed": True},
            "workload": {"health": 5, "contracts_list": 40, "contract_detail": 30,
                         "tracking": 15, "qa": 10, "think_time_s": 0.05},
            "protocol_note": ("Client-side latencies on loopback; API CPU is percent of "
                              "one logical CPU summed over the API process tree; PostgreSQL "
                              "CPU is percent of the Docker WSL VM."),
            "configs": configs,
            "server_pids": server_pids,
            "levels": results,
        }
        by = {(r["id"], r["concurrency"]): r for r in results}
        deltas = {}
        for level in sorted({r["concurrency"] for r in results}):
            a, b, c, d = (by[(x, level)] for x in "abcd")
            deltas[str(level)] = {
                "rls_overhead_b_vs_a": {
                    "throughput_ratio": round(b["throughput_rps"] / a["throughput_rps"], 3),
                    "p95_ratio": round(b["latency_ms"]["p95_ms"] / a["latency_ms"]["p95_ms"], 3)},
                "workers_c_vs_b": {
                    "throughput_ratio": round(c["throughput_rps"] / b["throughput_rps"], 3),
                    "p95_ratio": round(c["latency_ms"]["p95_ms"] / b["latency_ms"]["p95_ms"], 3)},
                "workers_d_vs_b": {
                    "throughput_ratio": round(d["throughput_rps"] / b["throughput_rps"], 3),
                    "p95_ratio": round(d["latency_ms"]["p95_ms"] / b["latency_ms"]["p95_ms"], 3)},
            }
        payload["deltas"] = deltas
        (OUT_DIR / "load_rls_workers.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")

        md = ["# Load test with RLS on and 1, 2 and 4 workers", "",
              f"Database `{name}` (disposable, dropped after the run); {contracts} contracts, "
              f"{users} users; {args.duration:.0f} s per level; levels 1, 5, 20 clients; "
              "same mixed workload as `load_test_sustained.py`.", "",
              "| Config | Workers | RLS | Clients | Requests | Errors | req/s | p50 | p95 | p99 | API CPU mean/max % | API RSS max MB | PG CPU max % |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for r in results:
            md.append(f"| {r['id']} | {r['workers']} | {'on' if r['rls'] else 'off'} | "
                      f"{r['concurrency']} | {r['requests']} | {r['error_rate']:.4f} | "
                      f"{r['throughput_rps']:.2f} | {r['latency_ms']['p50_ms']:.1f} | "
                      f"{r['latency_ms']['p95_ms']:.1f} | {r['latency_ms']['p99_ms']:.1f} | "
                      f"{r['api_cpu_pct_mean']:.1f}/{r['api_cpu_pct_max']:.1f} | "
                      f"{r['api_rss_mb_max']:.1f} | {r['postgres_cpu_pct_max']:.1f} |")
        md += ["", "## RLS overhead and worker scaling", "",
               "| Clients | req/s b/a (RLS overhead) | p95 b/a | req/s c/b (2 workers) | p95 c/b | req/s d/b (4 workers) | p95 d/b |",
               "|---|---|---|---|---|---|---|"]
        for level in sorted({r["concurrency"] for r in results}):
            x = deltas[str(level)]
            md.append(f"| {level} | {x['rls_overhead_b_vs_a']['throughput_ratio']:.2f}x | "
                      f"{x['rls_overhead_b_vs_a']['p95_ratio']:.2f}x | "
                      f"{x['workers_c_vs_b']['throughput_ratio']:.2f}x | "
                      f"{x['workers_c_vs_b']['p95_ratio']:.2f}x | "
                      f"{x['workers_d_vs_b']['throughput_ratio']:.2f}x | "
                      f"{x['workers_d_vs_b']['p95_ratio']:.2f}x |")
        md += ["", f"Servers started and stopped: {server_pids}. Port 8000 was confirmed free "
               "after each stop. The disposable database was dropped."]
        (OUT_DIR / "load_rls_workers.md").write_text("\n".join(md) + "\n", encoding="utf-8")
        print("wrote load_rls_workers.json/.md")
        return 0
    finally:
        if current["proc"] is not None:
            stop_server(current["proc"])
        if created and not args.keep_db:
            drop_db(name)
            print("dropped", name)


if __name__ == "__main__":
    raise SystemExit(main())
