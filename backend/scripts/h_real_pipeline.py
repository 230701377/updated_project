"""Task H-2: upload the real contracts through the live API and record the run.

Prerequisites:
  * the study database ``contracts_realstudy`` exists (scripts/h_real_setup_db.py);
  * a uvicorn server runs on 127.0.0.1:8077 with that database, the local
    storage folder ``data/real_contracts/app_storage`` and LLM_PROVIDER=heuristic;
  * the user ``requester@acme.io`` (role contract_user) exists from the seed.

For each manifest row this script:
  1. logs in as the internal user;
  2. POSTs the file to /api/v1/contracts/upload with auto analysis on
     (auto_detect_ai=true) and company_role alternating supplier / purchaser;
  3. polls GET /api/v1/contracts/{id} until the analysis reaches a final state;
  4. reads clauses and findings for the uploaded version from the study DB.

Usage (from backend/):
    .venv/Scripts/python.exe scripts/h_real_pipeline.py \
        --api http://127.0.0.1:8077 \
        --db-url postgresql+psycopg2://contracts:contracts@localhost:5432/contracts_realstudy
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
ROOT_DIR = BACKEND_DIR.parent
OUT_DIR = ROOT_DIR / "results" / "task-h-real"
MANIFEST = OUT_DIR / "manifest.csv"

TERMINAL = {"COMPLETED", "PARTIALLY_COMPLETED", "FAILED"}
ROLES = ("supplier", "purchaser")


def pct(values, q):
    if not values:
        return None
    s = sorted(values)
    if len(s) == 1:
        return s[0]
    k = (len(s) - 1) * q
    lo = int(k)
    hi = min(lo + 1, len(s) - 1)
    return round(s[lo] + (s[hi] - s[lo]) * (k - lo), 3)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://127.0.0.1:8077")
    ap.add_argument("--db-url", required=True)
    ap.add_argument("--manifest", default=str(MANIFEST))
    ap.add_argument("--email", default="requester@acme.io")
    ap.add_argument("--password", default="Demo1234!")
    ap.add_argument("--timeout", type=int, default=600)
    args = ap.parse_args()

    if "contracts_realstudy" not in args.db_url:
        raise SystemExit("refusing: --db-url must point to the disposable contracts_realstudy database")

    import requests
    from sqlalchemy import create_engine, text

    engine = create_engine(args.db_url)

    api = args.api.rstrip("/")
    sess = requests.Session()

    r = sess.post(f"{api}/api/v1/auth/login", json={"email": args.email, "password": args.password}, timeout=30)
    r.raise_for_status()
    token = r.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    me = sess.get(f"{api}/api/v1/auth/me", headers=headers, timeout=30)
    me_payload = me.json() if me.ok else {}

    rows = list(csv.DictReader(Path(args.manifest).open(encoding="utf-8")))
    results = []
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    for i, row in enumerate(rows):
        role = ROLES[i % 2]
        local = ROOT_DIR / row["local_path"]
        data = local.read_bytes()
        title = f"Real study {i + 1:02d} {row['accession_number']} {row['contract_type_guess']}"
        form = {
            "title": title,
            "auto_detect_ai": "true",
            "company_role": role,
            "contract_type": "auto_detect",
        }
        files = {"file": (row["file_name"], data, "application/octet-stream")}
        rec = {
            "index": i + 1,
            "accession_number": row["accession_number"],
            "contract_type_guess": row["contract_type_guess"],
            "format": row["format"],
            "company_role": role,
            "file_name": row["file_name"],
            "file_bytes": len(data),
            "errors": [],
        }
        t0 = time.perf_counter()
        try:
            resp = sess.post(f"{api}/api/v1/contracts/upload", headers=headers, data=form, files=files, timeout=180)
            upload_s = round(time.perf_counter() - t0, 3)
            rec["upload_seconds"] = upload_s
            rec["upload_status"] = resp.status_code
            if resp.status_code != 201:
                rec["errors"].append(f"upload HTTP {resp.status_code}: {resp.text[:300]}")
                rec["processing_status"] = "UPLOAD_FAILED"
                results.append(rec)
                print(f"[{i + 1}/{len(rows)}] upload failed {resp.status_code}", flush=True)
                continue
            body = resp.json()
        except Exception as exc:
            rec["upload_seconds"] = round(time.perf_counter() - t0, 3)
            rec["errors"].append(f"upload exception: {type(exc).__name__}: {exc}")
            rec["processing_status"] = "UPLOAD_FAILED"
            results.append(rec)
            continue

        cid = body["id"]
        rec["contract_id"] = cid
        rec["upload_classification"] = body.get("contract_type")

        # Poll until the background analysis reaches a final state.
        t_poll0 = time.perf_counter()
        status = body.get("processing_status")
        detail = body
        while status not in TERMINAL and (time.perf_counter() - t_poll0) < args.timeout:
            time.sleep(0.4)
            try:
                pr = sess.get(f"{api}/api/v1/contracts/{cid}", headers=headers, timeout=30)
                if pr.status_code == 200:
                    detail = pr.json()
                    status = detail.get("processing_status")
            except Exception as exc:
                rec["errors"].append(f"poll exception: {exc}")
        analysis_s = round(time.perf_counter() - t_poll0, 3)
        rec["analysis_seconds"] = analysis_s
        rec["total_seconds"] = round(rec["upload_seconds"] + analysis_s, 3)
        rec["processing_status"] = status if status in TERMINAL else f"TIMEOUT({status})"
        rec["processing_error"] = detail.get("processing_error")
        rec["contract_type_predicted"] = detail.get("contract_type")
        rec["risk_score"] = detail.get("risk_score")
        rec["risk_level"] = detail.get("risk_level")

        with engine.connect() as conn:
            vrow = conn.execute(
                text("SELECT id, page_count, length(content_text) AS chars FROM contract_versions "
                     "WHERE contract_id = :c ORDER BY version_number DESC LIMIT 1"),
                {"c": cid},
            ).first()
            if vrow:
                vid = vrow[0]
                rec["pages"] = vrow[1]
                rec["text_chars"] = vrow[2]
                clause_rows = conn.execute(
                    text("SELECT category, confidence, classification_source, needs_review, length(body) "
                         "FROM clauses WHERE version_id = :v"),
                    {"v": vid},
                ).fetchall()
                finding_rows = conn.execute(
                    text("SELECT severity, mitigation, mitigation_steps, finding_type, viewpoint_role "
                         "FROM risk_findings WHERE version_id = :v"),
                    {"v": vid},
                ).fetchall()
            else:
                clause_rows, finding_rows = [], []
                rec["pages"] = None
                rec["text_chars"] = None

        by_cat = Counter(r[0] for r in clause_rows)
        by_source = Counter(r[2] for r in clause_rows)
        by_sev = Counter(r[0] for r in finding_rows)
        rec["parse_ok"] = bool(rec["processing_status"] != "FAILED" and (rec.get("text_chars") or 0) >= 40)
        rec["clauses"] = len(clause_rows)
        rec["clauses_needs_review"] = sum(1 for r in clause_rows if r[3])
        rec["share_needs_review"] = round(rec["clauses_needs_review"] / len(clause_rows), 4) if clause_rows else None
        rec["clauses_by_category"] = dict(sorted(by_cat.items()))
        rec["clauses_by_source"] = dict(sorted(by_source.items()))
        rec["clauses_median_confidence"] = round(statistics.median([r[1] for r in clause_rows]), 4) if clause_rows else None
        rec["findings"] = len(finding_rows)
        rec["findings_by_severity"] = dict(sorted(by_sev.items()))
        rec["findings_with_mitigation"] = sum(1 for r in finding_rows if (r[1] or "").strip())
        rec["findings_with_mitigation_steps"] = sum(1 for r in finding_rows if r[2])
        rec["finding_viewpoints"] = dict(Counter(r[4] or "none" for r in finding_rows))
        results.append(rec)
        print(
            f"[{i + 1}/{len(rows)}] {row['file_name'][:34]:34s} role={role:9s} "
            f"status={rec['processing_status']} pages={rec.get('pages')} clauses={rec['clauses']} "
            f"review={rec['clauses_needs_review']} findings={rec['findings']} "
            f"t={rec.get('total_seconds')}s",
            flush=True,
        )

    # ---- Aggregate -------------------------------------------------------
    per = OUT_DIR / "operational_contracts.json"
    per.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")

    total = len(results)
    parse_ok = sum(1 for r in results if r.get("parse_ok"))
    status_counts = Counter(r.get("processing_status") for r in results)
    upload_fail = [r for r in results if r.get("processing_status") == "UPLOAD_FAILED"]
    analysis_failed = [r for r in results if r.get("processing_status") == "FAILED"]
    partial = [r for r in results if r.get("processing_status") == "PARTIALLY_COMPLETED"]
    crashes = [r for r in results if r.get("processing_status") not in ("COMPLETED", "PARTIALLY_COMPLETED", "FAILED", "UPLOAD_FAILED")]
    all_errors = [{"index": r["index"], "accession_number": r["accession_number"], "errors": r["errors"]} for r in results if r.get("errors")]

    clause_cats = Counter()
    clause_sources = Counter()
    for r in results:
        clause_cats.update(r.get("clauses_by_category") or {})
        clause_sources.update(r.get("clauses_by_source") or {})

    sev = Counter()
    role_sev = defaultdict(Counter)
    for r in results:
        sev.update(r.get("findings_by_severity") or {})
        role_sev[r["company_role"]].update(r.get("findings_by_severity") or {})

    ok = [r for r in results if r.get("parse_ok")]
    totals_clauses = sum(r.get("clauses", 0) for r in results)
    totals_review = sum(r.get("clauses_needs_review", 0) for r in results)
    totals_findings = sum(r.get("findings", 0) for r in results)
    totals_mit = sum(r.get("findings_with_mitigation", 0) for r in results)
    totals_mit_steps = sum(r.get("findings_with_mitigation_steps", 0) for r in results)

    failure_causes = []
    for r in results:
        st = r.get("processing_status")
        if st == "COMPLETED":
            continue
        cause = r.get("processing_error") or "; ".join(r.get("errors") or []) or "unknown"
        failure_causes.append(
            {"index": r["index"], "accession_number": r["accession_number"], "status": st, "cause": str(cause)[:500]}
        )

    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "api_base": api,
        "database": "contracts_realstudy",
        "actor": {"email": args.email, "role": me_payload.get("role"), "id": me_payload.get("id")},
        "route": "POST /api/v1/contracts/upload (multipart, auto_detect_ai=true, company_role alternating supplier/purchaser), then polling GET /api/v1/contracts/{id}",
        "contracts_uploaded": total,
        "parse_success": parse_ok,
        "parse_success_share": round(parse_ok / total, 4) if total else None,
        "processing_status_counts": dict(status_counts),
        "upload_http_failures": len(upload_fail),
        "analysis_failed": len(analysis_failed),
        "partially_completed": len(partial),
        "timeouts_or_crashes": len(crashes),
        "http_or_client_errors": all_errors,
        "failures": failure_causes,
        "failure_causes_plain": sorted({f["cause"].split(":")[0][:160] for f in failure_causes}),
        "pages": {
            "total": sum((r.get("pages") or 0) for r in ok),
            "median": pct([r.get("pages") or 0 for r in ok], 0.5),
            "min": min([r.get("pages") or 0 for r in ok], default=None),
            "max": max([r.get("pages") or 0 for r in ok], default=None),
        },
        "seconds_per_contract": {
            "upload_median": pct([r["upload_seconds"] for r in results if "upload_seconds" in r], 0.5),
            "upload_p90": pct([r["upload_seconds"] for r in results if "upload_seconds" in r], 0.9),
            "analysis_median": pct([r["analysis_seconds"] for r in results if "analysis_seconds" in r], 0.5),
            "analysis_p90": pct([r["analysis_seconds"] for r in results if "analysis_seconds" in r], 0.9),
            "total_median": pct([r["total_seconds"] for r in results if "total_seconds" in r], 0.5),
            "total_p90": pct([r["total_seconds"] for r in results if "total_seconds" in r], 0.9),
            "total_max": max([r["total_seconds"] for r in results if "total_seconds" in r], default=None),
            "note": "wall clock on one local machine; the API server runs one uvicorn worker; analysis runs as a FastAPI background task after the upload response",
        },
        "clauses": {
            "total": totals_clauses,
            "median_per_contract": pct([r.get("clauses", 0) for r in results], 0.5),
            "min_per_contract": min([r.get("clauses", 0) for r in results], default=None),
            "max_per_contract": max([r.get("clauses", 0) for r in results], default=None),
            "by_label": dict(clause_cats.most_common()),
            "by_source": dict(clause_sources.most_common()),
            "needs_review_total": totals_review,
            "needs_review_share": round(totals_review / totals_clauses, 4) if totals_clauses else None,
            "needs_review_share_note": "share of extracted clauses with Clause.needs_review = true (sent to human review)",
        },
        "risk_findings": {
            "total": totals_findings,
            "median_per_contract": pct([r.get("findings", 0) for r in results], 0.5),
            "by_severity": dict(sev.most_common()),
            "by_severity_and_role": {k: dict(v.most_common()) for k, v in role_sev.items()},
            "with_mitigation_block": totals_mit,
            "with_mitigation_block_share": round(totals_mit / totals_findings, 4) if totals_findings else None,
            "with_mitigation_steps": totals_mit_steps,
            "with_mitigation_steps_share": round(totals_mit_steps / totals_findings, 4) if totals_findings else None,
        },
        "per_contract_file": "operational_contracts.json",
    }
    (OUT_DIR / "operational.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
