"""Task H-5: governance test on 10 real contracts (approval workflow + audit).

Runs the real approval workflow over the HTTP API on the disposable
``contracts_realstudy`` database:

* 10 contracts uploaded by Task H-2 are submitted for review by the owner
  (requester@acme.io, role contract_user);
* 8 contracts go through every workflow step (4 steps: legal, manager,
  finance, compliance_security) and end fully approved;
* 1 contract is rejected at step 1 by legal (comment required);
* 1 contract gets a change request at step 1 by legal (comment required);
* on one of the approved contracts, 12 concurrent decisions are sent to the
  same active step at the same time (one must succeed, the rest must fail);
* afterwards the script checks the database rows, recomputes the audit hash
  chain, exports a signed external anchor with a separate anchor key and
  verifies it with the standalone verifier.

Study keys below are throw-away values for the disposable study database only.
They are NOT production credentials and are different from each other.

Usage (from backend/):
    .venv/Scripts/python.exe scripts/h_real_governance.py \
        --api http://127.0.0.1:8077 \
        --db-url postgresql+psycopg2://contracts:contracts@localhost:5432/contracts_realstudy
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
ROOT_DIR = BACKEND_DIR.parent
OUT_DIR = ROOT_DIR / "results" / "task-h-real"

CHAIN_KEY = "h-realstudy-audit-chain-key-2026"
ANCHOR_KEY = "h-realstudy-external-anchor-key-2026"

USERS = {
    "requester": ("requester@acme.io", "Demo1234!"),
    "legal": ("legal@acme.io", "legal1234!"),
    "manager": ("manager@acme.io", "manager1234!"),
    "finance": ("finance@acme.io", "finance1234!"),
    "compliance_security": ("compliance@acme.io", "compliance1234!"),
}


def canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def recompute_chain(rows, key: str):
    """Recompute the audit chain from raw rows (same formula as chain.py)."""
    problems = []
    prev = "0" * 64
    expected_seq = 1
    for row in rows:
        seq, ts, actor_id, actor_email, action, rtype, rid, payload, prev_hash, entry_hash = row
        if seq != expected_seq:
            problems.append(f"sequence gap at {expected_seq} (found {seq})")
        if prev_hash != prev:
            problems.append(f"sequence {seq}: previous_hash does not match the prior entry")
        blob = "|".join([
            str(seq),
            ts.astimezone(timezone.utc).isoformat(),
            str(actor_id or ""),
            str(actor_email or ""),
            str(action),
            str(rtype or ""),
            str(rid or ""),
            canonical(payload if payload is not None else {}),
            prev_hash,
        ]).encode("utf-8")
        digest = hmac.new(key.encode("utf-8"), blob, hashlib.sha256).hexdigest()
        if digest != entry_hash:
            problems.append(f"sequence {seq}: entry_hash does not match the recomputed HMAC")
        prev = entry_hash
        expected_seq += 1
    return {
        "entries": len(rows),
        "valid": not problems,
        "problems": problems[:20],
        "first_sequence": rows[0][0] if rows else None,
        "last_sequence": rows[-1][0] if rows else None,
        "head_hash": rows[-1][9] if rows else None,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://127.0.0.1:8077")
    ap.add_argument("--db-url", required=True)
    ap.add_argument("--chain-key", default=CHAIN_KEY)
    ap.add_argument("--anchor-key", default=ANCHOR_KEY)
    ap.add_argument("--out-dir", default=str(OUT_DIR))
    ap.add_argument("--contracts", type=int, default=10)
    ap.add_argument("--parallel-requests", type=int, default=12)
    args = ap.parse_args()
    if "contracts_realstudy" not in args.db_url:
        raise SystemExit("refusing: --db-url must point to the disposable contracts_realstudy database")
    if args.chain_key == args.anchor_key:
        raise SystemExit("refusing: the anchor key must differ from the audit chain key")
    api = args.api.rstrip("/")
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    import requests
    from sqlalchemy import create_engine, text

    engine = create_engine(args.db_url)

    # ---- pick 10 contracts from the Task H-2 run
    per_path = out_dir / "operational_contracts.json"
    if per_path.exists():
        ops = json.loads(per_path.read_text(encoding="utf-8"))
        candidates = [r for r in ops if r.get("contract_id") and r.get("parse_ok")
                      and r.get("processing_status") == "COMPLETED"]
        candidates.sort(key=lambda r: r["index"])
    else:
        candidate_ids = []
        with engine.connect() as conn:
            rows = conn.execute(text(
                "SELECT id FROM contracts WHERE title LIKE 'Real study %' ORDER BY title")).fetchall()
        candidates = [{"contract_id": str(r[0])} for r in rows]
    selected = candidates[: args.contracts]
    if len(selected) < args.contracts:
        raise SystemExit(f"only {len(selected)} completed study contracts found; need {args.contracts}")

    tokens = {}
    for role, (email, password) in USERS.items():
        resp = requests.post(f"{api}/api/v1/auth/login", json={"email": email, "password": password}, timeout=30)
        resp.raise_for_status()
        tokens[role] = resp.json()["access_token"]

    def auth(role):
        return {"Authorization": f"Bearer {tokens[role]}"}

    def get_approvals(cid):
        r = requests.get(f"{api}/api/v1/approvals/contract/{cid}", headers=auth("requester"), timeout=30)
        r.raise_for_status()
        return r.json()

    results = []
    n = len(selected)
    for i, row in enumerate(selected):
        cid = str(row["contract_id"])
        rec = {
            "index": i + 1,
            "contract_id": cid,
            "accession_number": row.get("accession_number"),
            "contract_type_guess": row.get("contract_type_guess"),
            "plan": "approve_all",
            "steps": [],
            "errors": [],
        }
        # submit for review as the owner
        r = requests.post(f"{api}/api/v1/contracts/{cid}/submit-for-review", headers=auth("requester"), timeout=60)
        rec["submit_status"] = r.status_code
        if r.status_code not in (200, 201):
            rec["errors"].append(f"submit HTTP {r.status_code}: {r.text[:300]}")
            results.append(rec)
            continue
        approvals = get_approvals(cid)
        rec["workflow_steps"] = [
            {"step_index": a["step_index"], "step_name": a["step_name"], "required_role": a["required_role"]}
            for a in approvals
        ]
        rec["step_count"] = len(approvals)

        if i == n - 2:
            rec["plan"] = "reject_at_step_0"
        elif i == n - 1:
            rec["plan"] = "changes_requested_at_step_0"
        elif i == n - 3:
            rec["plan"] = "approve_all_with_concurrent_attempt_at_step_0"

        current = approvals
        for step_pos in range(len(approvals)):
            active = next((a for a in current if a["decision"] == "pending"), None)
            if active is None:
                break
            role = active["required_role"]
            aid = active["id"]
            step_record = {"step_index": active["step_index"], "required_role": role, "approval_id": aid}

            if rec["plan"] == "reject_at_step_0" and step_pos == 0:
                resp = requests.post(
                    f"{api}/api/v1/approvals/{aid}/decide", headers=auth(role),
                    json={"decision": "rejected", "comments": "Study test: rejected by legal reviewer."}, timeout=30)
                step_record["decision"] = "rejected"
                step_record["status"] = resp.status_code
                step_record["error_code"] = (resp.json().get("detail") or {}).get("error") if resp.status_code != 200 else None
                rec["steps"].append(step_record)
                break
            if rec["plan"] == "changes_requested_at_step_0" and step_pos == 0:
                resp = requests.post(
                    f"{api}/api/v1/approvals/{aid}/decide", headers=auth(role),
                    json={"decision": "changes_requested", "comments": "Study test: changes requested by legal reviewer."},
                    timeout=30)
                step_record["decision"] = "changes_requested"
                step_record["status"] = resp.status_code
                step_record["error_code"] = (resp.json().get("detail") or {}).get("error") if resp.status_code != 200 else None
                rec["steps"].append(step_record)
                break
            if rec["plan"] == "approve_all_with_concurrent_attempt_at_step_0" and step_pos == 0:
                # 12 concurrent decisions on the same active step
                def fire(_):
                    s = requests.Session()
                    try:
                        resp = s.post(
                            f"{api}/api/v1/approvals/{aid}/decide", headers=auth(role),
                            json={"decision": "approved", "comments": "Study test: concurrent approval attempt."},
                            timeout=60)
                        body = {}
                        try:
                            body = resp.json()
                        except Exception:
                            body = {}
                        err = body.get("detail", {}).get("error") if isinstance(body.get("detail"), dict) else None
                        return {"status": resp.status_code, "error": err}
                    except Exception as exc:
                        return {"status": None, "error": f"{type(exc).__name__}: {exc}"}

                with ThreadPoolExecutor(max_workers=args.parallel_requests) as pool:
                    replies = list(pool.map(fire, range(args.parallel_requests)))
                step_record["decision"] = "approved_concurrent"
                step_record["concurrent_requests"] = len(replies)
                step_record["concurrent_replies"] = replies
                step_record["concurrent_successes"] = sum(1 for x in replies if x["status"] == 200)
                step_record["concurrent_failures"] = sum(1 for x in replies if x["status"] != 200)
                step_record["concurrent_failure_codes"] = sorted(
                    {str(x["error"]) for x in replies if x["status"] != 200})
                rec["steps"].append(step_record)
            else:
                resp = requests.post(
                    f"{api}/api/v1/approvals/{aid}/decide", headers=auth(role),
                    json={"decision": "approved", "comments": f"Study test: approved by {role}."}, timeout=30)
                step_record["decision"] = "approved"
                step_record["status"] = resp.status_code
                step_record["error_code"] = (resp.json().get("detail") or {}).get("error") if resp.status_code != 200 else None
                rec["steps"].append(step_record)
            current = get_approvals(cid)
        results.append(rec)
        final = get_approvals(cid)
        rec["final_decisions"] = [
            {"step_index": a["step_index"], "required_role": a["required_role"], "decision": a["decision"],
             "comments": a.get("comments")}
            for a in final
        ]
        print(f"[{i + 1}/{n}] {cid[:8]} plan={rec['plan']} steps={len(rec['steps'])}", flush=True)

    # ---- database checks
    ids = [str(r["contract_id"]) for r in results]
    db_checks = {}
    with engine.connect() as conn:
        contract_rows = conn.execute(text(
            "SELECT id, status, lifecycle_status, approval_status, current_approval_level "
            "FROM contracts WHERE id::text = ANY(:ids)"), {"ids": ids}).fetchall()
        approval_rows = conn.execute(text(
            "SELECT id, contract_id, step_index, required_role, decision, comments, decided_at, decided_by "
            "FROM approvals WHERE contract_id::text = ANY(:ids) AND superseded_at IS NULL "
            "ORDER BY contract_id, step_index"), {"ids": ids}).fetchall()
        audit_rows = conn.execute(text(
            "SELECT sequence, timestamp, actor_id, actor_email, action, resource_type, resource_id, "
            "payload, previous_hash, entry_hash FROM audit_log ORDER BY sequence ASC")).fetchall()
        anchor_rows = conn.execute(text(
            "SELECT sequence, entry_hash, actor_email, note, created_at FROM audit_anchors "
            "ORDER BY sequence DESC, id DESC LIMIT 1")).fetchall()
        approval_audit = conn.execute(text(
            "SELECT action, count(*) FROM audit_log WHERE resource_type = 'approval' "
            "GROUP BY action ORDER BY action")).fetchall()

    chain_check = recompute_chain(audit_rows, args.chain_key)
    contract_status = {str(r[0]): {
        "status": r[1], "lifecycle_status": r[2], "approval_status": r[3],
        "current_approval_level": r[4]} for r in contract_rows}

    per_contract_db = {}
    for r in approval_rows:
        cid = str(r[1])
        per_contract_db.setdefault(cid, []).append({
            "approval_id": str(r[0]), "step_index": r[2], "required_role": r[3],
            "decision": r[4], "comments": r[5],
            "decided_at": r[6].isoformat() if r[6] else None,
            "decided_by": str(r[7]) if r[7] else None,
        })

    status_counts = {}
    for v in contract_status.values():
        key = f"{v['status']}/{v['approval_status']}"
        status_counts[key] = status_counts.get(key, 0) + 1

    rejected_rows = [
        {"contract_id": cid, "approval_id": a["approval_id"], "comments": a["comments"]}
        for cid, rows in per_contract_db.items() for a in rows if a["decision"] == "rejected"
    ]
    changes_rows = [
        {"contract_id": cid, "approval_id": a["approval_id"], "comments": a["comments"]}
        for cid, rows in per_contract_db.items() for a in rows if a["decision"] == "changes_requested"
    ]

    db_checks = {
        "contracts": contract_status,
        "contract_status_summary": status_counts,
        "approvals_decided_counts": {
            k: sum(1 for rows in per_contract_db.values() for a in rows if a["decision"] == k)
            for k in ("approved", "rejected", "changes_requested", "pending")
        },
        "rejected": rejected_rows,
        "changes_requested": changes_rows,
        "all_rejected_and_changes_have_comments": all(
            (x["comments"] or "").strip() for x in rejected_rows + changes_rows),
        "audit_entries_for_approvals": {r[0]: r[1] for r in approval_audit},
        "approval_rows": per_contract_db,
    }

    # ---- external signed anchor + standalone verifier
    anchor_dir = out_dir / "external_anchor"
    anchor_dir.mkdir(parents=True, exist_ok=True)
    env = dict(__import__("os").environ)
    env["AUDIT_HMAC_KEY"] = args.chain_key
    env["AUDIT_ANCHOR_KEY"] = args.anchor_key
    export = subprocess.run(
        [sys.executable, str(BACKEND_DIR / "scripts" / "export_signed_anchor.py"),
         "--db-url", args.db_url, "--key", args.anchor_key, "--chain-key", args.chain_key,
         "--out-dir", str(anchor_dir), "--json"],
        cwd=str(BACKEND_DIR), capture_output=True, text=True, env=env)
    anchor_files = sorted(anchor_dir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime)
    anchor_file = str(anchor_files[-1]) if anchor_files else None
    standalone = None
    if anchor_file:
        verify = subprocess.run(
            [sys.executable, str(BACKEND_DIR / "scripts" / "verify_anchor_standalone.py"),
             "--file", anchor_file, "--key", args.anchor_key,
             "--database-url", args.db_url.replace("postgresql+psycopg2://", "postgresql://"),
             "--chain-key", args.chain_key],
            cwd=str(BACKEND_DIR), capture_output=True, text=True)
        try:
            standalone = json.loads(verify.stdout)
        except Exception:
            standalone = {"raw_stdout": verify.stdout[-1000:], "raw_stderr": verify.stderr[-1000:]}
        standalone["exit_code"] = verify.returncode

    result = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "api_base": api,
        "database": "contracts_realstudy",
        "user": {"requester": USERS["requester"][0], "approvers": [
            USERS[r][0] for r in ("legal", "manager", "finance", "compliance_security")]},
        "keys_note": "study-only throw-away keys kept in this script; chain key and anchor key differ; not production secrets",
        "chain_key_equals_anchor_key": args.chain_key == args.anchor_key,
        "contracts": results,
        "database_checks": db_checks,
        "audit_chain_recomputed": chain_check,
        "db_anchor_latest": ({
            "sequence": anchor_rows[0][0], "entry_hash": anchor_rows[0][1],
            "actor_email": anchor_rows[0][2], "note": anchor_rows[0][3],
            "created_at": anchor_rows[0][4].isoformat() if anchor_rows[0][4] else None,
        } if anchor_rows else None),
        "external_anchor": {
            "export_exit_code": export.returncode,
            "export_stdout": export.stdout[-1200:],
            "export_stderr": export.stderr[-500:],
            "file": anchor_file,
            "record": (json.loads(Path(anchor_file).read_text(encoding="utf-8").strip().splitlines()[0])
                       if anchor_file else None),
            "standalone_verify": standalone,
        },
    }
    (out_dir / "governance.json").write_text(json.dumps(result, indent=2, ensure_ascii=False, default=str),
                                             encoding="utf-8")
    print(json.dumps({
        "contract_status_summary": status_counts,
        "approvals_decided_counts": db_checks["approvals_decided_counts"],
        "all_rejected_and_changes_have_comments": db_checks["all_rejected_and_changes_have_comments"],
        "audit_chain_recomputed": chain_check,
        "export_exit_code": export.returncode,
        "standalone_verify": standalone,
    }, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
