"""Orchestrate the r8 adversarial + mutation experiment.

Creates one disposable DB clone per configuration/mutant from the migrated
template database, runs the Hypothesis worker in an isolated process, collects
JSON/CSV summaries and drops the clone. App-level mutants use an isolated copy
of backend/app in the system temp directory; the working source is not edited.

Run from backend/:
  .venv/Scripts/python.exe scripts/exp_r8_adversarial_runner.py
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
OUT_DIR = PROJECT_ROOT / "results" / "exp-r8-unified" / "adversarial"
TEMPLATE_DB = "contracts_exp_r8_template"
ADMIN_DSN = "postgresql://contracts:contracts@localhost:5432/postgres"
BASE_DSN = "postgresql://contracts:contracts@localhost:5432"
SEED = 20261223

BASE_CONFIGS = [
    ("A_app_only", "A: application checks only (no row lock, no trigger)"),
    ("B_trigger_only", "B: database trigger only (direct SQL)"),
    ("C_app_lock", "C: application checks + row lock (no trigger)"),
    ("D_full", "D: full (application checks + row lock + trigger)"),
]

APP_PATCHES = {
    "app_no_lock": [
        (".with_for_update()", ".populate_existing()",
         "remove approval row lock (keep re-read)"),
        (".with_for_update(**lock_kwargs)", ".populate_existing()",
         "remove contract row lock"),
    ],
    "app_no_decision_guards": [
        ("    if approval.decision in {ApprovalDecision.APPROVED.value, ApprovalDecision.REJECTED.value, ApprovalDecision.CHANGES_REQUESTED.value}:\n"
         "        raise AlreadyDecidedError(\"Approval step has already been completed.\")",
         "    if False:\n        raise AlreadyDecidedError(\"Approval step has already been completed.\")",
         "remove already-decided guard"),
        ("    if prev_unapproved:\n        raise StepNotActiveError(",
         "    if False:\n        raise StepNotActiveError(",
         "remove sequential-order guard"),
        ("    if approval.decision == ApprovalDecision.NOT_STARTED.value:\n        raise StepNotActiveError(",
         "    if False:\n        raise StepNotActiveError(",
         "remove not-started guard"),
    ],
    "app_no_comment_check": [
        ("    if decision in {ApprovalDecision.REJECTED.value, ApprovalDecision.CHANGES_REQUESTED.value} and not clean_comments:\n"
         "        raise CommentRequiredError(",
         "    if False and decision in {ApprovalDecision.REJECTED.value, ApprovalDecision.CHANGES_REQUESTED.value} and not clean_comments:\n"
         "        raise CommentRequiredError(",
         "remove mandatory-comment guard"),
    ],
    "app_no_role_check": [
        ("    if not can_decide_step(actor, approval.required_role):\n        raise RoleForbiddenError(",
         "    if False:\n        raise RoleForbiddenError(",
         "remove role-authority guard"),
    ],
}

MUTANTS = [
    {"id": "no_transition_trigger", "config": "D_full", "kind": "db",
     "protection": "transition trigger",
     "weakening": "disable trg_enforce_approval_transition"},
    {"id": "no_final_immutability", "config": "D_full", "kind": "db",
     "protection": "final-decision immutability",
     "weakening": "remove already-final check from trigger function"},
    {"id": "no_activation_order", "config": "D_full", "kind": "db",
     "protection": "sequential activation order",
     "weakening": "remove prev_unapproved activation check"},
    {"id": "no_role_authority", "config": "D_full", "kind": "db",
     "protection": "decider role authority",
     "weakening": "remove decider role check from trigger function"},
    {"id": "no_comment_requirement", "config": "D_full", "kind": "db",
     "protection": "mandatory rejection comment",
     "weakening": "remove comment check from trigger function"},
    {"id": "no_insert_guard", "config": "D_full", "kind": "db",
     "protection": "INSERT born-state guard",
     "weakening": "remove both INSERT decision checks"},
    {"id": "no_identity_immutability", "config": "D_full", "kind": "db",
     "protection": "row identity immutability",
     "weakening": "remove contract/workflow/step/role identity check"},
    {"id": "no_decider_immutability", "config": "D_full", "kind": "db",
     "protection": "decider/time immutability",
     "weakening": "remove decided_by/decided_at immutability check"},
    {"id": "no_pending_to_final_check", "config": "D_full", "kind": "db",
     "protection": "pending-only decision transition",
     "weakening": "remove OLD.decision <> pending check"},
    {"id": "no_sod_index", "config": "D_full", "kind": "db",
     "protection": "separation-of-duties unique index",
     "weakening": "drop uq_approvals_contract_decider"},
    {"id": "no_delete_trigger", "config": "D_full", "kind": "db",
     "protection": "DELETE guard",
     "weakening": "disable trg_enforce_approval_delete"},
    {"id": "no_truncate_trigger", "config": "D_full", "kind": "db",
     "protection": "TRUNCATE guard",
     "weakening": "disable trg_enforce_approval_truncate"},
    {"id": "app_no_lock", "config": "C_app_lock", "kind": "app",
     "protection": "application row lock",
     "weakening": "remove FOR UPDATE calls from isolated engine.py copy"},
    {"id": "app_no_decision_guards", "config": "C_app_lock", "kind": "app",
     "protection": "application decision guards",
     "weakening": "remove already-decided/order/not-started guards in isolated engine.py copy"},
    {"id": "app_no_comment_check", "config": "C_app_lock", "kind": "app",
     "protection": "application comment guard",
     "weakening": "remove mandatory-comment guard in isolated engine.py copy"},
    {"id": "app_no_role_check", "config": "C_app_lock", "kind": "app",
     "protection": "application role guard",
     "weakening": "remove role-authority guard in isolated engine.py copy"},
]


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


def make_app_mutant(mutant_id: str) -> Path:
    tmp_root = Path(tempfile.gettempdir()) / "clm_exp_r8_mutants" / mutant_id
    if tmp_root.exists():
        shutil.rmtree(tmp_root)
    tmp_root.mkdir(parents=True, exist_ok=True)
    shutil.copytree(BACKEND_ROOT / "app", tmp_root / "app",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    engine = tmp_root / "app" / "services" / "workflow" / "engine.py"
    text = engine.read_text(encoding="utf-8")
    for old, new, desc in APP_PATCHES[mutant_id]:
        if old not in text:
            raise RuntimeError(f"app patch target not found for {mutant_id}: {desc}")
        text = text.replace(old, new, 1)
    engine.write_text(text, encoding="utf-8")
    return tmp_root


def run_worker(db_name: str, config: str, mutant: str, app_dir: Path, out_path: Path,
               max_examples: int, measure: int, conc: int, sql_examples: int,
               fixed_conc: int, timeout: int = 900) -> dict:
    url = f"postgresql+psycopg2://contracts:contracts@localhost:5432/{db_name}"
    env = os.environ.copy()
    env.update({
        "DATABASE_URL": url,
        "DB_TENANT_RLS": "off",
        "SECRET_KEY": env.get("SECRET_KEY") or "r8-experiment-secret-key-0123456789abcdef",
    })
    cmd = [
        sys.executable, str(BACKEND_ROOT / "scripts" / "exp_r8_adversarial_worker.py"),
        "--db-url", url,
        "--config", config,
        "--app-dir", str(app_dir),
        "--out", str(out_path),
        "--seed", str(SEED),
        "--max-examples", str(max_examples),
        "--measure-examples", str(measure),
        "--conc-examples", str(conc),
        "--sql-examples", str(sql_examples),
        "--fixed-conc", str(fixed_conc),
    ]
    if mutant:
        cmd += ["--mutant", mutant]
    proc = subprocess.run(cmd, cwd=str(BACKEND_ROOT), env=env, capture_output=True,
                          text=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(f"worker failed ({config}/{mutant}): {proc.stderr[-1200:] or proc.stdout[-1200:]}")
    return json.loads(out_path.read_text(encoding="utf-8"))


def pick_counterexample(result: dict, app_mutant: bool = False) -> dict:
    candidates = []
    # For app mutants on config C the trigger is absent by design, so SQL and
    # mixed-property failures are baseline behaviour of config C and do not
    # show the app defect. Use only app-level and concurrency evidence.
    keys = (["app", "app_property"], ["edges", "edge_property"],
            ["concurrency", "concurrency_property"]) if app_mutant else [
        ["general", "general_property"], ["app", "app_property"],
        ["edges", "edge_property"], ["concurrency", "concurrency_property"]]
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

    # Verify template database exists and has the experimental table.
    c = psycopg2.connect(f"{BASE_DSN}/{TEMPLATE_DB}")
    try:
        with c.cursor() as cur:
            cur.execute("SELECT to_regclass('public.approval_version_bindings')")
            if cur.fetchone()[0] is None:
                raise RuntimeError("Template DB is not migrated to 0029_exp_ver_bind.")
    finally:
        c.close()

    base_summary = []
    if not args.mutants_only:
        for config, label in BASE_CONFIGS:
            if args.only_config and config != args.only_config:
                continue
            db_name = f"contracts_exp_r8_base_{config}_{run_id}"
            out_path = OUT_DIR / f"base_{config}.json"
            t0 = time.time()
            clone_db(db_name)
            try:
                res = run_worker(db_name, config, "", BACKEND_ROOT, out_path,
                                 max_examples=80, measure=100, conc=4, sql_examples=8,
                                 fixed_conc=3)
            finally:
                drop_db(db_name)
            res["elapsed_seconds"] = round(time.time() - t0, 1)
            out_path.write_text(json.dumps(res, indent=2), encoding="utf-8")
            meas = res.get("measurement", {})
            base_summary.append({
                "config": config,
                "label": label,
                "general_failed": res["general_property"]["failed"],
                "app_failed": res["app_property"]["failed"],
                "edges_failed": res["edge_property"]["failed"],
                "sql_kinds_failed": res["sql_suite"]["failed_count"],
                "sql_kinds_total": res["sql_suite"]["kinds"],
                "concurrency_failed": res["concurrency_property"]["failed"],
                "sequences": meas.get("sequences", 0),
                "sequences_with_violation": meas.get("sequences_with_violation", 0),
                "sequence_violation_rate": round(meas.get("sequence_violation_rate", 0.0), 4),
                "legitimate_ops": meas.get("legitimate_ops", 0),
                "legitimate_ops_rejected": meas.get("legitimate_ops_rejected", 0),
                "legitimate_rejection_rate": round(meas.get("legitimate_rejection_rate", 0.0), 4),
                "counterexample": pick_counterexample(res),
                "elapsed_seconds": res["elapsed_seconds"],
            })
            print(f"base {config}: general_failed={res['general_property']['failed']} "
                  f"sql_failed={res['sql_suite']['failed_count']}/{res['sql_suite']['kinds']} "
                  f"viol_rate={meas.get('sequence_violation_rate', 0):.3f} "
                  f"conc_failed={res['concurrency_property']['failed']} ({res['elapsed_seconds']}s)",
                  flush=True)

    mutation_summary = []
    if not args.base_only:
        for spec in MUTANTS:
            mid = spec["id"]
            if args.only_mutant and mid != args.only_mutant:
                continue
            db_name = f"contracts_exp_r8_mut_{mid}_{run_id}"
            out_path = OUT_DIR / f"mutant_{mid}.json"
            t0 = time.time()
            app_dir = make_app_mutant(mid) if spec["kind"] == "app" else BACKEND_ROOT
            clone_db(db_name)
            conc_examples = 2 if mid == "app_no_lock" else 0
            fixed_conc = 6 if mid == "app_no_lock" else 0
            try:
                res = run_worker(db_name, spec["config"], mid, app_dir, out_path,
                                 max_examples=40, measure=0, conc=conc_examples,
                                 sql_examples=8, fixed_conc=fixed_conc)
            finally:
                drop_db(db_name)
            res["elapsed_seconds"] = round(time.time() - t0, 1)
            out_path.write_text(json.dumps(res, indent=2), encoding="utf-8")
            is_app = spec["kind"] == "app"
            if is_app:
                # Differential evidence: config C has no trigger, so direct SQL
                # attacks already succeed in its baseline. An app mutant is
                # detected when generated app sequences, edge checks or
                # concurrent operations newly fail.
                detection_props = [
                    name for name, key in (("app", "app_property"),
                                           ("edges", "edge_property"),
                                           ("concurrency", "concurrency_property"))
                    if res[key]["failed"]
                ]
                detected = bool(detection_props)
            else:
                detection_props = [
                    name for name, key in (("general", "general_property"),
                                           ("app", "app_property"),
                                           ("edges", "edge_property"),
                                           ("concurrency", "concurrency_property"))
                    if res[key]["failed"]
                ]
                if res["sql_suite"]["failed_count"] > 0:
                    detection_props.append("sql")
                detected = bool(detection_props)
            cex = pick_counterexample(res, app_mutant=is_app)
            mutation_summary.append({
                **spec,
                "detected": detected,
                "detection_properties": detection_props,
                "differential_note": (
                    "App mutant on config C (no trigger): direct SQL and mixed "
                    "properties fail in the base config too; detection uses app, "
                    "edge and concurrency properties only." if is_app else None),
                "general_failed": res["general_property"]["failed"],
                "app_failed": res["app_property"]["failed"],
                "edges_failed": res["edge_property"]["failed"],
                "sql_failed_kinds": res["sql_suite"]["failed_kinds"],
                "concurrency_failed": res["concurrency_property"]["failed"],
                "counterexample": cex,
                "elapsed_seconds": res["elapsed_seconds"],
            })
            print(f"mutant {mid}: detected={detected} props={detection_props} "
                  f"sql={res['sql_suite']['failed_kinds']} "
                  f"conc_failed={res['concurrency_property']['failed']} ({res['elapsed_seconds']}s)", flush=True)

    # Merge with prior results if partial run.
    summary_path = OUT_DIR / "adversarial_summary.json"
    existing = {}
    if summary_path.exists():
        try:
            existing = json.loads(summary_path.read_text(encoding="utf-8"))
        except Exception:
            existing = {}
    base_all = {r["config"]: r for r in existing.get("base_configurations", [])}
    for r in base_summary:
        base_all[r["config"]] = r
    mut_all = {r["id"]: r for r in existing.get("mutants", [])}
    for r in mutation_summary:
        mut_all[r["id"]] = r
    base_list = [base_all[c] for c, _ in BASE_CONFIGS if c in base_all]
    mut_list = [mut_all[m["id"]] for m in MUTANTS if m["id"] in mut_all]
    detected_n = sum(1 for m in mut_list if m["detected"])
    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "seed": SEED,
        "method": (
            "Hypothesis generates operation sequences (app decisions, direct SQL writes, "
            "and concurrent bursts) and compares four enforcement configurations with an "
            "independently coded reference state machine. Mutation testing weakens one "
            "protection at a time in an isolated DB clone or an isolated backend/app copy."
        ),
        "hypothesis_version": __import__("hypothesis").__version__,
        "base_configurations": base_list,
        "mutants": mut_list,
        "mutation_summary": {
            "total": len(mut_list),
            "detected": detected_n,
            "detection_rate": round(detected_n / len(mut_list), 4) if mut_list else 0.0,
        },
    }
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    # CSV for the consolidated results table.
    with (OUT_DIR / "adversarial_results.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["kind", "id", "config", "description", "detected_or_failed",
                    "invariant_violation_rate", "legitimate_rejection_rate",
                    "sql_kinds_failed", "concurrency_failed", "minimized_counterexample"])
        for b in base_list:
            w.writerow(["configuration", b["config"], b["config"], b["label"],
                        b["general_failed"], b["sequence_violation_rate"],
                        b["legitimate_rejection_rate"], b["sql_kinds_failed"],
                        b["concurrency_failed"],
                        json.dumps(b.get("counterexample", {}), ensure_ascii=False)])
        for m in mut_list:
            w.writerow(["mutant", m["id"], m["config"], m["weakening"],
                        m["detected"], "", "", len(m["sql_failed_kinds"]),
                        m["concurrency_failed"],
                        json.dumps(m.get("counterexample", {}), ensure_ascii=False)])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
