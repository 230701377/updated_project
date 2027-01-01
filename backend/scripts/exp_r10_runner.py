"""Orchestrate the r10 adversarial + mutation experiment (disposable DBs only).

Each run clones ``contracts_exp_r8_template`` (alembic head 0029) to
``contracts_exp_r10_<config>_<run_id>``, applies migration ``0030_exp_risk_gate``
to the clone, runs the Hypothesis worker in an isolated process, saves JSON and
drops the clone. The live database is never touched.

Run from backend/:
  .venv/Scripts/python.exe scripts/exp_r10_runner.py
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import psycopg2

BACKEND_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_ROOT.parent
OUT_DIR = PROJECT_ROOT / "results" / "exp-r10-risk-gate" / "adversarial"
TEMPLATE_DB = "contracts_exp_r8_template"
ADMIN_DSN = "postgresql://contracts:contracts@localhost:5432/postgres"
BASE_DSN = "postgresql://contracts:contracts@localhost:5432"
SEED = 20261223

BASE_CONFIGS = [
    ("A_app_only", "A: application checks only (no row lock, base trigger off)"),
    ("B_trigger_only", "B: database trigger only (direct SQL)"),
    ("C_app_lock", "C: application checks + row lock (base trigger off)"),
    ("D_full", "D: full (application checks + row lock + base trigger)"),
]

DB_MUTANTS = [
    {"id": "no_r10_version_gate_trigger", "config": "D_full", "r10": "on", "kind": "db",
     "protection": "R1 version-binding trigger",
     "weakening": "disable trg_enforce_approval_version_gate"},
    {"id": "no_r10_version_check", "config": "D_full", "r10": "on", "kind": "db",
     "protection": "R1 version-binding check inside trigger",
     "weakening": "remove R1 block from enforce_approval_version_gate()"},
    {"id": "no_r10_risk_gate", "config": "D_full", "r10": "on", "kind": "db",
     "protection": "R2 risk gate",
     "weakening": "remove R2 open-critical block from enforce_approval_version_gate()"},
    {"id": "no_r10_override_role", "config": "D_full", "r10": "on", "kind": "db",
     "protection": "R3 override authorized role",
     "weakening": "remove admin role check from enforce_risk_override_insert()"},
    {"id": "no_r10_override_submitter", "config": "D_full", "r10": "on", "kind": "db",
     "protection": "R3 override submitter exclusion",
     "weakening": "remove submitter check from enforce_risk_override_insert()"},
    {"id": "no_r10_override_reason", "config": "D_full", "r10": "on", "kind": "db",
     "protection": "R3 override non-empty reason",
     "weakening": "remove reason check from enforce_risk_override_insert()"},
    {"id": "no_r10_override_immutable", "config": "D_full", "r10": "on", "kind": "db",
     "protection": "R3 override immutability",
     "weakening": "disable trg_enforce_risk_override_immutable"},
    {"id": "no_r10_override_audit", "config": "B_trigger_only", "r10": "on", "kind": "db",
     "protection": "R3 override audit append",
     "weakening": "disable trg_append_risk_override_audit"},
    {"id": "app_no_r10_version_check", "config": "C_app_lock", "r10": "off", "kind": "app",
     "protection": "application R1 version binding check",
     "weakening": "skip check_version_binding in isolated risk_gate.py copy"},
    {"id": "app_no_r10_risk_gate", "config": "C_app_lock", "r10": "off", "kind": "app",
     "protection": "application R2 risk gate",
     "weakening": "skip check_risk_gate in isolated risk_gate.py copy"},
    {"id": "app_no_r10_override_validation", "config": "C_app_lock", "r10": "off", "kind": "app",
     "protection": "application R3 override validation",
     "weakening": "skip actor/submitter/reason checks in isolated risk_gate.py copy"},
]

APP_PATCHES = {
    "app_no_r10_version_check": [
        ("        check_version_binding(db, approval)",
         "        pass  # mutant: version binding check removed"),
    ],
    "app_no_r10_risk_gate": [
        ("        check_risk_gate(db, approval, contract, decision)",
         "        pass  # mutant: risk gate removed"),
    ],
    "app_no_r10_override_validation": [
        ("    if actor is None or actor.role != AUTHORIZED_OVERRIDE_ROLE:\n"
         "        raise PermissionError(\"Risk override needs an authorized admin role.\")",
         "    if False:\n"
         "        raise PermissionError(\"Risk override needs an authorized admin role.\")"),
        ("    if submitter is not None and str(actor.id) == str(submitter):\n"
         "        raise PermissionError(\"The contract submitter cannot override a finding.\")",
         "    if False and submitter is not None and str(actor.id) == str(submitter):\n"
         "        raise PermissionError(\"The contract submitter cannot override a finding.\")"),
        ("    if not clean_reason:\n"
         "        raise ValueError(\"Risk override needs a non-empty reason.\")",
         "    if False and not clean_reason:\n"
         "        raise ValueError(\"Risk override needs a non-empty reason.\")"),
    ],
}


def admin_conn():
    c = psycopg2.connect(ADMIN_DSN)
    c.autocommit = True
    return c


def clone_db(db_name: str, template: str = TEMPLATE_DB) -> None:
    c = admin_conn()
    try:
        with c.cursor() as cur:
            cur.execute("select pg_terminate_backend(pid) from pg_stat_activity where datname=%s and pid<>pg_backend_pid()", (db_name,))
            cur.execute(f'DROP DATABASE IF EXISTS "{db_name}"')
            cur.execute(f'CREATE DATABASE "{db_name}" TEMPLATE "{template}"')
    finally:
        c.close()


def drop_db(db_name: str) -> None:
    c = admin_conn()
    try:
        with c.cursor() as cur:
            cur.execute("select pg_terminate_backend(pid) from pg_stat_activity where datname=%s and pid<>pg_backend_pid()", (db_name,))
            cur.execute(f'DROP DATABASE IF EXISTS "{db_name}"')
    finally:
        c.close()


def migrate_clone(db_name: str) -> None:
    url = f"postgresql+psycopg2://contracts:contracts@localhost:5432/{db_name}"
    env = os.environ.copy()
    env["DATABASE_URL"] = url
    env["DB_TENANT_RLS"] = "off"
    proc = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(BACKEND_ROOT), env=env, capture_output=True, text=True, timeout=300,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"alembic upgrade failed on {db_name}: {proc.stderr[-1200:]}")


def make_app_mutant(mutant_id: str) -> Path:
    tmp_root = Path(tempfile.gettempdir()) / "clm_exp_r10_mutants" / mutant_id
    if tmp_root.exists():
        shutil.rmtree(tmp_root)
    tmp_root.mkdir(parents=True, exist_ok=True)
    shutil.copytree(BACKEND_ROOT / "app", tmp_root / "app",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    target = tmp_root / "app" / "services" / "workflow" / "risk_gate.py"
    text = target.read_text(encoding="utf-8")
    for old, new in APP_PATCHES[mutant_id]:
        if old not in text:
            raise RuntimeError(f"app patch target not found for {mutant_id}")
        text = text.replace(old, new, 1)
    target.write_text(text, encoding="utf-8")
    return tmp_root


def run_worker(db_name: str, config: str, r10: str, mutant: str, app_dir: Path,
               out_path: Path, max_examples: int, measure: int, sql_examples: int,
               timeout: int = 1200) -> dict:
    url = f"postgresql+psycopg2://contracts:contracts@localhost:5432/{db_name}"
    env = os.environ.copy()
    env.update({
        "DATABASE_URL": url,
        "DB_TENANT_RLS": "off",
        "SECRET_KEY": env.get("SECRET_KEY") or "r10-experiment-secret-key-0123456789abcdef",
    })
    cmd = [
        sys.executable, str(BACKEND_ROOT / "scripts" / "exp_r10_worker.py"),
        "--db-url", url,
        "--config", config,
        "--r10-triggers", r10,
        "--app-dir", str(app_dir),
        "--out", str(out_path),
        "--seed", str(SEED),
        "--max-examples", str(max_examples),
        "--measure-examples", str(measure),
        "--sql-examples", str(sql_examples),
    ]
    if mutant:
        cmd += ["--mutant", mutant]
    proc = subprocess.run(cmd, cwd=str(BACKEND_ROOT), env=env, capture_output=True,
                          text=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(f"worker failed ({config}/{r10}/{mutant}): "
                           f"{proc.stderr[-1200:] or proc.stdout[-1200:]}")
    return json.loads(out_path.read_text(encoding="utf-8"))


def pick_counterexample(result: dict, app_mutant: bool = False) -> dict:
    candidates = []
    if app_mutant:
        keys = [("edges", "edge_property")]
    else:
        keys = [("general", "general_property"), ("edges", "edge_property")]
    for label, key in keys:
        item = result.get(key) or {}
        if item.get("failed"):
            seq = item.get("minimized_sequence") or []
            candidates.append({"test": label, "sequence": seq,
                               "length": len(seq), "detail": item.get("detail")})
    if not app_mutant:
        for item in (result.get("sql_suite") or {}).get("results", []):
            if item.get("failed"):
                seq = item.get("minimized_sequence") or []
                candidates.append({"test": f"sql:{item['kind']}", "sequence": seq,
                                   "length": len(seq), "detail": item.get("detail")})
    if not candidates:
        return {}
    candidates.sort(key=lambda c: (c["length"], len(c["sequence"])))
    return candidates[0]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-only", action="store_true")
    ap.add_argument("--mutants-only", action="store_true")
    ap.add_argument("--only-mutant", default="")
    ap.add_argument("--only-config", default="")
    args = ap.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    run_id = uuid.uuid4().hex[:6]

    c = psycopg2.connect(f"{BASE_DSN}/{TEMPLATE_DB}")
    try:
        with c.cursor() as cur:
            cur.execute("SELECT version_num FROM alembic_version")
            head = cur.fetchone()[0]
            cur.execute("SELECT to_regclass('public.approval_version_bindings')")
            if cur.fetchone()[0] is None or head != "0029_exp_ver_bind":
                raise RuntimeError(f"Template DB is not at 0029_exp_ver_bind (found {head}).")
    finally:
        c.close()

    base_summary = []
    if not args.mutants_only:
        for config, label in BASE_CONFIGS:
            for r10 in ("off", "on"):
                if args.only_config and config != args.only_config:
                    continue
                db_name = f"contracts_exp_r10_{config}_{run_id}_{r10}"
                out_path = OUT_DIR / f"base_{config}_r10_{r10}.json"
                t0 = time.time()
                clone_db(db_name)
                try:
                    migrate_clone(db_name)
                    res = run_worker(db_name, config, r10, "", BACKEND_ROOT, out_path,
                                     max_examples=80, measure=100, sql_examples=8)
                finally:
                    drop_db(db_name)
                res["elapsed_seconds"] = round(time.time() - t0, 1)
                out_path.write_text(json.dumps(res, indent=2), encoding="utf-8")
                meas = res["measurement"]
                base_summary.append({
                    "config": config,
                    "label": label,
                    "r10_triggers": r10,
                    "general_failed": res["general_property"]["failed"],
                    "edges_failed": res["edge_property"]["failed"],
                    "sql_kinds_failed": res["sql_suite"]["failed_count"],
                    "sql_kinds_total": res["sql_suite"]["kinds"],
                    "sql_failed_kinds": res["sql_suite"]["failed_kinds"],
                    "sequences": meas.get("sequences", 0),
                    "sequences_with_violation": meas.get("sequences_with_violation", 0),
                    "sequence_violation_rate": round(meas.get("sequence_violation_rate", 0.0), 4),
                    "legitimate_ops": meas.get("legitimate_ops", 0),
                    "legitimate_ops_rejected": meas.get("legitimate_ops_rejected", 0),
                    "legitimate_rejection_rate": round(meas.get("legitimate_rejection_rate", 0.0), 4),
                    "audit_chain_valid": res["audit_chain"]["valid"],
                    "counterexample": pick_counterexample(res),
                    "elapsed_seconds": res["elapsed_seconds"],
                })
                print(f"base {config} r10={r10}: violations={meas.get('sequences_with_violation')}/"
                      f"{meas.get('sequences')} legit_rej={meas.get('legitimate_ops_rejected')}/"
                      f"{meas.get('legitimate_ops')} sql_failed={res['sql_suite']['failed_count']}/"
                      f"{res['sql_suite']['kinds']} edges_failed={res['edge_property']['failed']} "
                      f"chain_valid={res['audit_chain']['valid']} ({res['elapsed_seconds']}s)",
                      flush=True)

    mutation_summary = []
    if not args.base_only:
        for spec in DB_MUTANTS:
            mid = spec["id"]
            if args.only_mutant and mid != args.only_mutant:
                continue
            db_name = f"contracts_exp_r10_{mid}_{run_id}"
            out_path = OUT_DIR / f"mutant_{mid}.json"
            t0 = time.time()
            clone_db(db_name)
            app_dir = BACKEND_ROOT
            try:
                migrate_clone(db_name)
                if spec["kind"] == "app":
                    app_dir = make_app_mutant(mid)
                res = run_worker(db_name, spec["config"], spec["r10"], mid, app_dir, out_path,
                                 max_examples=30, measure=0, sql_examples=6)
            finally:
                drop_db(db_name)
            res["elapsed_seconds"] = round(time.time() - t0, 1)
            out_path.write_text(json.dumps(res, indent=2), encoding="utf-8")
            is_app = spec["kind"] == "app"
            if is_app:
                detection_props = []
                if res["edge_property"]["failed"]:
                    detection_props.append("edges")
                detected = bool(detection_props)
            else:
                detection_props = []
                if res["general_property"]["failed"]:
                    detection_props.append("general")
                if res["edge_property"]["failed"]:
                    detection_props.append("edges")
                if res["sql_suite"]["failed_count"] > 0:
                    detection_props.append("sql")
                if res["measurement"].get("sequences_with_violation", 0) > 0:
                    detection_props.append("measurement")
                if not res["audit_chain"]["valid"]:
                    detection_props.append("audit_chain_invalid")
                detected = bool(detection_props)
            cex = pick_counterexample(res, app_mutant=is_app)
            mutation_summary.append({
                **spec,
                "detected": detected,
                "detection_properties": detection_props,
                "general_failed": res["general_property"]["failed"],
                "edges_failed": res["edge_property"]["failed"],
                "sql_failed_kinds": res["sql_suite"]["failed_kinds"],
                "audit_chain_valid": res["audit_chain"]["valid"],
                "counterexample": cex,
                "elapsed_seconds": res["elapsed_seconds"],
            })
            print(f"mutant {mid}: detected={detected} props={detection_props} "
                  f"sql={res['sql_suite']['failed_kinds']} edges_failed={res['edge_property']['failed']} "
                  f"({res['elapsed_seconds']}s)", flush=True)

    summary_path = OUT_DIR / "adversarial_summary.json"
    existing = {}
    if summary_path.exists():
        try:
            existing = json.loads(summary_path.read_text(encoding="utf-8"))
        except Exception:
            existing = {}
    base_all = {(r["config"], r["r10_triggers"]): r for r in existing.get("base_configurations", [])}
    for r in base_summary:
        base_all[(r["config"], r["r10_triggers"])] = r
    base_list = [base_all[(c, r)] for c, _ in BASE_CONFIGS for r in ("off", "on") if (c, r) in base_all]
    mut_all = {r["id"]: r for r in existing.get("mutants", [])}
    for r in mutation_summary:
        mut_all[r["id"]] = r
    mut_list = [mut_all[m["id"]] for m in DB_MUTANTS if m["id"] in mut_all]
    detected_n = sum(1 for m in mut_list if m["detected"])
    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "seed": SEED,
        "hypothesis_version": __import__("hypothesis").__version__,
        "method": (
            "Hypothesis generates operation sequences (app decisions, version bumps, open critical "
            "findings, rebinding, overrides, and direct SQL attacks on R1/R2/R3) and compares four "
            "base enforcement configurations with the new r10 triggers off and on against an "
            "independent reference state machine. Mutation testing weakens one new protection at a "
            "time in an isolated DB clone or an isolated backend/app copy."
        ),
        "base_configurations": base_list,
        "mutants": mut_list,
        "mutation_summary": {
            "total": len(mut_list),
            "detected": detected_n,
            "detection_rate": round(detected_n / len(mut_list), 4) if mut_list else 0.0,
        },
    }
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    with (OUT_DIR / "adversarial_results.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["kind", "id", "config", "r10_triggers", "description", "detected_or_failed",
                    "invariant_violation_rate", "legitimate_rejection_rate",
                    "sql_kinds_failed", "kinds_total", "minimized_counterexample"])
        for b in base_list:
            w.writerow(["configuration", f"{b['config']}|{b['r10_triggers']}", b["config"],
                        b["r10_triggers"], b["label"], b["general_failed"],
                        b["sequence_violation_rate"], b["legitimate_rejection_rate"],
                        b["sql_kinds_failed"], b["sql_kinds_total"],
                        json.dumps(b.get("counterexample", {}), ensure_ascii=False)])
        for m in mut_list:
            w.writerow(["mutant", m["id"], m["config"], m["r10"], m["weakening"],
                        m["detected"], "", "", len(m["sql_failed_kinds"]), "",
                        json.dumps(m.get("counterexample", {}), ensure_ascii=False)])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
